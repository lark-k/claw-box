"""Fixed diagnostic event transport shared by the box services."""
import errno
import json
import logging
import socket
import threading
import time
import uuid

SOCKET = "/run/quantum-diagnostics/events.sock"
LOGGER = logging.getLogger("quantum.diagnostics")
_transport_lock = threading.Lock()
_pending_drops = 0
_last_overflow_warning = float("-inf")
EVENTS = {
    "box.gateway.started": "info",
    "box.gateway.upstream_selected": "info",
    "box.gateway.upstream_failed": "warning",
    "box.gateway.stream_failed": "error",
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


def emit(name, pairing_id=None, operation_id=None):
    global _pending_drops, _last_overflow_warning
    severity = EVENTS.get(name)
    if severity is None:
        return
    value = {"eventName": name}
    for key, item in (("pairingId", pairing_id), ("operationId", operation_id)):
        if normalized := identifier(item):
            value[key] = normalized
    LOGGER.log(getattr(logging, "INFO" if severity == "info" else severity.upper()), "%s", name)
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
