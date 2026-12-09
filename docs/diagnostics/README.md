# Log uploads

Quantum Harness and ClawBox collect structured events for connection, model, and update troubleshooting. Each product writes accepted events to its local disk spool. A background worker sends batches over HTTPS, retries transient failures, and removes acknowledged records. The receiver can change the minimum severity through its response policy. Clients start at `warning` and return to it when their policy expires. The [Log Upload API v1 contract](../api/diagnostics-v1.md) defines the event schema, upload timing rules returned by the receiver, and response handling.

## Windows desktop

Run `scripts/release/Initialize-DesktopDiagnostics.ps1` as the app's Windows user during managed installation. Its output is the persistent source UUID. Register it as `desktop` at the receiver. Run the script again with `-Endpoint` and `-TokenFile` to stage the per-installation credential in the app's private profile. The Electron process encrypts the credential with Windows-backed storage and consumes the staging file. The provisioning system must protect and dispose of its input token file.

```powershell
./scripts/release/Initialize-DesktopDiagnostics.ps1 -Endpoint '<https-log-upload-endpoint>' -TokenFile '<desktop-token-file-path>'
```

For example, use `https://logs.example.com/api/v1/diagnostics/logs` for the endpoint and `C:/secure/desktop-log-token.txt` for the token file path. The file contains one line with the token the receiver assigned to that desktop installation.

Use `-UserDataDirectory` for a nonstandard Electron profile. Keep this directory across upgrades and repairs. To disable log uploads, set `{"enabled":false}` in `diagnostics/admin.json` in the profile. The app checks management configuration every five seconds.

## Box

Install a release with OTA-managed log uploads using [Stage 2A for a fresh box](../ota/operation-guidence.md#phase-2a-install-on-a-fresh-pc-and-box) or [Stage 2B for an installed box](../ota/operation-guidence.md#phase-2b-redeploy-on-existing-devices). Register the factory serial number as a `box` source at the receiver and bind a distinct fixed token to it. Set `box_serial`, `diagnostics_endpoint`, and `diagnostics_token` at the top of the provisioning block. Bootstrap writes these root-owned files with mode `0600`.

| Placeholder | Example value |
| --- | --- |
| `<factory-box-serial>` | `BOX-EXAMPLE-001` |
| `<https-log-upload-endpoint>` | `https://logs.example.com/api/v1/diagnostics/logs` |
| `<box-specific-diagnostics-token>` | `example-box-token-7Jk3mR9q` |

- `/etc/clawbox/serial-number` with the factory serial number.
- `/etc/quantum-diagnostics/config.json` with `enabled` and `endpoint`.
- `/etc/quantum-diagnostics/token` containing the raw log upload token.

```json
{
  "enabled": true,
  "endpoint": "https://logs.example.com/api/v1/diagnostics/logs"
}
```

Bootstrap enables and starts `quantum-diagnostics.service`. Routine updates restart the uploader from the active release. Gateway and network events carry the release that generated them, and queued events keep that value through upgrades and rollbacks. The identity file, token, config, and spool live outside the release directories. Stage 2B reuses existing provisioning, including a previously disabled upload setting.

The box sends its serial number once per batch, including requests for policy. The receiver authenticates the token and records the reported serial for audit. [Box request example](../api/diagnostics-v1.md)

For a box with an older OTA controller, complete Stage 2B before attempting a routine update to a bundle that includes the log uploader. Stage 2B replaces the controller and service files and requires the desktop to pair again.

To disable uploads and purge the spool, set `enabled` to false in the config while the uploader is running. The collector applies the setting independently of any pending HTTPS response.

## Add an event

Use the allowlisted names and attributes in the API contract. Add any new name to the relevant client allowlist and coordinate the contract change with the receiver. Keep credentials, Wi-Fi passwords, prompts, and raw exception text out of events.

```ts
// Inside the desktop log upload wiring
diagnostics.updateFailed()
```

```python
# Inside the box gateway
emit("box.gateway.stream_failed", pairing_id, operation_id)
```

## Support

The desktop's `diagnostics/spool/status.json` and the box's `/var/lib/quantum-diagnostics/spool/status.json` hold recent local uploader health. Search server events by desktop UUID or box serial number, then use `pairingId` and `operationId` to correlate reports from both sides. `diagnostics.upload_recovered` carries the outage duration and the number of events dropped during the outage.

The dropped-event total includes oversized records and box socket overflows reported by producers. A producer reports its pending overflow count on its next successful handoff. Rate-limited overflow messages are also available in the producing service's systemd journal.

On the box, use `sudo systemctl status quantum-diagnostics.service` and `sudo journalctl -u quantum-diagnostics.service -b` to inspect uploader startup. A missing token skips startup. An unavailable receiver leaves eligible events queued for retry.
