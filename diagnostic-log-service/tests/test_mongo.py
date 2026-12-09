from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import os
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi.testclient import TestClient
from pymongo import MongoClient
from pymongo.errors import AutoReconnect

from diagnostic_log_service.app import ROUTE, create_app
from diagnostic_log_service.storage import MongoLogStore, RETENTION_SECONDS
from test_admin import PASSWORD, issued_credentials, register
from test_receiver import BOX_ID, BOX_TOKEN, DESKTOP_ID, event, headers, settings


TEST_MONGO_URI = os.environ.get("DIAGNOSTICS_TEST_MONGODB_URI")


@unittest.skipUnless(TEST_MONGO_URI, "Set DIAGNOSTICS_TEST_MONGODB_URI to a disposable MongoDB server")
class MongoIntegrationTests(unittest.TestCase):
    def setUp(self):
        database = f"clawbox_logs_test_{uuid4().hex}"
        uri = urlsplit(TEST_MONGO_URI)._replace(path=f"/{database}").geturl()
        mongo = self.enterContext(MongoClient(uri, serverSelectionTimeoutMS=5000))
        self.addCleanup(mongo.drop_database, database)
        self.collection = mongo[database].diagnostic_events
        self.store = MongoLogStore(uri)
        config = replace(settings(uri), admin_password=PASSWORD)
        self.client = self.enterContext(TestClient(create_app(config, self.store)))
        self.box_collection = mongo[database].diagnostic_boxes

    def test_admin_issues_credentials_recorded_in_mongo_and_accepted_by_receiver(self):
        response = register(
            self.client, customer="Example Co.", brand="ClawBox", model="RK3568",
            asset_tag="A-001", memo="Installation notes\nRack 3",
        )
        self.assertEqual(response.status_code, 201)
        serial, token = issued_credentials(response)
        box = self.box_collection.find_one({"_id": serial})
        self.assertEqual(box["token_sha256"], hashlib.sha256(token.encode("ascii")).digest())
        self.assertIn("created_at", box)
        self.assertEqual(box["metadata"], {
            "customer": "Example Co.", "brand": "ClawBox", "model": "RK3568", "asset_tag": "A-001",
            "memo": "Installation notes\nRack 3",
        })
        response = self.client.post(ROUTE, headers=headers(token), json={
            "serialNumber": serial, "events": [event(component="box.diagnostics")],
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.collection.find_one({"source_id": serial})["reported_serial_number"], serial)

    def post_desktop(self, *events):
        return self.client.post(ROUTE, headers=headers(), json={"events": events})

    def test_desktop_retry_scope_and_serial_audit(self):
        desktop = event()
        body = {"serialNumber": "BOX-REPORTED-002", "desktopInstallationId": DESKTOP_ID, "events": [desktop]}
        for _ in range(2):
            self.assertEqual(self.client.post(ROUTE, headers=headers(BOX_TOKEN), json=body).status_code, 200)
        document = self.collection.find_one({"event_id": desktop["eventId"]})
        self.assertEqual(document["source"], "desktop")
        self.assertEqual(document["authenticated_box_serial"], BOX_ID)
        self.assertEqual(document["reported_serial_number"], "BOX-REPORTED-002")
        self.assertEqual(document["desktop_installation_id"], DESKTOP_ID)
        self.assertEqual(self.collection.count_documents({}), 1)
        response = self.client.post(ROUTE, headers=headers(BOX_TOKEN), json={
            **body, "desktopInstallationId": str(uuid4()),
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.collection.count_documents({}), 2)

    def test_indexes_and_identity_scope(self):
        indexes = self.collection.index_information()
        self.assertTrue(indexes["source_event_unique"]["unique"])
        self.assertEqual(indexes["source_event_unique"]["key"], [
            ("source", 1), ("source_id", 1), ("event_id", 1),
        ])
        self.assertEqual(indexes["received_at_ttl"]["key"], [("received_at", 1)])
        self.assertEqual(indexes["received_at_ttl"]["expireAfterSeconds"], RETENTION_SECONDS)

        desktop = event()
        self.assertEqual(self.post_desktop(desktop).status_code, 200)
        response = self.client.post(ROUTE, headers=headers(BOX_TOKEN), json={
            "serialNumber": "BOX-REPORTED-002",
            "events": [{**desktop, "component": "box.diagnostics"}],
        })
        self.assertEqual(response.status_code, 200)
        documents = {item["source"]: item for item in self.collection.find({"event_id": desktop["eventId"]})}
        self.assertEqual(documents["desktop"]["source_id"], DESKTOP_ID)
        self.assertIsNone(documents["desktop"]["reported_serial_number"])
        self.assertEqual(documents["box"]["source_id"], BOX_ID)
        self.assertEqual(documents["box"]["reported_serial_number"], "BOX-REPORTED-002")

    def test_partial_write_retry_keeps_first_copy(self):
        first, second = event(), event()
        bulk_write = self.store.collection.bulk_write

        async def write_only_first(operations, **options):
            await bulk_write(operations[:1], **options)
            raise AutoReconnect("Connection lost after one write")

        with patch.object(self.store.collection, "bulk_write", write_only_first):
            with self.assertLogs("diagnostic_log_service.app", level="WARNING"):
                self.assertEqual(self.post_desktop(first, second).status_code, 503)
        self.assertEqual(self.collection.count_documents({}), 1)
        existing = self.collection.find_one({"event_id": first["eventId"]})
        self.assertEqual(self.post_desktop({**first, "version": "2.0.0"}, second, second).status_code, 200)
        self.assertEqual(self.collection.find_one({"event_id": first["eventId"]}), existing)
        self.assertEqual(self.collection.count_documents({}), 2)

    def test_concurrent_retries_deduplicate(self):
        batch = [event(), event()]
        with ThreadPoolExecutor(max_workers=8) as workers:
            replies = list(workers.map(lambda _: self.post_desktop(*batch), range(8)))
        self.assertEqual([reply.status_code for reply in replies], [200] * 8)
        self.assertEqual(self.collection.count_documents({}), 2)

    def test_lost_database_connection_returns_retryable_response(self):
        # Close the real driver on its owning event loop while leaving the HTTP app up.
        self.client.portal.call(self.store.close)
        with self.assertLogs("diagnostic_log_service.app", level="WARNING"):
            response = self.post_desktop(event())
        self.assertEqual(response.status_code, 503)

    def test_unconfirmed_batch_returns_retryable_response(self):
        cursor = self.store.collection.find({"event_id": "absent"})
        # Store a first copy so the next request takes the majority verification path.
        existing = event()
        self.assertEqual(self.post_desktop(existing).status_code, 200)
        with patch.object(self.store.collection, "find", return_value=cursor):
            with self.assertLogs("diagnostic_log_service.app", level="WARNING"):
                response = self.post_desktop(existing)
        self.assertEqual(response.status_code, 503)
