"""Verify a ClawBox OTA manifest and the files it authorizes."""

import argparse
import os
from pathlib import Path
import sys

from cryptography.hazmat.primitives.serialization import load_pem_public_key

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src/ClawBox.Board.Ota"))
from release import BOARD_ARTIFACT, MAX_MANIFEST, RELEASE_ARTIFACTS, WINDOWS_TARGET, fetch, read_manifest, select_artifact, verify_artifact


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--feed", help="Public HTTPS manifest URL")
    source.add_argument("--manifest", type=Path, help="Saved manifest.json")
    parser.add_argument("--key", type=Path, required=True, help="Trusted OTA public PEM")
    parser.add_argument("--channel", choices=("pilot", "stable"), required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--sequence", type=int, required=True)
    local = parser.add_mutually_exclusive_group()
    local.add_argument("--installer", type=Path, help="Verify only this local Windows installer")
    local.add_argument("--bundle", type=Path, help="Verify only this local RK3568 bundle")
    args = parser.parse_args()

    key = load_pem_public_key(args.key.read_bytes())
    with (args.manifest.open("rb") if args.manifest else fetch(args.feed)) as source:
        manifest = read_manifest(source.read(MAX_MANIFEST + 1), key, args.channel, required=RELEASE_ARTIFACTS)
    if manifest["release"] != args.version or manifest["sequence"] != args.sequence:
        raise SystemExit("Unexpected release or publication sequence")

    artifacts = manifest["artifacts"]
    if args.installer:
        artifacts = [select_artifact(manifest, WINDOWS_TARGET, "installer")]
    if args.bundle:
        artifacts = [select_artifact(manifest, *BOARD_ARTIFACT)]
    local_path = args.installer or args.bundle
    with open(os.devnull, "wb") as sink:
        for artifact in artifacts:
            with (local_path.open("rb") if local_path else fetch(artifact["url"])) as source:
                verify_artifact(source, sink, artifact)
            print(f'Verified {artifact["target"]}/{artifact["role"]}')


if __name__ == "__main__":
    main()
