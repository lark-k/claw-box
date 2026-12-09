import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from pymongo.errors import AutoReconnect

from diagnostic_log_service.app import ROUTE, create_app
from diagnostic_log_service.config import Identity, Settings
from diagnostic_log_service.contract import MAX_BODY_BYTES


DESKTOP_ID = "841a538a-5ef7-4d7a-8000-01363626fd1d"
BOX_ID = "BOX-EXAMPLE-001"
DESKTOP_TOKEN = "example-desktop-token-for-tests"
BOX_TOKEN = "example-box-token-for-tests"
POLICY = {"minimumSeverity": "warning", "validForSeconds": 900, "pollAfterSeconds": 300}


def headers(token=DESKTOP_TOKEN):
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def event(**fields):
    return {
        "eventId": str(uuid4()), "occurredAt": "2026-12-07T08:14:32.481Z",
        "version": "1.4.0", "severity": "warning", "component": "desktop.diagnostics",
        "eventName": "diagnostics.upload_recovered",
        "attributes": {"outageDurationMs": 36000, "droppedEventCount": 0},
        **fields,
    }


def settings(uri="mongodb://localhost/clawbox_logs_test"):
    return Settings(uri, {
        hashlib.sha256(DESKTOP_TOKEN.encode()).digest(): Identity("desktop", DESKTOP_ID),
        hashlib.sha256(BOX_TOKEN.encode()).digest(): Identity("box", BOX_ID),
    }, POLICY)


class RecordingStore:
    def __init__(self):
        self.batches = []
        self.closed = False
        self.unavailable = False

    async def initialize(self):
        pass

    async def close(self):
        self.closed = True

    async def box_serial_for_token(self, _digest):
        return None

    async def store(self, identity, reported_serial, events):
        if self.unavailable:
            raise AutoReconnect("storage unavailable")
        self.batches.append((identity, reported_serial, events))


