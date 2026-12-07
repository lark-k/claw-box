# Managed diagnostics deployment

The [v1 receiver contract](../api/diagnostics-v1.md) defines ingestion, retention, and capture policy. Start with the warning threshold and provision a distinct diagnostics token for each source on the receiver.

## Windows desktop

Run `scripts/release/Initialize-DesktopDiagnostics.ps1` as the app's Windows user during managed installation. Its output is the persistent source UUID. Register it as `desktop` at the receiver. Run the script again with `-Endpoint` and `-TokenFile` to stage the per-installation credential in the app's private profile. The Electron process encrypts the credential with Windows-backed storage and consumes the staging file. The provisioning system must protect and dispose of its input token file.

Use `-UserDataDirectory` for a nonstandard Electron profile. Keep this directory across upgrades and repairs. To disable diagnostics, set `{"enabled":false}` in `diagnostics/admin.json` in the profile. The app checks management configuration every five seconds. To rotate credentials, stage a replacement using the same UUID.

## Box

Register the factory serial number as a `box` source at the receiver. Install the updated gateway and network service code through the normal release process. Run `scripts/board/install-diagnostics.py` on the box as root from the managed release checkout to install the uploader and service overrides. Provision these root-only files with mode 0600:

- `/etc/quantum-diagnostics/config.json` with `enabled` set to true, the factory `serialNumber`, the deployed software `version`, and the HTTPS `endpoint`.
- `/etc/quantum-diagnostics/token` containing the raw diagnostics token.

Enable and start `quantum-diagnostics.service` and restart the gateway and network services in the deployment window. To rotate the token, replace the token file and restart the uploader so systemd refreshes its credential. To disable uploads and purge the spool, set `enabled` to false in the config while the uploader is running. The collector applies the setting independently of any pending HTTPS response.

## Support

The desktop's `diagnostics/spool/status.json` and the box's `/var/lib/quantum-diagnostics/spool/status.json` hold recent local uploader health. Search server events by desktop UUID or box serial number, then use `pairingId` and `operationId` to correlate reports from both sides. `diagnostics.upload_recovered` carries the outage duration and the number of events dropped during the outage.

The dropped-event total includes oversized records and box socket overflows reported by producers. A producer reports its pending overflow count on its next successful handoff. Rate-limited overflow messages are also available in the producing service's systemd journal.
