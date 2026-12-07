"""Publish immutable OTA attachments and move one signed channel feed."""

import argparse
import base64
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.error import HTTPError
from urllib.parse import quote, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from cryptography.hazmat.primitives.serialization import load_pem_private_key

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/ClawBox.Board.Ota"))
from release import MANIFEST_CONTEXT, MAX_MANIFEST, RELEASE_ARTIFACTS, artifact_key, fetch, https_url, read_manifest, version

REPOSITORY = "quantum.intelligence/claw-box-releases"
API = f"https://api.cnb.cool/{REPOSITORY}/-/releases"
DOWNLOAD = f"https://cnb.cool/{REPOSITORY}/-/releases/download"
FEED_NAME = "manifest.json"


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def send(url, method, data=None, headers=None):
    request = Request(https_url(url), data=data, headers=headers or {}, method=method)
    try:
        return build_opener(NoRedirects()).open(request, timeout=120)
    except HTTPError as error:
        # Presigned addresses and bearer tokens must not appear in pipeline logs.
        raise RuntimeError(f"CNB request failed with HTTP {error.code}") from None


def api(path, method="GET", value=None, missing=False):
    headers = {"Authorization": f"Bearer {os.environ['QUANTUM_CNB_RELEASE_TOKEN']}", "Accept": "application/json"}
    body = None
    if value is not None:
        body = json.dumps(value).encode()
        headers["Content-Type"] = "application/json"
    try:
        with send(API + path, method, body, headers) as response:
            data = response.read(1024 * 1024)
        return json.loads(data) if data else None
    except RuntimeError as error:
        if missing and str(error) == "CNB request failed with HTTP 404":
            return None
        raise


def release_id(tag):
    item = api("/tags/" + quote(tag, safe=""), missing=True)
    if item is None:
        item = api("", "POST", {"tag_name": tag, "target_commitish": "main", "name": tag,
                               "draft": False, "prerelease": tag == "ota-pilot", "make_latest": "false"})
    if item["tag_name"] != tag or item["draft"]:
        raise ValueError("Unexpected public release")
    return "/" + quote(str(item["id"]), safe="")


def upload(release, path, overwrite=False):
    size = path.stat().st_size
    prepared = api(release + "/asset-upload-url", "POST", {
        "asset_name": path.name, "size": size, "overwrite": overwrite, "ttl": 0,
    })
    with path.open("rb") as source, send(prepared["upload_url"], "PUT", source, {"Content-Length": str(size)}):
        pass
    confirm = urljoin("https://api.cnb.cool", prepared["verify_url"])
    allowed = urlsplit(API + release + "/asset-upload-confirmation/")
    target = urlsplit(https_url(confirm))
    if target.netloc != allowed.netloc or not target.path.startswith(allowed.path):
        raise ValueError("Unexpected CNB upload confirmation endpoint")
    headers = {
        "Authorization": f"Bearer {os.environ['QUANTUM_CNB_RELEASE_TOKEN']}",
        "Accept": "application/vnd.cnb.api+json",
        "Content-Type": "application/json",
    }
    with send(confirm, "POST", headers=headers):
        pass


def read_feed(url):
    try:
        with fetch(url) as response:
            return response.read(MAX_MANIFEST + 1)
    except HTTPError as error:
        if error.code == 404:
            return None
        raise RuntimeError(f"Could not read public feed (HTTP {error.code})") from None


def verify_public(artifact):
    try:
        with fetch(artifact["url"]) as content:
            sha256 = hashlib.sha256()
            size = 0
            while piece := content.read(1024 * 1024):
                size += len(piece)
                if size > artifact["size"]:
                    raise ValueError("Public asset exceeds its signed size")
                sha256.update(piece)
    except HTTPError as error:
        if error.code == 404:
            return False
        raise RuntimeError(f"Could not read public attachment (HTTP {error.code})") from None
    if size != artifact["size"] or sha256.hexdigest() != artifact["sha256"]:
        raise ValueError("A public attachment differs from the signed artifact")
    return True


