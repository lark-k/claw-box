# ADR 0001 · MongoDB for log storage

The standalone receiver implements [Log Upload API v1](../../../docs/api/diagnostics-v1.md) using an external MongoDB deployment. Its `diagnostic_events` collection holds one document per event from either source. Each document contains the event fields, typed attributes, authenticated source and source ID, the reported box serial or null, and the server UTC receipt time. Credential bindings and capture policy are deployment configuration.

The path in `DIAGNOSTICS_MONGODB_URI` selects the database for both events and box credentials. Startup requires a database name in that path.

A unique compound index on `(source, source_id, event_id)` enforces retry identity. Upserts insert the first copy and preserve its fields and receipt time on replay. The receiver requests journaled majority acknowledgement for new writes and uses a majority read to confirm entries matched by retries or concurrent requests. If MongoDB cannot confirm the entire batch, the client gets a retryable response. This also covers a failed request that committed part of a batch.

A single-field TTL index on the BSON date `received_at` expires events after 30 days. MongoDB deletes expired documents asynchronously. Index creation and connectivity checks run before the HTTP listener starts accepting uploads. Policy-only requests make no database writes.
