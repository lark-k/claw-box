"""Loopback model relay for the Quantum box; no agent or tool execution."""

import argparse
import errno
import hmac
import http.client
import json
import logging
import os
from pathlib import Path
import re
import signal
import socket
import ssl
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

try:
    from diagnostic_events import desktop_upload_credentials, emit, identifier
except ImportError:  # Standalone gateway distributions can omit the diagnostics producer.
    def emit(*_args, **_details):
        pass

    def identifier(_value):
        return None

    def desktop_upload_credentials():
        raise ValueError("Log upload is unavailable")


AUTO_MODEL = 'quantum-auto'
MODEL_REJECTIONS = {404, 410, 429, 503}
RELAY_ERRORS = (OSError, http.client.HTTPException)


def failure_details(error):
    number = getattr(error, 'errno', None)
    if isinstance(error, TimeoutError) or number == errno.ETIMEDOUT:
        code = 'TIMEOUT'
    elif isinstance(error, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError,
                            http.client.RemoteDisconnected, http.client.IncompleteRead)):
        code = 'CONNECTION_DROPPED'
    elif isinstance(error, ConnectionRefusedError):
        code = 'CONNECTION_REFUSED'
    elif isinstance(error, socket.gaierror):
        code = 'DNS'
    elif isinstance(error, ssl.SSLError):
        code = 'TLS'
    elif isinstance(error, http.client.HTTPException):
        code = 'PROTOCOL'
    elif isinstance(error, (ValueError, TypeError)):
        code = 'INVALID_RESPONSE'
    else:
        code = 'IO'
    return {'code': code, 'errno': number}


def model_priority(route):
    _, model = route
    size_match = re.search(r'(?:^|[^a-z0-9])(\d+(?:\.\d+)?)b(?:$|[^a-z0-9])', model, re.I)
    version_match = re.search(r'\bqwen[- ]?(\d+)(?:\.(\d+))?', model, re.I)
    size = float(size_match[1]) if size_match else 0
    major, minor = (int(version_match[1]), int(version_match[2] or 0)) if version_match else (0, 0)
    return size == 122, major, minor, size


