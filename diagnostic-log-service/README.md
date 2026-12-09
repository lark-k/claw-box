# ClawBox Log Upload Service

[简体中文](README.zh-CN.md)

This standalone FastAPI service receives Windows and box logs at `POST /api/v1/diagnostics/logs`, stores events in an external MongoDB database, and returns the capture policy. It implements [Log Upload API v1](../docs/api/diagnostics-v1.md). See the [storage decision](docs/adr/0001-mongodb-log-storage.md) for retry and retention behavior.

## Requirements

- Python 3.11 or newer and [uv](https://docs.astral.sh/uv/).
- A reachable MongoDB deployment with journaling and a dedicated database user that can read and write events and create indexes in the configured database.

## Configure

| Environment variable | Value |
| --- | --- |
| `DIAGNOSTICS_MONGODB_URI` | Required MongoDB connection URI with the database name in its path, such as `mongodb+srv://<host>/clawbox_logs`. Use the provider's TLS URI for hosted deployments. |
| `DIAGNOSTICS_CREDENTIALS_FILE` | Optional private JSON file for manually provisioned box credentials and legacy desktop tokens. |
| `DIAGNOSTICS_ADMIN_PASSWORD` | Enables the box provisioning page. Use a unique, randomly generated password of at least 24 printable ASCII characters. The username is `admin`. |
| `DIAGNOSTICS_MINIMUM_SEVERITY` | `trace`, `debug`, `info`, `warning`, `error`, `critical`, or `off`. Default `warning`. |
| `DIAGNOSTICS_POLICY_VALID_FOR_SECONDS` | Policy lifetime, default `900`, maximum `86400`. |
| `DIAGNOSTICS_POLICY_POLL_AFTER_SECONDS` | Poll interval, default `300`. Use a positive integer no greater than the lifetime. |

### Provision a new box in the browser

1. Set `DIAGNOSTICS_ADMIN_PASSWORD` in the service's secret configuration and restart the service. From a browser on the service host, open `http://127.0.0.1:8080/admin/boxes` and sign in as `admin`. For remote access, use an HTTPS reverse proxy that limits this path to your management network.
2. Enter the optional customer or organization, box brand, model, asset tag, and memo. The memo supports multiple lines and up to 4,000 characters. Other fields accept up to 100 printable characters each. Select **Generate box credentials** and copy the displayed serial and token into `box_serial` and `diagnostics_token` in the [box setup command](../docs/diagnostic_logs/README.md). Use the HTTPS upload URL for `diagnostics_endpoint`.
3. Return to the registry to see issued serials, box details, memos, and UTC issuance times. Query events from the box and paired desktops by `authenticated_box_serial`. Use `desktop_installation_id` to identify a desktop. Save the token at issuance if you need a copy. MongoDB stores its digest, so the registry cannot recover the original token later.

### File-based credentials and rollout

File-based bindings remain available for manually provisioned boxes. See [credentials.example.json](credentials.example.json) for the format. Deploy this receiver before updating boxes and Windows. Retain existing desktop bindings until their legacy queues have drained. Windows obtains its upload credentials automatically from its paired box. [Device setup guide](../docs/diagnostic_logs/README.md)

## Run

From this directory in PowerShell, copy [.env.example](.env.example).

```powershell
Copy-Item .env.example .env
```

In `.env`, set the MongoDB URI with your database name in its path and uncomment any optional settings you need. The service stops at startup if the URI omits the database name.

```powershell
uv sync --locked
uv run --locked --env-file .env uvicorn diagnostic_log_service.app:app --host 127.0.0.1 --port 8080
```

Deploy behind an HTTPS reverse proxy that preserves the upload path and forwards `Authorization`. Allow requests of at least 256 KiB so the receiver can return its documented errors. Supply MongoDB credentials through the deployment's secret configuration. Bind the service locally when the proxy runs on the same host. Restart the process after changing policy or file-based credential bindings. Clients receive the updated policy on their next successful upload or poll. The [registry design record](docs/adr/0002-box-provisioning.md) describes the MongoDB records and access controls.

## Verify

From a separate PowerShell session, use a box token and its registered serial to verify the local route and policy. To test the paired desktop envelope, include `desktopInstallationId` with its actual installation UUID.

```powershell
$token = '<box-token>'
$body = @{ serialNumber = '<box-serial>'; events = @() } | ConvertTo-Json -Compress
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8080/api/v1/diagnostics/logs' -Headers @{ Authorization = "Bearer $token" } -ContentType 'application/json' -Body $body
```

Run the request and configuration tests with `uv run --locked --extra test python -m unittest discover -s tests -v`. To include MongoDB tests, set `DIAGNOSTICS_TEST_MONGODB_URI` to a disposable test server first. Those tests replace the URI's database path to create and drop isolated databases named `clawbox_logs_test_<random-id>`. If authentication uses a particular database, specify it with `authSource` in the test URI.
