"""Signed release metadata shared by the board updater and release tooling."""

import base64
from datetime import datetime
import hashlib
import json
import re
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


MANIFEST_CONTEXT = b"clawbox-ota-manifest-v1\0"
MAX_MANIFEST = 64 * 1024
WINDOWS_TARGET = "windows-x64"
BOARD_TARGET = "rk3568"
BOARD_ARTIFACT = (BOARD_TARGET, "bundle")
RELEASE_ARTIFACTS = frozenset({
    BOARD_ARTIFACT,
    (WINDOWS_TARGET, "installer"),
    (WINDOWS_TARGET, "blockmap"),
    (WINDOWS_TARGET, "update_metadata"),
})
VERSION = re.compile(r"(0|[1-9][0-9]{0,7})\.(0|[1-9][0-9]{0,7})\.(0|[1-9][0-9]{0,7})")
DIGEST = re.compile(r"[0-9a-f]{64}")
ARTIFACT_TOKEN = re.compile(r"[a-z0-9]+(?:[-_][a-z0-9]+)*")


def checkpoint_path(state, channel):
    if channel not in ("pilot", "stable"):
        raise ValueError("Unsupported release channel")
    return state / f"feed-checkpoint-v3-{channel}.json"


def version(value):
    match = VERSION.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise ValueError("Invalid release ID")
    return tuple(map(int, match.groups()))


def https_url(value):
    if not isinstance(value, str) or any(ord(char) <= 32 for char in value) or "\\" in value:
        raise ValueError("Invalid HTTPS URL")
    url = urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.username is not None or url.fragment:
        raise ValueError("Expected an HTTPS URL without credentials or fragment")
    return value


class HttpsRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, https_url(newurl))


def fetch(url):
    request = Request(https_url(url), headers={"Accept-Encoding": "identity", "Cache-Control": "no-cache"})
    response = build_opener(HttpsRedirects()).open(request, timeout=30)
    if response.headers.get("Content-Encoding", "identity") != "identity":
        response.close()
        raise ValueError("Unexpected download encoding")
    return response


def parse_json(data):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON member")
            result[key] = value
        return result

    return json.loads(data.decode("utf-8"), object_pairs_hook=unique)


def decode(value, size=None):
    if not isinstance(value, str):
        raise ValueError("Invalid base64")
    result = base64.b64decode(value, validate=True)
    if size is not None and len(result) != size:
        raise ValueError("Invalid decoded size")
    return result


def artifact_key(artifact):
    return artifact["target"], artifact["role"]


def select_artifact(manifest, target, role):
    for artifact in manifest["artifacts"]:
        if artifact_key(artifact) == (target, role):
            return artifact
    raise ValueError(f"Missing release artifact for {target}/{role}")


def read_manifest(data, key: Ed25519PublicKey, *, required=(BOARD_ARTIFACT,), legacy_channel=None):
    if len(data) > MAX_MANIFEST:
        raise ValueError("Manifest exceeds limit")
    envelope = parse_json(data)
    if not isinstance(envelope, dict) or envelope.keys() != {"payload", "signature"}:
        raise ValueError("Invalid manifest envelope")
    payload = decode(envelope["payload"])
    key.verify(decode(envelope["signature"], 64), MANIFEST_CONTEXT + payload)
    manifest = parse_json(payload)
    if not isinstance(manifest, dict) or type(manifest.get("format")) is not int:
        raise ValueError("Unsupported manifest format")
    fields = {"format", "release", "hardware", "state_schema", "artifacts"}
    if manifest["format"] == 2 and legacy_channel in ("pilot", "stable"):
        # Only the publisher reads this format to establish the previous release during cutover.
        if manifest.keys() != fields | {"channel", "sequence", "expires"} or manifest["channel"] != legacy_channel:
            raise ValueError("Invalid legacy manifest fields or channel")
        if type(manifest["sequence"]) is not int or not 0 < manifest["sequence"] <= 2**53 - 1:
            raise ValueError("Invalid legacy publication sequence")
        expiry = manifest["expires"]
        if not isinstance(expiry, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", expiry):
            raise ValueError("Expected a legacy UTC expiry")
        datetime.fromisoformat(expiry.replace("Z", "+00:00"))
    elif manifest["format"] != 3:
        raise ValueError("Unsupported manifest format")
    elif manifest.keys() != fields:
        raise ValueError("Invalid manifest fields")
    version(manifest["release"])
    if manifest["hardware"] != "rk3568" or type(manifest["state_schema"]) is not int or manifest["state_schema"] != 1:
        raise ValueError("Unsupported hardware or persistent-state schema")
    artifacts = manifest["artifacts"]
    if not isinstance(artifacts, list):
        raise ValueError("Expected a release artifact list")
    seen = set()
    for artifact in artifacts:
        if not isinstance(artifact, dict) or artifact.keys() != {"target", "role", "url", "sha256", "size"}:
            raise ValueError("Invalid artifact fields")
        identity = artifact_key(artifact)
        if any(not isinstance(value, str) or not ARTIFACT_TOKEN.fullmatch(value) for value in identity):
            raise ValueError("Invalid artifact target or role")
        if identity in seen:
            raise ValueError("Duplicate release artifact")
        seen.add(identity)
        url = https_url(artifact["url"])
        if f'/v{manifest["release"]}/' not in urlsplit(url).path:
            raise ValueError("Artifact URL must identify this release")
        if not isinstance(artifact["sha256"], str) or not DIGEST.fullmatch(artifact["sha256"]):
            raise ValueError("Invalid artifact digest")
        if type(artifact["size"]) is not int or not 0 < artifact["size"] <= 2**32:
            raise ValueError("Invalid artifact size")
    if not seen.issuperset(required):
        raise ValueError("Incomplete release artifacts")
    return manifest


def verify_artifact(source, destination, artifact):
    digest = hashlib.sha256()
    count = 0
    while block := source.read(1024 * 1024):
        count += len(block)
        if count > artifact["size"]:
            raise ValueError("Artifact exceeds signed size")
        digest.update(block)
        destination.write(block)
    if count != artifact["size"] or digest.hexdigest() != artifact["sha256"]:
        raise ValueError("Artifact integrity check failed")
