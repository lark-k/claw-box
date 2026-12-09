# ADR 0034 · Managed diagnostics upload

Quantum Harness and Quantum Box send allowlisted operational events to a deployment-provided HTTPS receiver. Each desktop keeps a UUID in its persistent installation configuration. Each box uses its factory serial number. Managed deployment binds those identities to diagnostics-only credentials. Existing pairing, model, and approval credentials have separate purposes.

Each installation owns a private, bounded spool and a single uploader. A server acknowledgement advances the local checkpoint. Stable event IDs allow retries after network interruptions or restarts. The receiver stores both sources in one table and supplies short-lived capture policy through the same route.

The desktop uses Electron's Windows-backed secret storage. The box reads its token via systemd credentials. Box producers send structured events over a private local socket. The desktop companion's existing stdout protocol carries application responses and its stderr carries typed diagnostics.

The box collector owns the spool and checkpoint independently of the HTTPS worker. A slow receiver can hold one upload in flight while the collector continues draining the socket. Producers report socket overflow counts on their next successful handoff.

Pairing and operation UUIDs correlate events across installations. The gateway strips the operation header at the box boundary. Diagnostics producers emit fixed event names and typed metadata without request contents.

See [log upload guide](../../diagnostic_logs/README.md).
