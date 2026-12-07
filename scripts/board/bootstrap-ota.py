"""Factory-only installation of a signed application release and its OTA controller."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "src/ClawBox.Board.Ota"
sys.path.insert(0, str(SOURCE))
from release import BOARD_ARTIFACT, MAX_MANIFEST, checkpoint_path, https_url, read_manifest, select_artifact, verify_artifact
from updater import APP, CONFIG, STATE, SERVICES, Updater, board_compatible, systemctl, unpack, write_json


def install(args):
    if os.geteuid() != 0:
        raise SystemExit("Run as the board administrator.")
    board_compatible()
    subprocess.run(["/usr/bin/python3", "-B", "-c", "import dbus, gi, cryptography"], check=True)
    host_key = serialization.load_ssh_private_key(Path("/etc/ssh/ssh_host_ed25519_key").read_bytes(), password=None)
    if not isinstance(host_key, Ed25519PrivateKey):
        raise ValueError("Factory image requires an Ed25519 SSH host key")
    identity = host_key.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
    device = hashlib.sha256(identity).hexdigest()[:12]
    key_data = args.key.read_bytes()
    key = serialization.load_pem_public_key(key_data)
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError("Expected an Ed25519 public verification key")
    with args.manifest.open("rb") as source:
        envelope = source.read(MAX_MANIFEST + 1)
    manifest = read_manifest(envelope, key, args.channel)
    feed = {"channel": args.channel, "url": https_url(args.feed), "state_schema": 1}
    model = json.loads(args.gateway_config.read_text(encoding="utf-8-sig"))
    if not isinstance(model, dict) or not isinstance(model.get("model"), str) or not 0 < len(model["model"]) <= 256:
        raise ValueError("Gateway configuration requires a model name for pairing")
    model["clientTokensFile"] = "/var/lib/clawbox-network/model-clients.json"
    units = Path("/etc/systemd/system")
    network_state = Path("/var/lib/clawbox-network")
    gateway_state = Path("/var/lib/quantum-harness")
    aliases = {Path("/opt/clawbox-network"): "network", Path("/opt/quantum-harness"): "gateway"}
    avahi = Path("/etc/avahi/services/clawbox.service")
    unit_sources = {
        "clawbox-network.service": ROOT / "src/ClawBox.Board.Network/clawbox-network.service",
        "quantum-model-gateway.service": ROOT / "src/Quantum.ModelGateway/quantum-model-gateway.service",
        "clawbox-ota.service": SOURCE / "clawbox-ota.service",
        "clawbox-ota-recover.service": SOURCE / "clawbox-ota-recover.service",
    }
    reserved = [APP, STATE, CONFIG, network_state, gateway_state, avahi, *aliases,
                *(units / unit for unit in unit_sources)]
    if any(os.path.lexists(path) for path in reserved):
        raise ValueError("Factory provisioning requires a clean image without existing ClawBox application files")
    os.umask(0o077)
    created = []
    started = False
    try:
        # systemd's ReadWritePaths requires these directories before the network service starts.
        for path in (Path("/root/.ssh"), Path("/root/.openclaw")):
            if path.is_symlink() or (path.exists() and not path.is_dir()):
                raise ValueError("Unsafe board service directory")
            path.mkdir(mode=0o700, exist_ok=True)
        for path in (APP, STATE, CONFIG, network_state, gateway_state):
            path.mkdir()
            created.append(path)
        (APP / "releases").mkdir()
        target = APP / "releases" / manifest["release"]
        target.mkdir()
        with args.bundle.open("rb") as source, tempfile.TemporaryFile(dir=APP) as verified:
            verify_artifact(source, verified, select_artifact(manifest, *BOARD_ARTIFACT))
            verified.seek(0)
            unpack(verified, target)
        (APP / "control").mkdir()
        for name in ("release.py", "updater.py", "service.py"):
            shutil.copyfile(SOURCE / name, APP / "control" / name)
        write_json(CONFIG / "feed.json", feed)
        (CONFIG / "release-key.pem").write_bytes(key_data)
        write_json(checkpoint_path(STATE, args.channel), {
            "sequence": manifest["sequence"], "digest": hashlib.sha256(envelope).hexdigest(),
        })
        write_json(gateway_state / "model-gateway.json", model)
        (network_state / "join.key").write_text(secrets.token_hex(32) + "\n", encoding="ascii")
        Updater().switch(manifest["release"])
        for path, relative in aliases.items():
            path.symlink_to(APP / "current" / relative, target_is_directory=True)
            created.append(path)
        for name, source in unit_sources.items():
            path = units / name
            shutil.copyfile(source, path)
            created.append(path)
        avahi.parent.mkdir(parents=True, exist_ok=True)
        avahi.write_text(f"""<?xml version="1.0" standalone="no"?>
<!DOCTYPE service-group SYSTEM "avahi-service.dtd">
<service-group><name>ClawBox-{device}</name><service><type>_clawbox._tcp</type>
<port>22</port><txt-record>version=1</txt-record><txt-record>device={device}</txt-record>
</service></service-group>
""", encoding="ascii")
        created.append(avahi)
        systemctl("daemon-reload")
        systemctl("enable", "--now", "bluetooth.service", "avahi-daemon.service")
        systemctl("reload-or-restart", "avahi-daemon.service")
        started = True
        systemctl("enable", "clawbox-ota-recover.service")
        systemctl("enable", "--now", *SERVICES, "clawbox-ota.service")
        Updater.check_health()
        systemctl("is-active", "--quiet", "clawbox-ota.service")
    except Exception:
        if started:
            systemctl("disable", "--now", "clawbox-ota.service", *SERVICES, "clawbox-ota-recover.service")
        for path in reversed(created):
            if not path.is_symlink() and path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
        systemctl("daemon-reload")
        raise
    print(f"Provisioned ClawBox release {manifest['release']} on {args.channel}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--feed", required=True)
    parser.add_argument("--channel", choices=("pilot", "stable"), required=True)
    for name in ("manifest", "bundle", "key", "gateway-config"):
        parser.add_argument("--" + name, required=True, type=Path)
    install(parser.parse_args())
