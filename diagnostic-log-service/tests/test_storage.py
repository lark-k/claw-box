from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock

from pymongo.errors import BulkWriteError

from diagnostic_log_service.config import Identity
from diagnostic_log_service.storage import MongoLogStore, UnconfirmedWrite


async def documents(rows):
    for row in rows:
        yield {"event_id": row}


class StorageAcknowledgementTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = MongoLogStore("mongodb://127.0.0.1:27017/diagnostics_from_uri?authSource=admin")
        self.addAsyncCleanup(self.store.close)
        self.assertEqual(self.store.collection.database.name, "diagnostics_from_uri")
        self.assertEqual(self.store.boxes.database.name, "diagnostics_from_uri")
        self.assertEqual(self.store.collection.write_concern.document, {"j": True, "w": "majority"})
        self.assertEqual(self.store.collection.read_concern.level, "majority")
        self.cursor = AsyncMock()
        self.find = Mock(return_value=self.cursor)
        self.bulk = AsyncMock(return_value=SimpleNamespace(upserted_count=0))
        self.store.collection = SimpleNamespace(find=self.find, bulk_write=self.bulk)
        self.identity = Identity("box", "BOX-001")
        self.events = [{"event_id": "event-1"}, {"event_id": "event-2"}]

    async def test_fully_acknowledged_bulk_insert_skips_read(self):
        self.bulk.return_value.upserted_count = 2
        await self.store.store(self.identity, "BOX-002", self.events)
        self.bulk.assert_awaited_once()
        self.find.assert_not_called()

    async def test_only_confirms_retry_if_every_event_is_majority_visible(self):
        self.cursor.__aenter__.return_value = documents(["event-1"])
        with self.assertRaises(UnconfirmedWrite):
            await self.store.store(self.identity, "BOX-002", self.events)
        self.find.assert_called_once_with(
            {"source": "box", "source_id": "BOX-001", "event_id": {"$in": ["event-1", "event-2"]}},
            {"event_id": 1, "_id": 0},
        )

    async def test_concurrent_duplicate_can_be_confirmed(self):
        self.bulk.side_effect = BulkWriteError({"writeErrors": [{"code": 11000}]})
        self.cursor.__aenter__.return_value = documents(["event-2", "event-1"])
        await self.store.store(self.identity, "BOX-002", self.events)

    async def test_write_concern_errors_are_retryable_even_with_duplicates(self):
        self.bulk.side_effect = BulkWriteError({
            "writeErrors": [{"code": 11000}], "writeConcernErrors": [{"code": 64}],
        })
        with self.assertRaises(BulkWriteError):
            await self.store.store(self.identity, "BOX-002", self.events)
        self.find.assert_not_called()
