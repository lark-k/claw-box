# ADR 0038 · Desktop log uploads with box credentials

Each box retains one receiver token. A paired Windows desktop obtains that token, the receiver URL, and the factory serial from the loopback model gateway over the existing host-verified SSH tunnel. The credential endpoint requires the pairing's individual gateway token. It reads the root-owned provisioning files from the active box, never contacts the upstream model service, and disables response caching. The Electron main process keeps the token in Windows secure storage and sends logs directly to the configured receiver.

Desktop queues are bound to the verified SSH host identity. The first paired box adopts the initial queue. Events recorded after a box has been selected stay with that box, including during disconnections and box switches. The queue retains the desktop's aggregate disk and age limits. Cached credentials work offline. Missing or rejected credentials are refreshed when the matching box is reachable. Old desktop credentials can drain their existing queues against the previous receiver during rollout.

The receiver authenticates the box using its token. The desktop reports its installation UUID and the serial it received from the box. Both are client-reported metadata. The receiver records the authenticated box serial separately and accepts a well-formed serial mismatch for audit. A desktop holding this bearer token can submit records as the box. The receiver scopes desktop deduplication to the authenticated box and reported desktop UUID while retaining one events collection. Rotation remains an operational change to the box credential.

Deploy the compatible receiver before updating the box and Windows. See the [box credential API](../../api/box-log-credentials-v1.md).
