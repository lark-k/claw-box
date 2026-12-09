from datetime import datetime
import re
from uuid import UUID


MAX_BODY_BYTES = 256 * 1024
MAX_EVENTS = 100
SEVERITIES = ("trace", "debug", "info", "warning", "error", "critical")
UTC_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt][0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]+)?(?:[Zz]|\+00:00)"
)
OPERATIONS = ("discover", "pair-wired", "pair-wireless", "reconnect",
              "disconnect", "ota-start", "ota-status")
EMPTY_ATTRIBUTE_EVENTS = {
    "desktop.diagnostics": {
        "desktop.started", "desktop.update.failed", "desktop.model.selected",
        "desktop.model.fallback", "desktop.model.stream_failed",
    },
    "box.gateway": {
        "box.gateway.started", "box.gateway.upstream_selected",
        "box.gateway.upstream_failed", "box.gateway.stream_failed",
    },
    "box.network": {
        "box.network.started", "box.network.paired", "box.network.wifi_changed",
        "box.network.wifi_failed",
    },
    "box.diagnostics": set(),
}
REQUIRED_FIELDS = {
    "eventId", "occurredAt", "version", "severity", "component", "eventName", "attributes",
}
OPTIONAL_FIELDS = {"pairingId", "operationId"}


class InvalidBatch(ValueError):
    def __init__(self, event_index=None):
        self.event_index = event_index


def uuid_string(value):
    if not isinstance(value, str) or len(value) != 36:
        raise ValueError("Invalid UUID")
    normalized = str(UUID(value))
    if value.lower() != normalized:
        raise ValueError("Invalid UUID")
    return normalized


def serial_number(value):
    if (not isinstance(value, str) or not value or value.strip() != value
            or not value.isprintable() or len(value.encode("utf-8")) > 128):
        raise ValueError("Invalid serial number")
    return value


def validate_batch(body, credential_source):
    delegated = (credential_source == "box" and isinstance(body, dict)
                 and "desktopInstallationId" in body)
    expected = {"events", "serialNumber"} if credential_source == "box" else {"events"}
    if delegated:
        expected.add("desktopInstallationId")
    if not isinstance(body, dict) or body.keys() != expected:
        raise InvalidBatch()
    events = body["events"]
    if not isinstance(events, list) or len(events) > MAX_EVENTS:
        raise InvalidBatch()
    try:
        reported_serial = serial_number(body["serialNumber"]) if credential_source == "box" else None
        desktop_id = uuid_string(body["desktopInstallationId"]) if delegated else None
    except ValueError:
        raise InvalidBatch() from None
    validated = []
    for index, event in enumerate(events):
        try:
            validated.append(validate_event(event, "desktop" if delegated else credential_source))
        except ValueError:
            raise InvalidBatch(index) from None
    return reported_serial, desktop_id, validated


def validate_event(event, source):
    if (not isinstance(event, dict) or not REQUIRED_FIELDS <= event.keys()
            or not event.keys() <= REQUIRED_FIELDS | OPTIONAL_FIELDS):
        raise ValueError("Invalid event fields")
    component = event["component"]
    name = event["eventName"]
    if (not isinstance(component, str) or not component.startswith(source + ".")
            or component not in EMPTY_ATTRIBUTE_EVENTS or not isinstance(name, str)):
        raise ValueError("Invalid component or event name")
    version = event["version"]
    timestamp = event["occurredAt"]
    if not isinstance(version, str) or not version.isprintable():
        raise ValueError("Invalid version")
    if not isinstance(timestamp, str) or not UTC_TIMESTAMP.fullmatch(timestamp):
        raise ValueError("Invalid UTC timestamp")
    if event["severity"] not in SEVERITIES:
        raise ValueError("Invalid severity")
    attrs = event["attributes"]
    validate_attributes(component, name, attrs)
    document = {
        "event_id": uuid_string(event["eventId"]),
        "occurred_at": datetime.fromisoformat(timestamp.upper()),
        "version": version,
        "severity": event["severity"],
        "component": component,
        "event_name": name,
        "attributes": attrs,
    }
    for wire_name, storage_name in (("pairingId", "pairing_id"), ("operationId", "operation_id")):
        if wire_name in event:
            document[storage_name] = uuid_string(event[wire_name])
    return document


def validate_attributes(component, name, attrs):
    if isinstance(attrs, dict):
        if name in EMPTY_ATTRIBUTE_EVENTS[component] and not attrs:
            return
        if component == "desktop.diagnostics" and name == "desktop.companion.operation":
            if (attrs.keys() == {"operation", "outcome"} and attrs["operation"] in OPERATIONS
                    and attrs["outcome"] in ("ok", "failed", "timeout")):
                return
        if component in ("desktop.diagnostics", "box.diagnostics") and name == "diagnostics.upload_recovered":
            if (attrs.keys() == {"outageDurationMs", "droppedEventCount"}
                    and all(type(value) is int and 0 <= value < 2**63 for value in attrs.values())):
                return
    raise ValueError("Invalid event attributes")
