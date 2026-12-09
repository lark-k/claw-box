from datetime import datetime, timezone

from pymongo import ASCENDING, AsyncMongoClient, ReadPreference, UpdateOne, timeout
from pymongo.errors import BulkWriteError, ConfigurationError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern


RETENTION_SECONDS = 30 * 24 * 60 * 60
DATABASE_TIMEOUT_SECONDS = 5


class UnconfirmedWrite(Exception):
    """The receiver cannot safely acknowledge the whole batch."""


class MongoLogStore:
    def __init__(self, uri):
        self.client = AsyncMongoClient(
            uri, timeoutMS=DATABASE_TIMEOUT_SECONDS * 1000,
            serverSelectionTimeoutMS=DATABASE_TIMEOUT_SECONDS * 1000, connect=False,
        )
        try:
            database = self.client.get_default_database(
                write_concern=WriteConcern(w="majority", j=True),
                read_concern=ReadConcern("majority"),
                read_preference=ReadPreference.PRIMARY,
            )
        except ConfigurationError:
            raise RuntimeError("DIAGNOSTICS_MONGODB_URI must include a database name in its path") from None
        self.collection = database["diagnostic_events"]
        self.boxes = database["diagnostic_boxes"]

    async def initialize(self):
        await self.client.admin.command("ping")
        await self.collection.create_index(
            [("source", ASCENDING), ("source_id", ASCENDING), ("event_id", ASCENDING)],
            unique=True, name="source_event_unique",
        )
        await self.collection.create_index(
            "received_at", expireAfterSeconds=RETENTION_SECONDS, name="received_at_ttl",
        )
        await self.boxes.create_index("token_sha256", unique=True, name="box_token_unique")
        await self.boxes.create_index([("created_at", -1), ("_id", -1)], name="box_created_recent")

    async def close(self):
        await self.client.close()

    async def box_serial_for_token(self, digest):
        box = await self.boxes.find_one({"token_sha256": digest}, {"_id": 1})
        return box["_id"] if box else None

    async def register_box(self, serial, digest, metadata):
        await self.boxes.insert_one({
            "_id": serial,
            "token_sha256": digest,
            "created_at": datetime.now(timezone.utc),
            "metadata": metadata,
        })

    async def list_boxes(self, offset, limit):
        async with self.boxes.find({}, {"created_at": 1, "metadata": 1}).sort(
            [("created_at", -1), ("_id", -1)],
        ).skip(offset).limit(limit) as cursor:
            return await cursor.to_list(length=limit)

    async def store(self, identity, reported_serial, events):
        received_at = datetime.now(timezone.utc)
        source = {"source": identity.source, "source_id": identity.source_id}
        attribution = {
            "authenticated_box_serial": identity.source_id if identity.source == "box" else identity.authenticated_box_serial,
            "desktop_installation_id": identity.desktop_installation_id,
        }
        unique_events = {}
        for event in events:
            unique_events.setdefault(event["event_id"], event)
        operations = [
            UpdateOne(
                {**source, "event_id": event_id},
                {"$setOnInsert": {
                    **event, **attribution, "received_at": received_at, "reported_serial_number": reported_serial,
                }},
                upsert=True,
            )
            for event_id, event in unique_events.items()
        ]
        with timeout(DATABASE_TIMEOUT_SECONDS):
            try:
                result = await self.collection.bulk_write(operations, ordered=False)
                if result.upserted_count == len(operations):
                    return
            except BulkWriteError as error:
                details = error.details
                write_errors = details.get("writeErrors", [])
                if (details.get("writeConcernErrors") or not write_errors
                        or any(item.get("code") != 11000 for item in write_errors)):
                    raise
            # A matched upsert or concurrent duplicate may be visible before it is durable.
            query = {**source, "event_id": {"$in": list(unique_events)}}
            async with self.collection.find(query, {"event_id": 1, "_id": 0}) as cursor:
                confirmed = {item["event_id"] async for item in cursor}
            if confirmed != unique_events.keys():
                raise UnconfirmedWrite
