from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re

from .contract import SEVERITIES, serial_number, uuid_string


@dataclass(frozen=True)
class Identity:
    source: str
    source_id: str
    authenticated_box_serial: str | None = None
    desktop_installation_id: str | None = None


@dataclass(frozen=True)
class Settings:
    mongo_uri: str
    credentials: dict[bytes, Identity]
    policy: dict
    admin_password: bytes | None = field(default=None, repr=False)

    @classmethod
    def from_environment(cls):
        uri = os.environ.get("DIAGNOSTICS_MONGODB_URI", "")
        if not uri.startswith(("mongodb://", "mongodb+srv://")):
            raise RuntimeError("Configure DIAGNOSTICS_MONGODB_URI with a MongoDB URI")
        minimum = os.environ.get("DIAGNOSTICS_MINIMUM_SEVERITY", "warning")
        try:
            lifetime = int(os.environ.get("DIAGNOSTICS_POLICY_VALID_FOR_SECONDS", "900"))
            interval = int(os.environ.get("DIAGNOSTICS_POLICY_POLL_AFTER_SECONDS", "300"))
            if minimum not in (*SEVERITIES, "off") or not 0 < interval <= lifetime <= 86400:
                raise ValueError
        except ValueError:
            raise RuntimeError("Invalid diagnostics capture policy") from None
        password = os.environ.get("DIAGNOSTICS_ADMIN_PASSWORD")
        if password is not None and (len(password) < 24 or not password.isascii() or not password.isprintable()):
            raise RuntimeError("DIAGNOSTICS_ADMIN_PASSWORD must contain at least 24 printable ASCII characters")
        credentials_path = os.environ.get("DIAGNOSTICS_CREDENTIALS_FILE")
        credentials = load_credentials(credentials_path) if credentials_path is not None else {}
        return cls(uri, credentials, {
            "minimumSeverity": minimum,
            "validForSeconds": lifetime,
            "pollAfterSeconds": interval,
        }, password.encode("ascii") if password is not None else None)


def load_credentials(path):
    try:
        bindings = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(bindings, list) or not bindings:
            raise ValueError
        credentials = {}
        for binding in bindings:
            if not isinstance(binding, dict) or binding.keys() != {"tokenSha256", "source", "sourceId"}:
                raise ValueError
            digest = binding["tokenSha256"]
            if not isinstance(digest, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
                raise ValueError
            key = bytes.fromhex(digest)
            if key in credentials:
                raise ValueError
            source = binding["source"]
            if source == "desktop":
                source_id = uuid_string(binding["sourceId"])
            elif source == "box":
                source_id = serial_number(binding["sourceId"])
            else:
                raise ValueError
            credentials[key] = Identity(source, source_id)
        return credentials
    except (OSError, ValueError, RecursionError):
        raise RuntimeError("Missing or invalid diagnostics credentials file") from None
