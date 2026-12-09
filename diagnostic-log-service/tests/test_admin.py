from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import re
import unittest

from fastapi.testclient import TestClient
from pymongo.errors import AutoReconnect

from diagnostic_log_service.admin import ADMIN_ROUTE, FORM_MAX_BYTES, MEMO_MAX_CHARS
from diagnostic_log_service.app import ROUTE, create_app
from diagnostic_log_service.config import Identity
from test_receiver import RecordingStore, event, headers, settings


PASSWORD = b"private-test-admin-passphrase"
BASIC_AUTH = ("admin", PASSWORD.decode("ascii"))


def register(client, **metadata):
    page = client.get(ADMIN_ROUTE, auth=BASIC_AUTH)
    csrf = re.search(r'name="csrf" value="([a-f0-9]+)"', page.text)[1]
    return client.post(ADMIN_ROUTE, auth=BASIC_AUTH, data={"csrf": csrf, **metadata})


def issued_credentials(response):
    serial, token = re.findall(r"<dd><code>(.*?)</code></dd>", response.text)
    return serial, token


class RecordingRegistry(RecordingStore):
    def __init__(self):
        super().__init__()
        self.boxes = {}

    async def register_box(self, serial, digest, metadata):
        if self.unavailable:
            raise AutoReconnect("temporary MongoDB failure")
        self.boxes[digest] = {"_id": serial, "created_at": datetime.now(timezone.utc), "metadata": metadata}

    async def list_boxes(self, offset, limit):
        return list(self.boxes.values())[offset:offset + limit]

    async def box_serial_for_token(self, digest):
        box = self.boxes.get(digest)
        return box["_id"] if box else None


class AdminTests(unittest.TestCase):
    def setUp(self):
        self.store = RecordingRegistry()
        config = replace(settings(), admin_password=PASSWORD)
        self.client = self.enterContext(TestClient(create_app(config, self.store)))

    def test_admin_is_disabled_by_default(self):
        with TestClient(create_app(settings(), RecordingRegistry())) as client:
            self.assertEqual(client.get(ADMIN_ROUTE, auth=BASIC_AUTH).status_code, 404)

    def test_admin_requires_basic_auth_and_csrf(self):
        self.assertEqual(self.client.get(ADMIN_ROUTE).status_code, 401)
        self.assertEqual(self.client.get(ADMIN_ROUTE, auth=("admin", "incorrect")).status_code, 401)
        self.assertEqual(self.client.post(ADMIN_ROUTE, auth=BASIC_AUTH, data={"csrf": "wrong"}).status_code, 403)
        self.assertEqual(self.client.post(ADMIN_ROUTE, auth=BASIC_AUTH, content=b"x" * (FORM_MAX_BYTES + 1), headers={
            "content-type": "application/x-www-form-urlencoded",
        }).status_code, 403)
        self.assertEqual(self.store.boxes, {})

    def test_registered_token_uploads_and_only_digest_is_stored(self):
        response = register(self.client)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertIn("frame-ancestors 'none'", response.headers["content-security-policy"])
        serial, token = issued_credentials(response)
        self.assertRegex(serial, r"^BOX-[0-9A-F]{16}$")
        digest = hashlib.sha256(token.encode("ascii")).digest()
        self.assertEqual(self.store.boxes[digest]["_id"], serial)
        self.assertEqual(self.store.boxes[digest]["metadata"], {})
        self.assertNotIn(token, repr(self.store.boxes))
        page = self.client.get(ADMIN_ROUTE, auth=BASIC_AUTH)
        self.assertIn(serial, page.text)
        self.assertNotIn(token, page.text)

        response = self.client.post(ROUTE, headers=headers(token), json={
            "serialNumber": serial, "events": [event(component="box.diagnostics")],
        })
        self.assertEqual(response.status_code, 200)
        identity, reported, _ = self.store.batches[0]
        self.assertEqual((identity, reported), (Identity("box", serial), serial))

    def test_metadata_is_saved_and_escaped_in_the_registry(self):
        response = register(self.client, customer="  客户 <A&B>  ", brand="ClawBox", model="RK3568", asset_tag="")
        self.assertEqual(response.status_code, 201)
        serial, _token = issued_credentials(response)
        record, = self.store.boxes.values()
        self.assertEqual(record["metadata"], {
            "customer": "客户 <A&B>", "brand": "ClawBox", "model": "RK3568",
        })
        listing = self.client.get(ADMIN_ROUTE, auth=BASIC_AUTH).text
        self.assertIn(serial, listing)
        self.assertIn("客户 &lt;A&amp;B&gt;", listing)
        self.assertNotIn("<A&B>", listing)

    def test_invalid_metadata_does_not_issue_credentials(self):
        for metadata in ({"brand": "x" * 101}, {"customer": "line\nbreak"}, {"unexpected": "value"}):
            with self.subTest(metadata=metadata):
                self.assertEqual(register(self.client, **metadata).status_code, 400)
        self.assertEqual(self.store.boxes, {})

    def test_memo_preserves_lines_and_is_escaped_in_its_own_column(self):
        response = register(self.client, memo="Installation\r\nCheck <port> & cable")
        self.assertEqual(response.status_code, 201)
        record, = self.store.boxes.values()
        self.assertEqual(record["metadata"]["memo"], "Installation\nCheck <port> & cable")
        listing = self.client.get(ADMIN_ROUTE, auth=BASIC_AUTH).text
        self.assertIn('<th scope="col">Memo</th>', listing)
        self.assertIn('Installation\nCheck &lt;port&gt; &amp; cable', listing)

    def test_memo_accepts_maximum_unicode_length_and_rejects_longer_text(self):
        memo = "𠀋" * MEMO_MAX_CHARS
        self.assertEqual(register(self.client, memo=memo).status_code, 201)
        self.assertEqual(register(self.client, memo=memo + "x").status_code, 400)
        self.assertEqual(len(self.store.boxes), 1)

    def test_registry_write_failure_does_not_return_credentials(self):
        self.store.unavailable = True
        with self.assertLogs("diagnostic_log_service.admin", level="WARNING"):
            response = register(self.client)
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("Log upload token", response.text)

    def test_registry_page_lists_more_than_one_page(self):
        for index in range(51):
            self.store.boxes[index] = {"_id": f"BOX-{index:03}", "created_at": datetime.now(timezone.utc)}
        first = self.client.get(ADMIN_ROUTE, auth=BASIC_AUTH)
        self.assertIn("Next page", first.text)
        self.assertIn("<td>—</td>", first.text)
        self.assertNotIn("BOX-050", first.text)
        second = self.client.get(ADMIN_ROUTE + "?page=2", auth=BASIC_AUTH)
        self.assertIn("Previous page", second.text)
        self.assertIn("BOX-050", second.text)
