# Log Upload API v1

`POST /api/v1/diagnostics/logs` accepts UTF-8 JSON over HTTPS with `Authorization: Bearer <diagnostics-token>` and `Content-Type: application/json`. Managed provisioning associates each credential with a `source` and `sourceId`. For `desktop`, the ID is the installation UUID. For `box`, it is the unique factory serial number. Rotation preserves the binding.

The body has one required `events` array with 0–100 entries and a maximum encoded body size of 256 KiB. An empty array requests policy. The receiver derives source identity from the credential.

Every box request includes a top-level `serialNumber` read from the box's factory identity file. Use a nonempty printable string without leading or trailing whitespace and at most 128 UTF-8 bytes. The encoded serial and JSON envelope count toward the body size limit. Authenticate the credential and validate the field's format. Accept a reported serial that differs from the authenticated `sourceId` and store both values for audit. Empty box requests still carry the serial and only request policy. Desktop requests retain the `events`-only body.

A box policy request has this shape.

For example, a client assigned the fictitious token `example-box-token-7Jk3mR9q` sends `Authorization: Bearer example-box-token-7Jk3mR9q`.

```json
{"serialNumber":"BOX-EXAMPLE-001","events":[]}
```

```json
{
  "events": [
    {
      "eventId": "dd17ab5e-ab64-4582-849e-89b8affcba94",
      "occurredAt": "2026-12-07T08:14:32.481Z",
      "version": "1.4.0",
      "severity": "warning",
      "component": "desktop.diagnostics",
      "eventName": "diagnostics.upload_recovered",
      "attributes": {"outageDurationMs": 36000, "droppedEventCount": 0}
    }
  ]
}
```

All example fields are required. `eventId` is an immutable UUID generated at capture, and `occurredAt` is an RFC 3339 UTC timestamp. The component and event names are stable identifiers. `attributes` is a flat object with schema-approved scalar values and may be empty. Optional `pairingId` and `operationId` are UUIDs. Severity in ascending order is `trace`, `debug`, `info`, `warning`, `error`, `critical`.

| Component | Event names | Attributes |
| --- | --- | --- |
| `desktop.diagnostics` | `desktop.started`, `desktop.update.failed`, `desktop.model.selected`, `desktop.model.fallback`, `desktop.model.stream_failed` | Empty object |
| `desktop.diagnostics` | `desktop.companion.operation` | `operation` is one of `discover`, `pair-wired`, `pair-wireless`, `reconnect`, `disconnect`, `ota-start`, `ota-status`. `outcome` is `ok`, `failed`, or `timeout`. |
| `box.gateway` | `box.gateway.started`, `box.gateway.upstream_selected`, `box.gateway.upstream_failed`, `box.gateway.stream_failed` | Empty object |
| `box.network` | `box.network.started`, `box.network.paired`, `box.network.wifi_changed`, `box.network.wifi_failed` | Empty object |
| `desktop.diagnostics`, `box.diagnostics` | `diagnostics.upload_recovered` | Nonnegative integers `outageDurationMs` and `droppedEventCount` |

## Responses

`200 OK` acknowledges every event after durable insertion or deduplication. The JSON response is the same for an empty batch.

```json
{
  "policy": {
    "minimumSeverity": "warning",
    "validForSeconds": 900,
    "pollAfterSeconds": 300
  }
}
```

The policy uses an inclusive capture threshold. `off` pauses capture and delivery while permitting empty polls. Previously captured events stay queued subject to retention. Durations are positive integers, the lifetime has a maximum of 86,400 seconds, and the poll interval must not exceed the lifetime. Clients apply valid policy on receipt, use `warning` on startup and expiry, and acknowledge a successful batch even if its response has an invalid policy.

| Status | Contract |
| --- | --- |
| 400 | Reject the entire batch. Include zero-based `eventIndex` if one event failed validation. The client discards the indexed event and retries the rest. Without a usable index, it discards the batch. |
| 401, 403 | Pause until provisioning changes. |
| 413 | Split and retry. Drop an oversized singleton. |
| 408, 429, 5xx | Retry with backoff and jitter. Honor `Retry-After` when present. |

Validate before inserting. Service errors use `application/problem+json` with a stable `code` and optional `eventIndex`. Clients use HTTP status when intermediaries omit the body.

## Storage

Use one `diagnostic_events` table. Store event fields, authenticated `source` and `source_id`, and server UTC `received_at`. For box events, store the request's `serialNumber` in `reported_serial_number`. This field is null for desktop events. The primary key is `(source, source_id, event_id)`. Store attributes in one JSON column. Index `received_at` and retain events for 30 days. Keep credential bindings and capture policy in service configuration.
