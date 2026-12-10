import asyncio
import errno
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/Quantum.ModelGateway"))
import diagnostic_events
from diagnostics_uploader import MAX_BODY, Uploader, post_to_receiver


SERIAL = "BOX-EXAMPLE-001"


class DiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    async def test_events_keep_producer_release_across_uploader_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = Uploader(directory, "1.4.0", None, serial=SERIAL)
            worker.receive({"eventName": "box.gateway.stream_failed", "version": "1.3.0"})
            worker = Uploader(directory, "1.5.0", None, serial=SERIAL)
            worker.receive({"eventName": "box.network.wifi_failed", "version": "1.5.0"})
            worker.record("diagnostics.upload_recovered", "warning")
            events = [json.loads(row) for file in worker.files() for row in file.read_bytes().splitlines()]
            self.assertEqual({event["eventName"]: event["version"] for event in events}, {
                "box.gateway.stream_failed": "1.3.0",
                "box.network.wifi_failed": "1.5.0",
                "diagnostics.upload_recovered": "1.5.0",
            })

    async def test_producer_derives_release_from_its_installed_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            releases = Path(directory) / "releases"
            release_module = releases / "1.4.0" / "diagnostics" / "diagnostic_events.py"
            with patch("diagnostic_events.RELEASE_ROOT", releases):
                self.assertEqual("1.4.0", diagnostic_events.running_release(release_module))
                self.assertIsNone(diagnostic_events.running_release(Path(directory) / "legacy" / "diagnostic_events.py"))
            with patch("diagnostic_events.VERSION", "1.4.0"), \
                 patch.object(diagnostic_events.socket, "AF_UNIX", 1, create=True), \
                 patch("diagnostic_events.socket.socket") as create_socket:
                diagnostic_events.emit("box.gateway.stream_failed")
                payload, _ = create_socket.return_value.__enter__.return_value.sendto.call_args.args
                self.assertEqual("1.4.0", json.loads(payload)["version"])

    async def test_box_posts_the_contract_to_a_receiver(self):
        received = []

        class Receiver(BaseHTTPRequestHandler):
            def do_POST(self):
                if self.path != "/api/v1/diagnostics/logs" or self.headers.get("Authorization") != "Bearer box-fixture":
                    self.send_error(401)
                    return
                received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"policy":{"minimumSeverity":"off","validForSeconds":30,"pollAfterSeconds":5}}')

            def log_message(self, *_args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Receiver) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                for scheme in ("http", "https"):
                    with self.subTest(scheme=scheme), tempfile.TemporaryDirectory() as directory:
                        received.clear()
                        endpoint = urlsplit(f"{scheme}://127.0.0.1:{server.server_port}/api/v1/diagnostics/logs")
                        with patch("diagnostics_uploader.http.client.HTTPSConnection",
                                   wraps=http.client.HTTPConnection) as tls_connection:
                            worker = Uploader(directory, "1.4.0", post_to_receiver(endpoint, "box-fixture"), serial=SERIAL)
                            worker.receive({"eventName": "box.gateway.stream_failed"})
                            file, rows, _ = worker.batch()
                            self.assertTrue(await worker.deliver(file, rows))
                            self.assertTrue(await worker.deliver(None, []))
                        self.assertEqual(2 if scheme == "https" else 0, tls_connection.call_count)
                        self.assertEqual("box.gateway.stream_failed", received[0]["events"][0]["eventName"])
                        self.assertEqual(SERIAL, received[0]["serialNumber"])
                        self.assertEqual({"serialNumber": SERIAL, "events": []}, received[1])
                        self.assertEqual(6, worker.level())
                        self.assertEqual([], worker.batch()[1])
            finally:
                server.shutdown()
                thread.join()

    async def test_batch_limit_includes_json_encoded_serial(self):
        requests = []

        def post(body):
            requests.append(body)
            return 200, {}, None

        with tempfile.TemporaryDirectory() as directory:
            serial = "工" * 40
            worker = Uploader(directory, "1.4.0", post, serial=serial)
            worker.record("box.gateway.stream_failed", "error")
            file = worker.files()[0]
            small = file.read_bytes()
            large = json.dumps("a" * (worker.max_record_bytes - 2)).encode("ascii")
            self.assertEqual(worker.max_record_bytes, len(large))
            file.write_bytes(large + b"\n" + small)
            file, rows, _ = worker.batch()
            self.assertEqual(1, len(rows))
            self.assertTrue(await worker.deliver(file, rows))
            self.assertEqual(MAX_BODY, len(requests[0]))
            self.assertEqual(serial, json.loads(requests[0])["serialNumber"])
            self.assertEqual(1, len(worker.batch()[1]))

    async def test_lost_response_and_restart_keep_event_id_and_emit_one_recovery(self):
        requests = []
        persisted = set()

        def post(body):
            events = json.loads(body)["events"]
            requests.append(events)
            persisted.update(event["eventId"] for event in events)
            if len(requests) == 1:
                raise OSError("response lost")
            return 200, {"policy": {
                "minimumSeverity": "warning", "validForSeconds": 900, "pollAfterSeconds": 300,
            }}, None

        with tempfile.TemporaryDirectory() as directory:
            worker = Uploader(directory, "1.4.0", post, serial=SERIAL)
            worker.receive({"eventName": "box.gateway.stream_failed", "prompt": "sensitive",
                            "phase": "upstream_read", "code": "TIMEOUT"})
            file, rows, _ = worker.batch()
            self.assertFalse(await worker.deliver(file, rows))
            self.assertEqual(1, len(rows))
            worker = Uploader(directory, "1.4.0", post, serial=SERIAL)
            file, rows, _ = worker.batch()
            self.assertTrue(await worker.deliver(file, rows))
            file, rows, _ = worker.batch()
            self.assertTrue(await worker.deliver(file, rows))
            self.assertFalse(worker.batch()[1])
            self.assertEqual(requests[0], requests[1])
            self.assertEqual(2, len(persisted))
            self.assertNotIn("sensitive", json.dumps(requests))
            self.assertEqual({"phase": "upstream_read", "code": "TIMEOUT"}, requests[0][0]["attributes"])
            self.assertEqual("diagnostics.upload_recovered", requests[2][0]["eventName"])

    async def test_off_pauses_pending_delivery_until_policy_expires(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = Uploader(directory, "1.4.0", lambda _: (200, {
                "policy": {"minimumSeverity": "off", "validForSeconds": 30, "pollAfterSeconds": 5},
            }, None), serial=SERIAL)
            worker.receive({"eventName": "box.gateway.stream_failed"})
            await worker.deliver(None, [])
            worker.receive({"eventName": "box.gateway.stream_failed"})
            file, rows, _ = worker.batch()
            self.assertEqual(1, len(rows))
            self.assertFalse(await worker.deliver(file, rows))
            worker.expiry = 0
            self.assertTrue(await worker.deliver(file, rows))

    async def test_invalid_event_is_removed_and_following_event_is_sent(self):
        requests = []

        def post(body):
            requests.append(json.loads(body)["events"])
            return (400, {"eventIndex": 1}, None) if len(requests) == 1 else (200, {}, None)

        with tempfile.TemporaryDirectory() as directory:
            worker = Uploader(directory, "1.4.0", post, serial=SERIAL)
            for _ in range(3):
                worker.receive({"eventName": "box.gateway.stream_failed"})
            file, rows, _ = worker.batch()
            self.assertTrue(await worker.deliver(file, rows))
            self.assertEqual([requests[0][0]], requests[1])
            self.assertEqual([requests[0][2]], requests[2])
            self.assertEqual(1, worker.status["dropped"])

    async def test_collection_continues_while_receiver_is_waiting(self):
        started = threading.Event()
        release = threading.Event()
        requests = []

        def post(body):
            requests.append(json.loads(body)["events"])
            started.set()
            if not release.wait(5):
                raise TimeoutError()
            return 200, {}, None

        with tempfile.TemporaryDirectory() as directory:
            worker = Uploader(directory, "1.4.0", post, serial=SERIAL)
            worker.receive({"eventName": "box.gateway.stream_failed"})
            upload = asyncio.create_task(worker.tick())
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 2))
                worker.receive({"eventName": "box.gateway.stream_failed", "transportDropped": 3})
                self.assertEqual(2, len(worker.batch()[1]))
                self.assertEqual(3, worker.status["dropped"])
                self.assertFalse(upload.done())
            finally:
                release.set()
                await upload
            await worker.tick()
            self.assertEqual([1, 1], [len(batch) for batch in requests])
            self.assertFalse(worker.batch()[1])

    async def test_oversized_head_is_counted_and_does_not_block_delivery(self):
        with tempfile.TemporaryDirectory() as directory:
            requests = []
            worker = Uploader(directory, "1.4.0", lambda body: (requests.append(json.loads(body)) or 200, {}, None), serial=SERIAL)
            worker.record("box.gateway.stream_failed", "error", {"oversized": "a" * MAX_BODY})
            self.assertFalse(worker.files())
            self.assertEqual(1, worker.status["dropped"])
            worker.record("box.gateway.stream_failed", "error")
            file = worker.files()[0]
            file.write_bytes(b'"' + b'x' * MAX_BODY + b'"\n' + file.read_bytes())
            await worker.tick()
            self.assertEqual(1, len(requests[0]["events"]))
            self.assertEqual(2, worker.status["dropped"])
            self.assertFalse(worker.files())

    def test_producer_reports_overflow_on_next_success_only(self):
        client = MagicMock()
        sender = client.__enter__.return_value
        sender.sendto.side_effect = [OSError(errno.EAGAIN, "full"), None, None]
        with patch.object(diagnostic_events.socket, "AF_UNIX", 1, create=True), \
                patch.object(diagnostic_events.socket, "socket", return_value=client), \
                patch.object(diagnostic_events, "_pending_drops", 0), \
                patch.object(diagnostic_events, "_last_overflow_warning", float("-inf")), \
                self.assertLogs(diagnostic_events.LOGGER, level="WARNING") as logs:
            for _ in range(3):
                diagnostic_events.emit("box.gateway.upstream_selected")
        self.assertIn("Unreported drops: 1", logs.output[0])
        messages = [json.loads(call.args[0]) for call in sender.sendto.call_args_list]
        self.assertEqual(1, messages[1]["transportDropped"])
        self.assertNotIn("transportDropped", messages[2])
