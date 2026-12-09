# ADR 0037 · Factory serial and diagnostics audit

Board provisioning accepts the factory serial, receiver endpoint, and a per-box token. The serial belongs to the device identity file. Systemd loads the token from a root-only diagnostics credential file. The serial, credentials, and queued logs persist across application deployment and rollback.

Each box request carries the reported serial once. The diagnostics receiver derives the authenticated source identity from the credential and stores the reported serial with each accepted event for audit. A difference between the two serial values does not block ingestion. The authenticated identity determines deduplication. Desktop requests retain their existing schema and use no reported serial.

See [log upload guide](../../diagnostic_logs/README.md).