def sign_stable(pilot, sequence, expiry, key):
    payload = json.dumps(dict(pilot, channel="stable", sequence=sequence, expires=expiry),
                         sort_keys=True, separators=(",", ":")).encode()
    return json.dumps({"payload": base64.b64encode(payload).decode(),
                       "signature": base64.b64encode(key.sign(MANIFEST_CONTEXT + payload)).decode()}).encode() + b"\n"


def publish(args):
    key = load_pem_private_key(args.key.read_bytes(), password=None)
    channel = "pilot" if args.pilot_manifest else "stable"
    feed_context = dict(pilot=args.pilot_feed, stable=args.stable_feed)
    if channel == "pilot":
        envelope = args.pilot_manifest.read_bytes()
    else:
        pilot = read_manifest(read_feed(args.pilot_feed) or b"", key.public_key(), "pilot", required=RELEASE_ARTIFACTS)
        if pilot["release"] != args.release:
            raise ValueError("The selected release is no longer on the pilot channel")
        envelope = sign_stable(pilot, args.sequence, args.expires, key)
    manifest = read_manifest(envelope, key.public_key(), channel, required=RELEASE_ARTIFACTS)
    if manifest["release"] != args.release:
        raise ValueError("Version does not match the requested publication")
    existing = read_feed(feed_context[channel])
    if existing is not None and existing != envelope:
        previous = read_manifest(existing, key.public_key(), channel, now=datetime(1970, 1, 1, tzinfo=timezone.utc),
                                 required=RELEASE_ARTIFACTS)
        new_version, old_version = version(args.release), version(previous["release"])
        if manifest["sequence"] <= previous["sequence"] or new_version < old_version:
            raise ValueError("Publication would move the channel backwards")
        if new_version == old_version and sorted(manifest["artifacts"], key=artifact_key) != sorted(previous["artifacts"], key=artifact_key):
            raise ValueError("This release already has different artifacts")
    tag = f"v{args.release}"
    for artifact in manifest["artifacts"]:
        location = urlsplit(artifact["url"])
        name = location.path.rsplit("/", 1)[-1]
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+", name) or name in {".", ".."} or artifact["url"] != f"{DOWNLOAD}/{tag}/{name}":
            raise ValueError("The artifact must use a versioned URL in the designated public repository")
        if verify_public(artifact):
            continue
        if channel != "pilot":
            raise ValueError("A pilot artifact is missing")
        local = args.pilot_manifest.parent / name
        with local.open("rb") as source:
            local_digest = hashlib.file_digest(source, "sha256").hexdigest()
        if local.stat().st_size != artifact["size"] or local_digest != artifact["sha256"]:
            raise ValueError("Local attachment differs from the signed artifact")
        upload(release_id(tag), local)
        if not verify_public(artifact):
            raise ValueError("Uploaded attachment is not publicly available")
    if existing == envelope:
        return
    output = args.workspace / FEED_NAME
    output.write_bytes(envelope)
    feed_tag = f"ota-{channel}"
    if feed_context[channel] == f"{DOWNLOAD}/{feed_tag}/{FEED_NAME}":
        upload(release_id(feed_tag), output, overwrite=True)
    else:
        # For COS, the protected runner supplies CLI credentials and a single
        # configured bucket. Both public URLs are verified after publishing.
        subprocess.run(["coscmd", "upload", str(output), f"{channel}/{FEED_NAME}"], check=True)
    if read_feed(feed_context[channel]) != envelope:
        raise ValueError("Published channel feed could not be verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--key", type=Path, required=True)
    parser.add_argument("--pilot-feed", default=f"{DOWNLOAD}/ota-pilot/{FEED_NAME}")
    parser.add_argument("--stable-feed", default=f"{DOWNLOAD}/ota-stable/{FEED_NAME}")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--pilot-manifest", type=Path)
    mode.add_argument("--promote", action="store_true")
    parser.add_argument("--sequence", type=int)
    parser.add_argument("--expires")
    args = parser.parse_args()
    version(args.release)
    if args.promote and (args.sequence is None or args.expires is None):
        parser.error("Promotion requires --sequence and --expires")
    publish(args)
