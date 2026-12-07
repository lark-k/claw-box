"""Build the RK3568 bundle or sign an OTA channel manifest from local artifacts."""

import argparse
import base64
import hashlib
import json
from pathlib import Path
import sys
import tarfile
from urllib.parse import quote

from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat, load_pem_private_key
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src/ClawBox.Board.Ota"))
from release import BOARD_ARTIFACT, MANIFEST_CONTEXT, RELEASE_ARTIFACTS, WINDOWS_TARGET, https_url, read_manifest, version


def build_bundle(output):
    network = ROOT / "src/ClawBox.Board.Network/clawbox_network"
    sources = {
        **{f"network/clawbox_network/{source.name}": source for source in network.glob("*.py")},
        "gateway/model-gateway.py": ROOT / "src/Quantum.ModelGateway/gateway.py",
    }
    for name in ("install-plugin.py", "configure-desktop.py"):
        sources[f"network/desktop-assets/{name}"] = ROOT / "scripts/board" / name
    for name in ("package.json", "openclaw.plugin.json", "index.js", "client.js"):
        sources[f"network/desktop-assets/{name}"] = ROOT / "src/ClawBox.OpenClawPlugin" / name
    with tarfile.open(output, "x:gz") as bundle:
        for name, source in sorted(sources.items()):
            if source.is_symlink() or not source.is_file():
                raise ValueError(f"Missing or unsafe release input: {source}")
            entry = tarfile.TarInfo(name)
            entry.size = source.stat().st_size
            entry.mode = 0o644
            with source.open("rb") as stream:
                bundle.addfile(entry, stream)


def sign_manifest(args):
    version(args.release)
    key = load_pem_private_key(args.key.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("The OTA signing credential must be an Ed25519 private key")
    artifacts = []
    files = (
        ((WINDOWS_TARGET, "installer"), args.installer),
        ((WINDOWS_TARGET, "blockmap"), args.blockmap),
        ((WINDOWS_TARGET, "update_metadata"), args.windows_metadata),
        (BOARD_ARTIFACT, args.box_bundle),
    )
    for (target, role), path in files:
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Missing or unsafe artifact: {path}")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").digest()
        artifacts.append({
            "target": target,
            "role": role,
            "url": f"{args.artifact_base.rstrip('/')}/{quote(path.name, safe='')}",
            "size": path.stat().st_size,
            "sha256": digest.hex(),
        })
    manifest = {
        "format": 2, "release": args.release, "channel": args.channel, "expires": args.expires,
        "sequence": args.sequence, "hardware": "rk3568", "state_schema": 1, "artifacts": artifacts,
    }
    payload = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    envelope = json.dumps({
        "payload": base64.b64encode(payload).decode("ascii"),
        "signature": base64.b64encode(key.sign(MANIFEST_CONTEXT + payload)).decode("ascii"),
    }).encode()
    read_manifest(envelope, key.public_key(), args.channel, required=RELEASE_ARTIFACTS)
    with args.output.open("xb") as output:
        output.write(envelope + b"\n")


def windows_metadata(args):
    version(args.release)
    with args.installer.open("rb") as stream:
        sha512 = base64.b64encode(hashlib.file_digest(stream, "sha512").digest()).decode("ascii")
    url = https_url(f"{args.artifact_base.rstrip('/')}/{quote(args.installer.name, safe='')}")
    metadata = {"version": args.release, "path": url, "sha512": sha512,
                "files": [{"url": url, "sha512": sha512, "size": args.installer.stat().st_size}]}
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(metadata, output, separators=(",", ":"))


def desktop_config(args):
    key = load_pem_private_key(args.key.read_bytes(), password=None)
    if not isinstance(key, Ed25519PrivateKey):
        raise ValueError("Expected the Ed25519 release signing key")
    public = key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump({"pilot": https_url(args.pilot_feed), "stable": https_url(args.stable_feed),
                   "publicKey": public.decode("ascii")}, output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    bundle = commands.add_parser("bundle")
    bundle.add_argument("--output", type=Path, required=True)
    metadata = commands.add_parser("windows-metadata")
    metadata.add_argument("--release", required=True)
    metadata.add_argument("--artifact-base", required=True)
    metadata.add_argument("--installer", type=Path, required=True)
    metadata.add_argument("--output", type=Path, required=True)
    config = commands.add_parser("desktop-config")
    config.add_argument("--pilot-feed", required=True)
    config.add_argument("--stable-feed", required=True)
    config.add_argument("--key", type=Path, required=True)
    config.add_argument("--output", type=Path, required=True)
    sign = commands.add_parser("sign")
    sign.add_argument("--release", required=True)
    sign.add_argument("--channel", choices=("pilot", "stable"), required=True)
    sign.add_argument("--sequence", type=int, required=True)
    sign.add_argument("--expires", required=True, help="UTC timestamp ending with Z")
    sign.add_argument("--artifact-base", required=True, help="Versioned HTTPS attachment directory")
    for name in ("installer", "blockmap", "windows-metadata", "box-bundle", "key", "output"):
        sign.add_argument("--" + name, type=Path, required=True)
    args = parser.parse_args()
    if args.command == "bundle":
        build_bundle(args.output)
    elif args.command == "windows-metadata":
        windows_metadata(args)
    elif args.command == "desktop-config":
        desktop_config(args)
    else:
        sign_manifest(args)


if __name__ == "__main__":
    main()
