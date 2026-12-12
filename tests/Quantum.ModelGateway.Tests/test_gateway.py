import importlib.util
from contextlib import closing
import http.client
import json
from pathlib import Path
import threading
import unittest
import os
import subprocess
import tempfile
import sys
from unittest.mock import Mock, patch
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

source_dir = Path(__file__).parents[2] / 'src/Quantum.ModelGateway'
sys.path.insert(0, str(source_dir))
spec = importlib.util.spec_from_file_location('gateway', source_dir / 'gateway.py')
gateway = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gateway)
TOKEN = 'client-test-token-not-production'
SERVER_TOKEN = 'server-test-token-not-production'


class Model(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def do_GET(self):
        self.server.received_auth = self.headers.get('Authorization')
        body = b'{"data":[{"id":"test-model"}]}'
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.server.received_operation = self.headers.get('X-Quantum-Operation-Id')
        self.server.received = (self.headers.get('Authorization'), self.rfile.read(int(self.headers['Content-Length'])))
        self.send_response(self.server.status)
        self.send_header('Content-Type', 'text/event-stream')
        self.end_headers()
        self.wfile.write(b'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"{}"}}]}}]}\n\n')
        self.wfile.flush()
        self.server.release.wait(2)
        self.wfile.write(b'data: [DONE]\n\n')


class RelayDiagnosticsTests(unittest.TestCase):
    def test_upstream_model_rejection_is_not_reported_as_a_stream_drop(self):
        handler = Mock()
        upstream = handler.server.connection.return_value
        upstream.getresponse.return_value.status = 404
        with patch.object(gateway, 'emit') as emit:
            gateway.Handler.forward(handler, ('test', None, SERVER_TOKEN), b'{}')
        emit.assert_called_once_with('box.gateway.model_unavailable', handler.pairing_id, handler.operation_id,
                                     phase='upstream_headers', code='UPSTREAM_ROUTE_REJECTED',
                                     httpStatus=404, upstreamId='test')
        handler.error.assert_called_once_with(404, 'model_service_error')

    def test_relay_separates_upstream_timeout_and_downstream_disconnect(self):
        for error, phase, code in (
            (TimeoutError(), 'upstream_read', 'TIMEOUT'),
            (BrokenPipeError(), 'downstream_write', 'CONNECTION_DROPPED'),
        ):
            with self.subTest(phase=phase), patch.object(gateway, 'emit') as emit:
                handler = Mock()
                handler.pairing_id = 'pairing'
                handler.operation_id = 'operation'
                response = handler.server.connection.return_value.getresponse.return_value
                response.status = 200
                response.read1.return_value = b'data: chunk\n\n'
                if phase == 'upstream_read':
                    response.read1.side_effect = error
                else:
                    handler.wfile.write.side_effect = error
                gateway.Handler.forward(handler, ('test', None, SERVER_TOKEN), b'{}')
                emit.assert_called_with('box.gateway.stream_failed', 'pairing', 'operation',
                                        phase=phase, code=code, errno=None, upstreamId='test')
                handler.error.assert_not_called()


class Tests(unittest.TestCase):
    def setUp(self):
        self.model = ThreadingHTTPServer(('127.0.0.1', 0), Model)
        self.model.status = 200
        self.model.release = threading.Event()
        self.config = dict(upstream=f'http://127.0.0.1:{self.model.server_port}/v1', upstreamToken=SERVER_TOKEN, token=TOKEN, allowHttp=True)
        self.relay = gateway.Gateway(('127.0.0.1', 0), self.config)
        for server in (self.model, self.relay):
            threading.Thread(target=server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.model.release.set()
        for server in (self.relay, self.model):
            server.shutdown()
            server.server_close()

    def request(self, path='/v1/chat/completions', token=TOKEN, extra=None, body=b'{}'):
        connection = http.client.HTTPConnection('127.0.0.1', self.relay.server_port, timeout=3)
        self.addCleanup(connection.close)
        headers = {'Authorization': 'Bearer ' + token, **(extra or {})}
        connection.request('POST', path, body=body, headers=headers)
        return connection.getresponse()

    def test_stream_is_flushed_before_completion_and_preserves_tools_images(self):
        body = json.dumps({'messages': [{'role': 'user', 'content': [{'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,AA=='}}]}], 'tools': [{'type': 'function', 'function': {'name': 'read'}}]}).encode()
        response = self.request(body=body)
        self.assertEqual(response.status, 200)
        self.assertIn(b'tool_calls', response.readline())
        self.assertFalse(self.model.release.is_set())
        self.assertEqual(self.model.received, ('Bearer ' + SERVER_TOKEN, body))
        self.model.release.set()
        self.assertIn(b'[DONE]', response.read())

    def test_wrong_credential_does_not_reach_model(self):
        self.assertEqual(self.request(token='wrong').status, 401)
        self.assertFalse(hasattr(self.model, 'received'))

    def test_diagnostics_correlate_the_authenticated_pair_without_forwarding_the_header(self):
        with tempfile.TemporaryDirectory() as directory:
            owner = 'a' * 64
            client = 'paired-credential-test-only-' + 'a' * 32
            pair = '390e02f4-bbe9-4ba3-aa31-8b307eba5b9a'
            operation = '38f77abc-2950-428a-91ed-fa44549fc4be'
            path = Path(directory) / 'clients.json'
            path.write_text(json.dumps({owner: client}))
            path.with_name('pairing-' + owner).write_text(pair)
            self.relay.config['clientTokensFile'] = str(path)
            self.model.release.set()
            with patch.object(gateway, 'emit') as emit:
                result = self.request(token=client, extra={'X-Quantum-Operation-Id': operation})
                self.assertEqual(result.status, 200)
                result.read()
                emit.assert_called_once_with('box.gateway.upstream_selected', pair, operation, upstreamId='legacy')
            self.assertIsNone(self.model.received_operation)

    def test_ota_gateway_only_relays_matching_desktop_release(self):
        self.relay.release = "1.2.0"
        for path in ("/v1/chat/completions", "/app/1.1.0/v1/chat/completions"):
            self.assertEqual(self.request(path=path).status, 409)
        self.assertFalse(hasattr(self.model, 'received'))
        response = self.request(path="/app/1.2.0/v1/chat/completions")
        self.assertEqual(response.status, 200)
        self.assertIn(b'tool_calls', response.readline())
        self.model.release.set()
        self.assertIn(b'[DONE]', response.read())

    def test_upload_credentials_require_individual_gateway_authentication(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            clients = root / 'clients.json'
            paired = ['paired-desktop-one-test-secret-123', 'paired-desktop-two-test-secret-123']
            clients.write_text(json.dumps(dict(zip(('a' * 64, 'b' * 64), paired))))
            self.relay.config['clientTokensFile'] = str(clients)
            self.relay.release = '1.2.0'
            config, serial, token = (root / name for name in ('config.json', 'serial-number', 'token'))
            endpoint = 'http://logs.example.invalid:9003/api/v1/diagnostics/logs'
            config.write_text(json.dumps({'enabled': True, 'endpoint': endpoint}))
            serial.write_text('BOX-FIXTURE-001\n')
            token.write_text('box-upload-fixture-token')

            def request(credentials, extra=None):
                with closing(http.client.HTTPConnection('127.0.0.1', self.relay.server_port, timeout=3)) as client:
                    client.request('GET', '/app/1.2.0/v1/diagnostics/credentials',
                                   headers={'Authorization': 'Bearer ' + credentials, **(extra or {})})
                    response = client.getresponse()
                    return response.status, response.getheader('Cache-Control'), json.loads(response.read())

            with patch.multiple('diagnostic_events', CONFIG_FILE=config, SERIAL_FILE=serial, TOKEN_FILE=token):
                for auth in (TOKEN, 'wrong', 'box-upload-fixture-token'):
                    self.assertEqual(request(auth)[0], 401)
                self.assertEqual(request(paired[0], {'Origin': 'https://example.invalid'})[0], 401)
                for auth in paired:
                    self.assertEqual(request(auth), (200, 'no-store', {
                        'serialNumber': 'BOX-FIXTURE-001', 'endpoint': endpoint, 'token': 'box-upload-fixture-token',
                    }))
                token.unlink()
                status, _, body = request(paired[0])
                self.assertEqual(status, 503)
                self.assertNotIn('token', body)
            self.assertFalse(hasattr(self.model, 'received_auth'))

    def test_local_health_does_not_require_upstream_models(self):
        self.model.status = 503
        connection = http.client.HTTPConnection('127.0.0.1', self.relay.server_port, timeout=3)
        self.addCleanup(connection.close)
        connection.request('GET', '/health')
        self.assertEqual(connection.getresponse().status, 200)
        self.assertFalse(hasattr(self.model, 'received'))

    def test_individual_client_credentials_can_be_revoked(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'clients.json'
            a, b = 'client-a-' + 'a' * 32, 'client-b-' + 'b' * 32
            path.write_text(json.dumps({'a': a, 'b': b}))
            self.relay.config['clientTokensFile'] = str(path)
            self.model.release.set()
            response = self.request(token=a)
            self.assertEqual(response.status, 200)
            response.read()
            path.write_text(json.dumps({'b': b}))
            response = self.request(token=a)
            self.assertEqual(response.status, 401)
            response.read()
            response = self.request(token=b)
            self.assertEqual(response.status, 200)
            response.read()

    def test_browser_origins_are_rejected(self):
        self.assertEqual(self.request(extra={'Origin': 'https://example.com'}).status, 401)

    def test_arbitrary_routes_and_queries_are_rejected(self):
        for path in ('/v1/chat/completions?target=other', '/v1/files', 'http://example.com/v1/models'):
            self.assertEqual(self.request(path).status, 404)

    def test_upstream_error_is_redacted(self):
        self.model.release.set()
        self.model.status = 401
        response = self.request()
        self.assertEqual(response.status, 401)
        self.assertNotIn(b'tool_calls', response.read())

    def test_chunked_request_is_rejected(self):
        self.assertEqual(self.request(extra={'Transfer-Encoding': 'chunked'}).status, 400)

    def test_loopback_and_tls_configuration_are_enforced(self):
        with self.assertRaises(ValueError):
            gateway.Gateway(('0.0.0.0', 0), self.config)
        with self.assertRaises(ValueError):
            gateway.Gateway(('127.0.0.1', 0), {**self.config, 'allowHttp': False})
        with self.assertRaises(ValueError):
            gateway.Gateway(('127.0.0.1', 0), {**self.config, 'upstreamInterfaces': ['invalid/interface']})

    @unittest.skipUnless(hasattr(gateway.socket, 'SO_BINDTODEVICE'), 'Linux interface routing')
    def test_interface_selection_falls_back_before_any_request_is_sent(self):
        class Socket:
            def __init__(self, fails):
                self.fails = fails
                self.closed = False
            def settimeout(self, _timeout): pass
            def setsockopt(self, *_args): pass
            def connect(self, _target):
                if self.fails: raise OSError('unavailable')
            def close(self): self.closed = True
        failed, connected = Socket(True), Socket(False)
        with patch.object(gateway.socket, 'getaddrinfo', return_value=[(2, 1, 6, '', ('192.0.2.1', 80))]), \
             patch.object(gateway.socket, 'socket', side_effect=[failed, connected]):
            self.assertIs(gateway.connect_interfaces(('example.test', 80), ['eth0', 'wlan0'], 300), connected)
        self.assertTrue(failed.closed)

    def test_model_discovery_uses_server_credential(self):
        connection = http.client.HTTPConnection('127.0.0.1', self.relay.server_port, timeout=3)
        self.addCleanup(connection.close)
        connection.request('GET', '/v1/models', headers={'Authorization': 'Bearer ' + TOKEN})
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertEqual(json.loads(response.read())['data'][0]['id'], 'test-model')
        self.assertEqual(self.model.received_auth, 'Bearer ' + SERVER_TOKEN)

    def test_large_body_is_rejected_before_reading(self):
        self.assertEqual(self.request(extra={'Content-Length': str(33 * 1024 * 1024)}, body=b'').status, 413)


@unittest.skipUnless(os.name == 'nt', 'Windows launcher configuration')
class LauncherTests(unittest.TestCase):
    def test_generated_profiles_keep_arrays_default_route_and_no_literal_credential(self):
        repo = Path(__file__).parents[2]
        if not (repo / 'src/Quantum.Harness.Upstream/package.json').exists():
            self.skipTest('Pinned upstream submodule is not initialized')
        with tempfile.TemporaryDirectory() as state:
            env = {**os.environ, 'LOCALAPPDATA': state, 'QUANTUM_GATEWAY_TOKEN': TOKEN}
            command = ['pwsh', '-NoProfile', '-File', str(repo / 'scripts/dev/Start-HarnessNext.ps1'),
                       '-Model', 'test-model', '-ConfigureOnly']
            subprocess.run(command, env=env, check=True, capture_output=True)
            path = Path(state) / 'QuantumHarnessNext/preview-harness/profiles/web/cordis.patch.yml'
            data = path.read_text(encoding='utf-8-sig')
            rows = json.loads(data)
            self.assertIsInstance(rows, list)
            provider = rows[0]['config']['providers']['quantum-box']
            self.assertEqual(provider['models'][0]['input'], ['text'])
            self.assertEqual(rows[1]['config'], {'provider': 'quantum-box', 'model': 'test-model'})
            self.assertNotIn(TOKEN, data)
            path.write_text('[]\n', encoding='utf-8')
            subprocess.run(command, env=env, check=True, capture_output=True)
            self.assertEqual(path.read_text(), '[]\n')
            subprocess.run(command + ['-Surface', 'Desktop', '-ImageInput', '-DisableThinking'], env=env, check=True, capture_output=True)
            desktop = json.loads((path.parent.parent / 'desktop/cordis.patch.yml').read_text(encoding='utf-8-sig'))
            provider = desktop[0]['config']['providers']['quantum-box']
            self.assertEqual(provider['models'][0]['input'], ['text', 'image'])
            self.assertFalse(provider['compat']['chatTemplateKwargs']['enable_thinking'])


if __name__ == '__main__':
    unittest.main()
