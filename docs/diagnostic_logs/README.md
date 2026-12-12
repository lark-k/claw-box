# Log uploads

[简体中文](README.zh-CN.md)

Quantum Harness and ClawBox send structured logs for box connections, model requests, and updates. The Windows desktop app collects events from its box companion. The box collects events from its network and model gateway services. Both clients send logs to a separately deployed HTTP or HTTPS receiver. The standalone `diagnostic-log-service` project defines the public upload API in `docs/AI盒子日志服务API文档_v1.md`. The box credential exchange is covered in the [box credential API](../api/box-log-credentials-v1.md).

## How it works

1. The client captures allowlisted events at or above the current severity threshold and writes them to a bounded local disk queue.
2. A background worker uploads batches of up to 100 events and 256 KiB to `POST /api/v1/diagnostics/logs`. A successful acknowledgement advances the local queue. Retries keep the original event IDs so the receiver can deduplicate them.
3. The receiver can return a capture policy with `minimumSeverity`, `validForSeconds`, and `pollAfterSeconds`. The client uses `warning` on startup and after the policy expires. The `off` policy pauses capture and event delivery while allowing empty requests for policy.

Each box has its own log upload token. The box and its paired desktops include `serialNumber` once per request, including empty policy requests. Each desktop also sends its installation UUID. The receiver derives the authenticated box serial from the token and keeps the reported serial separately for audit. Use `pairingId` and `operationId` to correlate events across the devices.

## Windows desktop setup

Pair Quantum Harness with a provisioned box. The desktop fetches the token, receiver URL, and serial through the authenticated connection, caches the credentials with Windows secure storage, and uploads directly. A valid cache works while the box is offline. If credentials are missing or rejected, the desktop queues logs locally and retries fetching credentials when that box is reachable.

The first paired box receives the initial queue. Later events stay with the box selected when they were captured. The desktop rotates 5 MiB files, dropping the oldest queued records after 7 days or when the aggregate queue exceeds 20 MiB. Preserve the Windows application data directory across upgrades to keep its installation UUID, cached credentials, and queues.

Deploy the compatible receiver first, then update the box and Windows. If migrating from a receiver with legacy desktop token bindings, drain those queues against the previous receiver before retiring it.

## Box setup

Register the factory serial number as a `box` source at the receiver and assign a fixed token to that box. Follow [Stage 2A for a new box](../ota/operation-guidence.md#phase-2a-install-on-a-fresh-pc-and-box) or [Stage 2B for an installed box](../ota/operation-guidence.md#phase-2b-redeploy-on-existing-devices).

| Guide variable | Bootstrap argument | Example |
| --- | --- | --- |
| `box_serial` | `--box-serial <factory-box-serial>` | `BOX-EXAMPLE-001` |
| `diagnostics_endpoint` | `--diagnostics-endpoint <log-upload-endpoint>` | `https://logs.example.com/api/v1/diagnostics/logs` |
| `diagnostics_token` | `--diagnostics-token-stdin` reads the raw token from standard input | `example-box-token-7Jk3mR9q` |

Replace the samples with your deployment values. The OTA guide shows the full command, including `--channel`, `--feed`, `--manifest`, `--bundle`, `--key`, and `--gateway-config`. Stage 2B uses `--check-diagnostics` to validate inputs or saved settings before stopping services. It reuses complete existing provisioning.

On first setup, bootstrap saves the serial number in `/etc/clawbox/serial-number`, saves the token in `/etc/quantum-diagnostics/token`, and writes `enabled: true` and the supplied `endpoint` to `/etc/quantum-diagnostics/config.json`. These files are root-owned and created with mode `0600`. Bootstrap starts `quantum-diagnostics.service`.

Routine OTA updates restart the uploader from the active release. The device identity, credentials, and queue persist across updates and rollbacks. Gateway and network events keep the version that generated them. Use Stage 2B to replace an older OTA controller before installing releases that include the uploader. Desktops pair again after that redeployment.

## Verify and troubleshoot

- Confirm the receiver accepted events for the box serial and each desktop UUID. Each client writes uploader health and queue counts to `status.json`. In the Windows profile, look in the queue directories under `diagnostics/spool/`. On the box, look in `/var/lib/quantum-diagnostics/spool/`.
- On the box, check `sudo systemctl status quantum-diagnostics.service` and `sudo journalctl -u quantum-diagnostics.service -b`. A running service can still have queued events while the receiver is unreachable.
- To stop uploads and clear queued events, set `enabled` to `false` in the desktop profile's `diagnostics/admin.json` or the box's `/etc/quantum-diagnostics/config.json` while the client is running.

## Diagnose a model failure

For a model failure, compare events with the same `operationId`. Desktop companion events
identify catalog reads (`models`), setup inference (`verify-model`), and observed SSH
connection loss. SSH state changes are correlated by pairing and time. Look for
`desktop.tunnel.connected`, `desktop.tunnel.dropped`, `desktop.tunnel.closed`, and
`desktop.shutdown`. A drop can include the SSH or socket reason if the library
reported one. `SSH_STATE_LOST` means the desktop observed the state change without
receiving a specific cause. Desktop model events include the request phase and error category.
`desktop.model.registration_failed` is a `warning` from Step 3 when the desktop settings write fails. Its attributes include `operation: register-provider`, `outcome: failed`, the allowlisted settings `code` (or `UNKNOWN`), and a fixed `reason`. `PROVIDER_NOT_CONFIGURABLE` means the settings service could not edit `llm-pi-ai`. `SETTINGS_REJECTED` means the settings call returned another failure. `SETTINGS_CALL_FAILED` means the call threw. Use `pairingId` for the connection and `operationId` for the registration attempt. The event contains no settings payload, raw exception, or credential.

Look for `desktop.model.unavailable` and `box.gateway.model_unavailable` for catalog
and routing failures.
On the box, `box.gateway.stream_failed` distinguishes `upstream_read` from
`downstream_write` and includes an error category such as `TIMEOUT` or
`CONNECTION_DROPPED`. HTTP errors include the status. Gateway warnings and errors
also reach the `quantum-model-gateway.service` journal. Gateway start and stop events
include the Linux boot ID and gateway process ID. A `box.gateway.stopping` record
marks receipt of the service stop signal before outstanding requests drain. A changed boot ID identifies a box
reboot. A gateway start with the same boot ID and a different process ID identifies
a service restart. An abrupt power loss can leave no stop event. If the upstream server sends
a clean EOF without a completion marker and no length was declared, the desktop
may be the only side that reports `STREAM_CLOSED`.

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
