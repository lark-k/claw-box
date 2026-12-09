# Log uploads

[简体中文](README.zh-CN.md)

Quantum Harness and ClawBox send structured logs for box connections, model requests, and updates. The Windows desktop app collects events from its box companion. The box collects events from its network and model gateway services. Both clients send logs to a separately deployed HTTPS receiver. The [Log Upload API v1 contract](../api/diagnostics-v1.md) defines the request, response, and storage formats.

## How it works

1. The client captures allowlisted events at or above the current severity threshold and writes them to a bounded local disk queue.
2. A background worker uploads batches of up to 100 events and 256 KiB to `POST /api/v1/diagnostics/logs`. A successful acknowledgement advances the local queue. Retries keep the original event IDs so the receiver can deduplicate them.
3. The receiver can return a capture policy with `minimumSeverity`, `validForSeconds`, and `pollAfterSeconds`. The client uses `warning` on startup and after the policy expires. The `off` policy pauses capture and event delivery while allowing empty requests for policy.

The receiver authenticates each request with a distinct token bound to a desktop installation UUID or a box factory serial number. Box requests also carry `serialNumber` once per batch, including empty policy requests. The receiver keeps the reported serial for audit and uses the token binding for source identity. Use `pairingId` and `operationId` to correlate events across the two devices.

## Windows desktop setup

Run the initializer from the repository root as the Windows user who runs Quantum Harness. First obtain the persistent installation UUID, then register it as a `desktop` source at the receiver and obtain its token.

```powershell
./scripts/release/Initialize-DesktopDiagnostics.ps1
```

Save the assigned token as one line of plain text in a private file and run the initializer with both arguments below. When Quantum Harness runs, it encrypts the staged credential with Windows-backed storage and removes the staging file. The provisioning system is responsible for the original token file.

```powershell
./scripts/release/Initialize-DesktopDiagnostics.ps1 -Endpoint '<https-log-upload-endpoint>' -TokenFile '<desktop-token-file-path>'
```

| Argument | Purpose | Example |
| --- | --- | --- |
| `-Endpoint` | HTTPS receiver URL ending in `/api/v1/diagnostics/logs` | `https://logs.example.com/api/v1/diagnostics/logs` |
| `-TokenFile` | Path to the file containing the installation's raw token | `C:/secure/desktop-log-token.txt` |
| `-UserDataDirectory` | Optional override for the app's profile directory. Use the same value on both runs and preserve the profile across upgrades. | Defaults to `%APPDATA%/Quantum Harness` |

## Box setup

Register the factory serial number as a `box` source at the receiver and assign a fixed token to that box. Follow [Stage 2A for a new box](../ota/operation-guidence.md#phase-2a-install-on-a-fresh-pc-and-box) or [Stage 2B for an installed box](../ota/operation-guidence.md#phase-2b-redeploy-on-existing-devices).

| Guide variable | Bootstrap argument | Example |
| --- | --- | --- |
| `box_serial` | `--box-serial <factory-box-serial>` | `BOX-EXAMPLE-001` |
| `diagnostics_endpoint` | `--diagnostics-endpoint <https-log-upload-endpoint>` | `https://logs.example.com/api/v1/diagnostics/logs` |
| `diagnostics_token` | `--diagnostics-token-stdin` reads the raw token from standard input | `example-box-token-7Jk3mR9q` |

Replace the samples with your deployment values. The OTA guide shows the full command, including `--channel`, `--feed`, `--manifest`, `--bundle`, `--key`, and `--gateway-config`. Stage 2B uses `--check-diagnostics` to validate inputs or saved settings before stopping services. It reuses complete existing provisioning.

On first setup, bootstrap saves the serial number in `/etc/clawbox/serial-number`, saves the token in `/etc/quantum-diagnostics/token`, and writes `enabled: true` and the supplied `endpoint` to `/etc/quantum-diagnostics/config.json`. These files are root-owned and created with mode `0600`. Bootstrap starts `quantum-diagnostics.service`.

Routine OTA updates restart the uploader from the active release. The device identity, credentials, and queue persist across updates and rollbacks. Gateway and network events keep the version that generated them. Use Stage 2B to replace an older OTA controller before installing releases that include the uploader. Desktops pair again after that redeployment.

## Verify and troubleshoot

- Confirm the receiver accepted a request for the desktop UUID or box serial. Each client writes uploader health and queue counts to `status.json`, under `diagnostics/spool/` in the desktop profile or `/var/lib/quantum-diagnostics/spool/` on the box.
- On the box, check `sudo systemctl status quantum-diagnostics.service` and `sudo journalctl -u quantum-diagnostics.service -b`. A running service can still have queued events while the receiver is unreachable.
- To stop uploads and clear queued events, set `enabled` to `false` in the desktop profile's `diagnostics/admin.json` or the box's `/etc/quantum-diagnostics/config.json` while the client is running.

## Add a log event

Use an event name and attributes from the API contract. When introducing an event, update the client allowlist and the contract together. Keep credentials, Wi-Fi passwords, prompts, and raw exception text out of the event.

```ts
// Desktop OTA integration
diagnostics.updateFailed()
```

```python
# Box gateway
emit("box.gateway.stream_failed", pairing_id, operation_id)
```