class ReceiverTests(unittest.TestCase):
    def setUp(self):
        self.store = RecordingStore()
        self.addCleanup(lambda: self.assertTrue(self.store.closed))
        self.client = self.enterContext(TestClient(create_app(settings(), self.store)))

    def test_desktop_batch_carries_correlation_ids(self):
        pairing = str(uuid4())
        operation = str(uuid4())
        response = self.client.post(ROUTE, headers=headers(), json={
            "events": [event(pairingId=pairing, operationId=operation)],
        })
        self.assertEqual((response.status_code, response.json()), (200, {"policy": POLICY}))
        identity, serial, events = self.store.batches[0]
        self.assertEqual(identity, Identity("desktop", DESKTOP_ID))
        self.assertIsNone(serial)
        self.assertEqual((events[0]["pairing_id"], events[0]["operation_id"]), (pairing, operation))

    def test_box_mismatch_preserves_both_values(self):
        response = self.client.post(ROUTE, headers=headers(BOX_TOKEN), json={
            "serialNumber": "BOX-REPORTED-002",
            "events": [event(component="box.network", eventName="box.network.paired", attributes={})],
        })
        self.assertEqual(response.status_code, 200)
        identity, serial, _events = self.store.batches[0]
        self.assertEqual((identity, serial), (Identity("box", BOX_ID), "BOX-REPORTED-002"))

    def test_desktop_batches_use_box_credential_and_keep_reported_serial(self):
        client_ids = [DESKTOP_ID, str(uuid4())]
        for desktop_id in client_ids:
            response = self.client.post(ROUTE, headers=headers(BOX_TOKEN), json={
                "serialNumber": "BOX-REPORTED-002", "desktopInstallationId": desktop_id, "events": [event()],
            })
            self.assertEqual(response.json(), {"policy": POLICY})
        for (identity, serial, events), desktop_id in zip(self.store.batches, client_ids):
            self.assertEqual((identity.source, identity.authenticated_box_serial), ("desktop", BOX_ID))
            self.assertEqual((serial, identity.desktop_installation_id), ("BOX-REPORTED-002", desktop_id))
            self.assertEqual(events[0]["component"], "desktop.diagnostics")
        self.assertNotEqual(self.store.batches[0][0].source_id, self.store.batches[1][0].source_id)

    def test_desktop_delegation_validates_envelope_and_event_source(self):
        body = {"serialNumber": BOX_ID, "desktopInstallationId": DESKTOP_ID, "events": []}
        self.assertEqual(self.client.post(ROUTE, headers=headers(BOX_TOKEN), json=body).status_code, 200)
        self.assertEqual(self.client.post(ROUTE, headers=headers(), json=body).status_code, 400)
        invalid = self.client.post(ROUTE, headers=headers(BOX_TOKEN), json={**body, "desktopInstallationId": "bad"})
        self.assertEqual(invalid.status_code, 400)
        box_event = event(component="box.network", eventName="box.network.started", attributes={})
        wrong_source = self.client.post(ROUTE, headers=headers(BOX_TOKEN), json={**body, "events": [box_event]})
        self.assertEqual(wrong_source.json(), {"status": 400, "code": "invalid_batch", "eventIndex": 0})
        self.assertEqual(self.store.batches, [])

    def test_policy_polls_do_not_write(self):
        for token, body in [
            (DESKTOP_TOKEN, {"events": []}),
            (BOX_TOKEN, {"serialNumber": BOX_ID, "events": []}),
        ]:
            response = self.client.post(ROUTE, headers=headers(token), json=body)
            self.assertEqual((response.status_code, response.json()), (200, {"policy": POLICY}))
        self.assertEqual(self.store.batches, [])

    def test_missing_or_invalid_authorization(self):
        for authorization in [{}, headers("unknown")]:
            response = self.client.post(ROUTE, headers=authorization, json={"events": []})
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")
            self.assertEqual(response.headers["content-type"], "application/problem+json")

    def test_event_validation_is_indexed_and_precedes_storage(self):
        for fields in [
            {"eventId": "broken"}, {"occurredAt": "2026-12-07T08:14:32-05:00"},
            {"attributes": {"outageDurationMs": True, "droppedEventCount": 0}},
            {"attributes": {"outageDurationMs": 0, "droppedEventCount": 0, "secret": "value"}},
            {"eventName": "unknown"}, {"severity": "off"}, {"operationId": None},
            {"component": "box.diagnostics"}, {"unexpected": "content"},
        ]:
            with self.subTest(fields=fields):
                response = self.client.post(ROUTE, headers=headers(), json={"events": [event(), event(**fields)]})
                self.assertEqual(response.json(), {"status": 400, "code": "invalid_batch", "eventIndex": 1})
        self.assertEqual(self.store.batches, [])

    def test_duplicate_member_in_an_event_returns_its_index(self):
        body = json.dumps({"events": [event(), event()]}).replace(
            '"version": "1.4.0"', '"version": "1.4.0", "version": "2.0.0"', 1,
        )
        response = self.client.post(ROUTE, headers=headers(), content=body)
        self.assertEqual(response.json(), {"status": 400, "code": "invalid_batch", "eventIndex": 0})
        self.assertEqual(self.store.batches, [])

    def test_invalid_envelopes_and_json(self):
        for token, body in [
            (DESKTOP_TOKEN, b'{"sourceId":"spoof","events":[]}'),
            (DESKTOP_TOKEN, b'{"events":[],"serialNumber":"box"}'),
            (DESKTOP_TOKEN, b'{"events":[],"events":[]}'),
            (DESKTOP_TOKEN, b'{"events":[NaN]}'),
            (DESKTOP_TOKEN, b'{"events":["\xff"]}'),
            (BOX_TOKEN, b'{"events":[]}'),
            (BOX_TOKEN, json.dumps({"serialNumber": "\u00e9" * 65, "events": []}).encode()),
        ]:
            with self.subTest(body=body):
                response = self.client.post(ROUTE, headers=headers(token), content=body)
                self.assertEqual(response.status_code, 400)
                self.assertNotIn("eventIndex", response.json())

    def test_exact_body_limit_including_streamed_requests(self):
        prefix = b'{"events":[]}'
        exact = prefix + b" " * (MAX_BODY_BYTES - len(prefix))
        self.assertEqual(self.client.post(ROUTE, headers=headers(), content=exact).status_code, 200)
        response = self.client.post(ROUTE, headers=headers(), content=iter([exact, b" "]))
        self.assertEqual(response.status_code, 413)

    def test_event_count_limit(self):
        events = [event() for _ in range(101)]
        self.assertEqual(self.client.post(ROUTE, headers=headers(), json={"events": events[:100]}).status_code, 200)
        self.assertEqual(self.client.post(ROUTE, headers=headers(), json={"events": events}).status_code, 400)
        self.assertEqual(len(self.store.batches), 1)

    def test_database_error_is_retryable(self):
        self.store.unavailable = True
        with self.assertLogs("diagnostic_log_service.app", level="WARNING"):
            response = self.client.post(ROUTE, headers=headers(), json={"events": [event()]})
        self.assertEqual(response.json(), {"status": 503, "code": "storage_unavailable"})

    def test_only_upload_route_is_exposed(self):
        for path in ("/docs", "/openapi.json", ROUTE + "/"):
            self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.get(ROUTE).status_code, 405)


class SettingsTests(unittest.TestCase):
    def test_service_requires_database_in_uri_even_if_auth_source_is_set(self):
        for uri in ("mongodb://localhost", "mongodb://localhost/", "mongodb://localhost/?authSource=admin"):
            with self.subTest(uri=uri), patch.dict(os.environ, {"DIAGNOSTICS_MONGODB_URI": uri}, clear=True):
                with self.assertRaisesRegex(RuntimeError, "DIAGNOSTICS_MONGODB_URI must include a database name"):
                    with TestClient(create_app()):
                        self.fail("Service started without a database name")

    def test_config_only_accepts_valid_policy_and_unique_digests(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "credentials.json"
            binding = {
                "tokenSha256": hashlib.sha256(BOX_TOKEN.encode()).hexdigest(),
                "source": "box", "sourceId": BOX_ID,
            }
            path.write_text(json.dumps([binding]), encoding="utf-8")
            with patch.dict(os.environ, {
                "DIAGNOSTICS_MONGODB_URI": "mongodb://localhost/clawbox_logs_test",
                "DIAGNOSTICS_CREDENTIALS_FILE": str(path),
            }, clear=True):
                self.assertEqual(Settings.from_environment().policy, POLICY)
                with patch.dict(os.environ, {"DIAGNOSTICS_POLICY_POLL_AFTER_SECONDS": "901"}):
                    with self.assertRaisesRegex(RuntimeError, "policy"):
                        Settings.from_environment()
                with patch.dict(os.environ, {"DIAGNOSTICS_MINIMUM_SEVERITY": "off"}):
                    self.assertEqual(Settings.from_environment().policy["minimumSeverity"], "off")
                path.write_text(json.dumps([binding, binding]), encoding="utf-8")
                with self.assertRaisesRegex(RuntimeError, "credentials"):
                    Settings.from_environment()
