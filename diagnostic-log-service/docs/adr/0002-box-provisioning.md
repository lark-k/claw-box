# ADR 0002 · Box credential registry

Authorized operators generate a box serial and upload token at `/admin/boxes`. The server creates an opaque `BOX-` serial and a cryptographically random bearer token. It writes the serial, token SHA-256 digest, and UTC issuance time to `diagnostic_boxes` in the same MongoDB database as the log events. The serial is the document ID and the digest has a unique index. The registry has no event retention policy. The response displays the raw token after a journaled majority write succeeds, and registry listings show issuance metadata only.

The existing log upload route accepts a registry token for its assigned box serial using a majority read. File-based bindings continue to work for desktop installations and previously provisioned boxes. Both box credential sources use the same envelope validation and store logs in `diagnostic_events`. A reported serial remains an audit field. A generated serial belongs to the physical box once the operator configures that box with the issued pair.

The same registry document stores optional provisioning details under `metadata`. The supported fields are customer or organization, brand, model, asset tag, and a multiline memo. The registry displays these fields alongside the serial. Documents without these fields remain readable.

The management page is disabled until an administrator password is configured. It uses separate HTTP Basic authentication, a CSRF token for issuance requests, and no-store responses. Serve remote management only over HTTPS on a restricted management network. Disabling the page leaves already-issued box tokens usable. The page supports issuing and listing credentials. Rotation and revocation are separate operations.