class Gateway(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, config):
        entries = config.get('upstreams')
        if entries is None:
            entries = [{'id': 'legacy', 'upstream': config['upstream'], 'upstreamToken': config['upstreamToken']}]
            self.multi = False
        else:
            self.multi = True
        if not isinstance(entries, list) or not 1 <= len(entries) <= 16:
            raise ValueError('upstreams must be a nonempty list of at most 16 servers')
        self.entries = []
        seen = set()
        for entry in entries:
            if not isinstance(entry, dict) or not isinstance(entry.get('id'), str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', entry['id']) or entry['id'] in seen:
                raise ValueError('invalid or duplicate upstream id')
            seen.add(entry['id'])
            upstream = urlsplit(entry.get('upstream', ''))
            if (upstream.scheme not in ('https', 'http') or not upstream.hostname
                    or upstream.username or upstream.password or upstream.query or upstream.fragment
                    or upstream.path.rstrip('/') != '/v1'):
                raise ValueError('upstream must be an HTTP(S) /v1 URL without credentials or query')
            if upstream.scheme == 'http' and not config.get('allowHttp', False):
                raise ValueError('HTTP upstream requires explicit allowHttp for development')
            credential = entry.get('upstreamToken')
            if not isinstance(credential, str) or len(credential) < 16 or any(c.isspace() for c in credential):
                raise ValueError('invalid upstream credential')
            self.entries.append((entry['id'], upstream, credential))
        token = config.get('token')
        if not isinstance(token, str) or len(token) < 16 or any(c.isspace() for c in token):
            raise ValueError('invalid client credential')
        if address[0] != '127.0.0.1':
            raise ValueError('gateway must bind to 127.0.0.1; use authenticated SSH forwarding')
        interfaces = config.get('upstreamInterfaces', [])
        if (not isinstance(interfaces, list) or len(interfaces) > 8 or
                any(not isinstance(i, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,15}', i) for i in interfaces)):
            raise ValueError('upstreamInterfaces must contain valid interface names')
        if interfaces and not hasattr(socket, 'SO_BINDTODEVICE'):
            raise ValueError('upstreamInterfaces require Linux SO_BINDTODEVICE')
        clients = config.get('clientTokensFile')
        if clients is not None and (not isinstance(clients, str) or not Path(clients).is_absolute()):
            raise ValueError('clientTokensFile must be an absolute path')
        self.config = config
        self.release = None
        self.upstream = self.entries[0][1]
        self.catalog = {}
        self.catalog_at = 0
        self.catalog_lock = threading.Lock()
        super().__init__(address, Handler)

    def connection(self, endpoint, timeout):
        connection_type = http.client.HTTPSConnection if endpoint.scheme == 'https' else http.client.HTTPConnection
        upstream = connection_type(endpoint.hostname, endpoint.port, timeout=timeout)
        if self.config.get('upstreamInterfaces'):
            upstream._create_connection = lambda address, timeout, source_address=None: connect_interfaces(
                address, self.config['upstreamInterfaces'], timeout)
        return upstream

    def discover_one(self, entry, ids):
        name, endpoint, credential = entry
        upstream = self.connection(endpoint, 5)
        try:
            upstream.request('GET', '/v1/models', headers={'Authorization': 'Bearer ' + credential, 'Accept-Encoding': 'identity'})
            response = upstream.getresponse()
            if response.status != 200:
                emit('box.gateway.upstream_failed', *ids, phase='catalog', code='HTTP_STATUS',
                     httpStatus=response.status, upstreamId=name)
                return {}
            raw = response.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                raise ValueError('Catalog exceeds size limit')
            data = json.loads(raw)
            if not isinstance(data, dict) or not isinstance(data.get('data'), list) or len(data['data']) > 1000:
                raise ValueError('Invalid catalog envelope')
            result = {}
            for item in data['data']:
                model = item.get('id') if isinstance(item, dict) else None
                if isinstance(model, str) and 0 < len(model) <= 256 and not any(ord(c) < 32 for c in model):
                    result[name + '::' + model] = (entry, model)
            return result
        except (*RELAY_ERRORS, ValueError, TypeError) as error:
            emit('box.gateway.upstream_failed', *ids, phase='catalog', upstreamId=name, **failure_details(error))
            return {}
        finally:
            upstream.close()

    def discover(self, ids=(None, None)):
        with self.catalog_lock:
            if time.monotonic() - self.catalog_at >= 20:
                with ThreadPoolExecutor(max_workers=len(self.entries)) as pool:
                    results = list(pool.map(lambda entry: self.discover_one(entry, ids), self.entries))
                self.catalog = {key: value for result in results for key, value in result.items()}
                self.catalog_at = time.monotonic()
            return dict(self.catalog)


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(15)
        super().setup()

    protocol_version = 'HTTP/1.1'

    def log_message(self, *_args):
        pass  # Request bodies, URLs and credentials never enter access logs.

    def error(self, status, code):
        ids = (getattr(self, 'pairing_id', None), getattr(self, 'operation_id', None))
        emit('box.gateway.request_failed', *ids,
             phase='gateway', code='HTTP_STATUS', httpStatus=status)
        self.close_connection = True
        body = json.dumps({'error': {'code': code, 'message': code}}).encode()
        try:
            self.send_response(status)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Connection', 'close')
            self.end_headers()
            self.wfile.write(body)
        except OSError as error:
            emit('box.gateway.stream_failed', *ids, phase='downstream_write', **failure_details(error))

    def do_GET(self):
        if self.path == '/health':
            self.send_response(200)
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        self.relay()

    def do_POST(self):
        self.relay()

    def relay(self):
        authorization = self.headers.get('Authorization', '')
        accepted, self.pairing_id = client_identity(self.server.config, authorization)
        self.operation_id = identifier(self.headers.get('X-Quantum-Operation-Id'))
        if self.headers.get('Origin') or not accepted:
            self.error(401, 'unauthorized')
            return
        if self.server.release is not None:
            prefix = f'/app/{self.server.release}'
            if not self.path.startswith(prefix + '/'):
                self.error(409, 'release_mismatch')
                return
            self.path = self.path[len(prefix):]
        if self.command == 'GET' and self.path == '/v1/diagnostics/credentials':
            # The shared model token is accepted for model traffic only.
            if (len(self.headers.get_all('Authorization', [])) != 1
                    or hmac.compare_digest(authorization.encode(), ('Bearer ' + self.server.config['token']).encode())):
                self.error(401, 'unauthorized')
                return
            try:
                payload = json.dumps(desktop_upload_credentials(), separators=(',', ':')).encode()
            except (OSError, ValueError, RecursionError):
                self.error(503, 'log_upload_credentials_unavailable')
                return
            self.close_connection = True
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(payload)))
            self.send_header('Connection', 'close')
            self.end_headers()
            self.wfile.write(payload)
            return
        if (self.command, self.path) not in {('GET', '/v1/models'), ('POST', '/v1/chat/completions')}:
            self.error(404, 'unsupported_endpoint')
            return
        if self.headers.get('Transfer-Encoding') or len(self.headers.get_all('Content-Length', [])) > 1:
            self.error(400, 'invalid_framing')
            return
        try:
            size = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            self.error(400, 'invalid_length')
            return
        if not 0 <= size <= 32 * 1024 * 1024:
            self.error(413, 'request_too_large')
            return
        self.connection.settimeout(300)
        try:
            body = self.rfile.read(size)
        except OSError as error:
            emit('box.gateway.stream_failed', self.pairing_id, self.operation_id,
                 phase='request_body', **failure_details(error))
            self.error(408, 'request_timeout')
            return
        if len(body) != size:
            self.error(400, 'incomplete_request')
            return
        if self.server.multi:
            request_ids = (self.pairing_id, self.operation_id)
            catalog = self.server.discover(request_ids)
            if self.command == 'GET':
                if not catalog:
                    emit('box.gateway.model_unavailable', *request_ids, phase='catalog', code='EMPTY_CATALOG')
                ids = [AUTO_MODEL, *catalog] if catalog else []
                payload = json.dumps({'object': 'list', 'data': [{'id': key, 'object': 'model'} for key in ids]}).encode()
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.send_header('Content-Length', str(len(payload)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(payload)
                return
            try:
                request = json.loads(body)
                model = request.get('model') if isinstance(request, dict) else None
                automatic = model == AUTO_MODEL
                route = catalog.get(model) if isinstance(model, str) and not automatic else None
                # Existing paired clients may still send the previously configured raw ID.
                # Admit it only when exactly one discovered upstream serves that ID.
                if not automatic and route is None and model == self.server.config.get('model'):
                    matches = [value for value in catalog.values() if value[1] == model]
                    route = matches[0] if len(matches) == 1 else None
            except (ValueError, TypeError):
                self.error(400, 'invalid_request')
                return
            candidates = sorted(catalog.values(), key=model_priority, reverse=True) if automatic else (
                [route] if route is not None else [])
            if not candidates:
                emit('box.gateway.model_unavailable', *request_ids, phase='route',
                     code='MODEL_NOT_IN_CATALOG' if catalog else 'EMPTY_CATALOG')
                self.error(503 if automatic else 404, 'model_unavailable')
                return
            for entry, actual_model in candidates:
                request['model'] = actual_model
                encoded = json.dumps(request, separators=(',', ':')).encode('utf-8')
                if self.forward(entry, encoded, automatic):
                    return
            emit('box.gateway.model_unavailable', *request_ids, phase='route', code='ALL_CANDIDATES_FAILED')
            self.error(503, 'model_service_unavailable')
            return
        self.forward(self.server.entries[0], body)

    def forward(self, entry, body, automatic=False):
        """Return False only if an automatic route can safely try another model."""
        name, endpoint, credential = entry
        upstream = self.server.connection(endpoint, 5 if automatic else 300)
        started = False
        ids = (self.pairing_id, self.operation_id)
        phase = 'upstream_connect'
        try:
            try:
                upstream.connect()
                if automatic:
                    upstream.sock.settimeout(300)
            except RELAY_ERRORS as error:
                if automatic:
                    emit('box.gateway.upstream_failed', *ids, phase=phase, upstreamId=name, **failure_details(error))
                    return False
                raise
            # The target and headers come from the selected catalog entry.
            phase = 'upstream_request'
            upstream.request(self.command, self.path, body=body, headers={
                'Authorization': 'Bearer ' + credential,
                'Content-Type': 'application/json', 'Accept-Encoding': 'identity',
            })
            phase = 'upstream_headers'
            response = upstream.getresponse()
            phase = 'downstream_write'
            if response.status != 200:
                rejected_route = response.status in (404, 410)
                emit('box.gateway.model_unavailable' if rejected_route else 'box.gateway.upstream_failed', *ids,
                     phase='upstream_headers', code='UPSTREAM_ROUTE_REJECTED' if rejected_route else 'HTTP_STATUS',
                     httpStatus=response.status, upstreamId=name)
                if automatic and response.status in MODEL_REJECTIONS:
                    return False
                # Do not expose upstream diagnostics that could contain secrets.
                self.error(response.status if 400 <= response.status < 600 else 502, 'model_service_error')
                return True
            self.send_response(200)
            self.send_header('Content-Type', response.getheader('Content-Type', 'application/json'))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Connection', 'close')
            started = True
            self.end_headers()
            if self.command == 'POST':
                emit('box.gateway.upstream_selected', *ids, upstreamId=name)
            self.close_connection = True
            while True:
                phase = 'upstream_read'
                chunk = response.read1(65536)
                if not chunk:
                    if response.length:
                        raise http.client.IncompleteRead(b'', response.length)
                    break
                phase = 'downstream_write'
                self.wfile.write(chunk)
                self.wfile.flush()
        except RELAY_ERRORS as error:
            emit('box.gateway.stream_failed', *ids, phase=phase, upstreamId=name, **failure_details(error))
            if not started:
                self.error(502, 'model_service_unavailable')
            # After headers, close the stream without synthesizing a success/DONE.
        finally:
            upstream.close()
        return True


def authorized(config, header):
    return client_identity(config, header)[0]


def client_identity(config, header):
    candidate = header.encode()
    if hmac.compare_digest(candidate, ('Bearer ' + config['token']).encode()):
        return True, None
    path = config.get('clientTokensFile')
    if not path:
        return False, None
    try:
        source = Path(path)
        if source.is_symlink() or source.stat().st_size > 256 * 1024:
            return False, None
        clients = json.loads(source.read_text(encoding='utf-8'))
        if not isinstance(clients, dict) or len(clients) > 1000:
            return False, None
        for key, value in clients.items():
            if isinstance(value, str) and 32 <= len(value) <= 128 and hmac.compare_digest(candidate, ('Bearer ' + value).encode()):
                pairing = None
                if re.fullmatch(r'[0-9a-f]{64}', key):
                    try:
                        pairing = identifier(source.with_name('pairing-' + key).read_text(encoding='ascii'))
                    except (OSError, ValueError):
                        pass
                return True, pairing
    except (OSError, ValueError, TypeError):
        pass
    return False, None


def connect_interfaces(address, interfaces, timeout):
    """Try each interface only while connecting; never replay an HTTP request."""
    last_error = None
    for interface in interfaces:
        for family, socktype, proto, _canonname, target in socket.getaddrinfo(
                address[0], address[1], type=socket.SOCK_STREAM):
            connection = socket.socket(family, socktype, proto)
            try:
                connection.settimeout(min(timeout, 5))
                connection.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, interface.encode() + b'\0')
                connection.connect(target)
                connection.settimeout(timeout)
                return connection
            except OSError as error:
                last_error = error
                connection.close()
    raise last_error or OSError('No upstream address available')


def main():
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True, help='Private JSON config outside the repository')
    parser.add_argument('--port', type=int, default=18792)
    args = parser.parse_args()
    with open(args.config, encoding='utf-8-sig') as source:
        config = json.load(source)
    try:
        boot_id = identifier(Path('/proc/sys/kernel/random/boot_id').read_text(encoding='ascii').strip())
    except OSError:
        boot_id = None
    lifecycle = {'bootId': boot_id, 'processId': os.getpid()}
    stop_reason = 'SERVER_EXIT'
    with Gateway(('127.0.0.1', args.port), config) as server:
        application = Path(__file__).resolve().parent.parent
        if application.parent == Path('/opt/clawbox-ota/releases'):
            server.release = application.name
        server.daemon_threads = False
        # shutdown must run outside serve_forever's thread. Closing the server
        # then waits for existing requests while the service stop deadline applies.
        def shutdown_server():
            emit('box.gateway.stopping', reason='SIGTERM', **lifecycle)
            server.shutdown()

        def stop(*_):
            nonlocal stop_reason
            if stop_reason == 'SIGTERM':
                return
            stop_reason = 'SIGTERM'
            threading.Thread(target=shutdown_server).start()

        signal.signal(signal.SIGTERM, stop)
        print(f'Quantum model gateway listening on 127.0.0.1:{server.server_port}', flush=True)
        emit('box.gateway.started', reason='SERVICE_START', **lifecycle)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            stop_reason = 'KEYBOARD_INTERRUPT'
    emit('box.gateway.stopped', reason=stop_reason, **lifecycle)


if __name__ == '__main__':
    main()
