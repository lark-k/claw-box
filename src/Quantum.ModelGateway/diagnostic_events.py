"""Fixed diagnostic event transport shared by the box services."""
import errno
import json
import logging
from pathlib import Path
import re
import socket
import threading
import time
from urllib.parse import urlsplit
import uuid

SOCKET = "/run/quantum-diagnostics/events.sock"
SERIAL_FILE = Path("/etc/clawbox/serial-number")
CONFIG_FILE = Path("/etc/quantum-diagnostics/config.json")
TOKEN_FILE = Path("/etc/quantum-diagnostics/token")
TOKEN_FORMAT = re.compile(r"[A-Za-z0-9._~+/-]{16,512}={0,2}")
RELEASE_ROOT = Path("/opt/clawbox-ota/releases")
RELEASE_ID = re.compile(r"(?:0|[1-9][0-9]{0,7})(?:\.(?:0|[1-9][0-9]{0,7})){2}")


def serial_number(value):
    if (not isinstance(value, str) or not value or value != value.strip()
            or not value.isprintable() or len(value.encode("utf-8")) > 128):
        raise ValueError("Expected a printable factory serial number of at most 128 UTF-8 bytes")
    return value


def diagnostics_endpoint(value):
    if not isinstance(value, str) or any(character.isspace() or ord(character) < 32 for character in value):
        raise ValueError("Expected a diagnostics HTTP or HTTPS endpoint")
    url = urlsplit(value)
    if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None or url.password is not None
            or "?" in value or "#" in value or url.path != "/api/v1/diagnostics/logs" or url.port == 0):
        raise ValueError("Expected an HTTP or HTTPS endpoint at /api/v1/diagnostics/logs")
    return url


def desktop_upload_credentials():
    config = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or config.get("enabled") is not True:
        raise ValueError("Log upload is disabled")
    token = TOKEN_FILE.read_text(encoding="ascii").strip()
    if not TOKEN_FORMAT.fullmatch(token):
        raise ValueError("Invalid upload credential")
    return {
        "serialNumber": serial_number(SERIAL_FILE.read_text(encoding="utf-8").removesuffix("\n")),
        "endpoint": diagnostics_endpoint(config.get("endpoint")).geturl(),
        "token": token,
    }


def running_release(path):
    release = Path(path).resolve().parent.parent
    if release.parent == RELEASE_ROOT and RELEASE_ID.fullmatch(release.name):
        return release.name
    return None


VERSION = running_release(__file__)
LOGGER = logging.getLogger("quantum.diagnostics")
_transport_lock = threading.Lock()
_pending_drops = 0
_last_overflow_warning = float("-inf")
EVENTS = {
    "box.gateway.started": "info",
    "box.gateway.stopping": "info",
    "box.gateway.stopped": "info",
    "box.gateway.model_unavailable": "warning",
    "box.gateway.upstream_selected": "info",
    "box.gateway.upstream_failed": "warning",
    "box.gateway.stream_failed": "error",
    "box.gateway.request_failed": "warning",
    "box.network.started": "info",
    "box.network.paired": "info",
    "box.network.wifi_changed": "info",
    "box.network.wifi_failed": "warning",
}


def identifier(value):
    try:
        return str(uuid.UUID(value)) if isinstance(value, str) and len(value) == 36 else None
    except ValueError:
        return None


def gateway_attributes(value):
    attrs = {}
    for key, allowed in (
        ("phase", {"catalog", "route", "request_body", "gateway", "upstream_connect", "upstream_request",
                   "upstream_headers", "upstream_read", "downstream_write"}),
        ("code", {"TIMEOUT", "CONNECTION_DROPPED", "CONNECTION_REFUSED", "DNS", "TLS", "PROTOCOL",
                  "IO", "HTTP_STATUS", "INVALID_RESPONSE", "EMPTY_CATALOG", "MODEL_NOT_IN_CATALOG",
                  "ALL_CANDIDATES_FAILED", "UPSTREAM_ROUTE_REJECTED"}),
        ("reason", {"SERVICE_START", "SIGTERM", "KEYBOARD_INTERRUPT", "SERVER_EXIT"}),
    ):
        item = value.get(key)
        if isinstance(item, str) and item in allowed:
            attrs[key] = item
    for key, maximum in (("httpStatus", 599), ("errno", 65535), ("processId", 2**31 - 1)):
        item = value.get(key)
        if type(item) is int and 0 < item <= maximum:
            attrs[key] = item
    if boot_id := identifier(value.get("bootId")):
        attrs["bootId"] = boot_id
    upstream = value.get("upstreamId")
    if isinstance(upstream, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,32}", upstream):
        attrs["upstreamId"] = upstream
    return attrs


def emit(name, pairing_id=None, operation_id=None, **details):
    global _pending_drops, _last_overflow_warning
    severity = EVENTS.get(name)
    if severity is None:
        return
    value = {"eventName": name}
    if VERSION is not None:
        value["version"] = VERSION
    for key, item in (("pairingId", pairing_id), ("operationId", operation_id)):
        if normalized := identifier(item):
            value[key] = normalized
    attrs = gateway_attributes(details)
    value.update(attrs)
    if severity != "info" or name in {"box.gateway.started", "box.gateway.stopping", "box.gateway.stopped"}:
        LOGGER.log(getattr(logging, severity.upper()), "%s %s", name, json.dumps(value, sort_keys=True))
    with _transport_lock:
        if _pending_drops:
            value["transportDropped"] = _pending_drops
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as client:
                client.setblocking(False)
                client.sendto(json.dumps(value).encode(), SOCKET)
            _pending_drops = 0
        except (OSError, AttributeError) as error:
            if isinstance(error, OSError) and error.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.ENOBUFS):
                _pending_drops += 1
                now = time.monotonic()
                if now - _last_overflow_warning >= 60:
                    LOGGER.warning("Box diagnostics socket is full. Unreported drops: %d", _pending_drops)
                    _last_overflow_warning = now
