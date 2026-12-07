# ADR 0033 — Coordinated application updates

Status: Accepted. Date: 2026-12-06.

## Decision

Use a single increasing three-part release ID for the Windows application and the complete RK3568 application bundle. The box and desktop each trust a provisioned Ed25519 public key. The channel feed is one HTTPS JSON envelope containing base64-encoded manifest bytes and their detached signature. Signing the exact bytes avoids a dependency on matching JSON serialization between runtimes. The signed data includes a channel, publication sequence, expiry, hardware and state requirements, and versioned HTTPS artifact locations, sizes, and SHA-256 digests. The box bundle also has a detached signature over its SHA-256 digest. Each signature has a distinct purpose prefix.

The desktop can start a coordinated update only through a live paired box connection and after user confirmation. Use a dedicated loopback port through the existing host-key-pinned SSH tunnel. The three operations are release and status reads and a start request for the selected release ID. Require proof of possession of a currently paired key for every operation, bound to a short-lived single-use challenge, the operation, and the requested release ID. Gateway tokens have no update authority. Preserve forwarding-only SSH restrictions.

A separate systemd process owns verification, staging, activation, and recovery. Switch both services with one atomic change to a current-release symlink. Keep application data, SSH and Wi-Fi configuration, and updater state outside versioned directories. Record activation intent before switching and confirm it after local checks. Restore the preceding known-good release on activation failure or recovery of an incomplete activation. The first application release format uses the provisioned state schema throughout.

Use protected CNB release automation and public immutable release attachments. Promote the same artifacts from pilot to stable after hardware qualification. Qualify both HTTPS feed endpoints before provisioning. Tencent COS HTTPS can serve the feeds if the CNB channel URLs fail qualification.
