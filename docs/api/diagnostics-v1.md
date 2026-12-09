# Log Upload API v1

`POST /api/v1/diagnostics/logs` accepts UTF-8 JSON over HTTP or HTTPS with `Authorization: Bearer <diagnostics-token>` and `Content-Type: application/json`. Box credentials are bound to the factory serial at provisioning and can authenticate uploads from the box or its paired desktops. During rollout, legacy desktop tokens remain bound to their installation UUID. Rotation preserves the credential binding.

The body has one required `events` array with 0–100 entries and a maximum encoded body size of 256 KiB. An empty array requests policy. The receiver derives the authenticated identity from the credential.

Every request that uses a box token includes a top-level `serialNumber` read from the box's factory identity file. Use a nonempty printable string without leading or trailing whitespace and at most 128 UTF-8 bytes. A desktop using a box token also includes `desktopInstallationId` as its persistent installation UUID. That field selects the desktop event allowlist and is client-reported. The receiver accepts a well-formed serial that differs from the authenticated box serial and stores both values for audit. The envelope counts toward the size limit. Empty policy requests carry the same source fields. Legacy desktop credentials continue to use the `events`-only body.

A box policy request has this shape.

For example, a client assigned the fictitious token `example-box-token-7Jk3mR9q` sends `Authorization: Bearer example-box-token-7Jk3mR9q`.

```json
{"serialNumber":"BOX-EXAMPLE-001","events":[]}
```

A paired desktop uses the same box token with its installation UUID.

```json
{"serialNumber":"BOX-EXAMPLE-001","desktopInstallationId":"841a538a-5ef7-4d7a-8000-01363626fd1d","events":[]}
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
| 401, 403 | Pause delivery. A paired desktop requests fresh credentials from that box on the authenticated connection and retries with backoff. |
| 413 | Split and retry. Drop an oversized singleton. |
| 408, 429, 5xx | Retry with backoff and jitter. Honor `Retry-After` when present. |

Validate before inserting. Service errors use `application/problem+json` with a stable `code` and optional `eventIndex`. Clients use HTTP status when intermediaries omit the body.

## Storage

Use one `diagnostic_events` collection. Store the event origin in `source`. For requests using a box token, store the credential's serial in `authenticated_box_serial` and the supplied serial in `reported_serial_number`. For a paired desktop, also store `desktop_installation_id`. The receiver uses the authenticated box serial as `source_id` for box-origin events and a composite key of the authenticated box serial and desktop UUID for paired desktop events. Legacy desktop events retain their installation UUID as `source_id`. The deduplication key is `(source, source_id, event_id)`. Store attributes in one object and retain events for 30 days from server UTC `received_at`. Credential registries and capture policy remain separate from event storage.

## Paired box credential endpoint

The desktop main process uses `GET /v1/diagnostics/credentials` on the loopback model gateway through the authenticated SSH tunnel. Release-aware connections add the existing `/app/<release>` prefix. The request uses the pairing's own gateway bearer credential. The gateway returns `200` with `serialNumber`, `endpoint`, and `token` in JSON and `Cache-Control: no-store`. Unavailable provisioning returns `503`; missing or invalid pairing authorization returns `401`.
