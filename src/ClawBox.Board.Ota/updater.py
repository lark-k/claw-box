"""Stage and activate one complete RK3568 application release."""

import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import time

from cryptography.hazmat.primitives.serialization import load_pem_public_key
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from release import BOARD_ARTIFACT, MAX_MANIFEST, checkpoint_path, fetch, read_manifest, select_artifact, verify_artifact, version


APP = Path("/opt/clawbox-ota")
STATE = Path("/var/lib/clawbox-ota")
CONFIG = Path("/etc/clawbox-ota")
SERVICES = ("clawbox-network.service", "quantum-model-gateway.service")
DIAGNOSTICS = "quantum-diagnostics.service"
NETWORK_FILES = {"__init__.py", "ble.py", "desktop.py", "framing.py", "model.py", "network.py", "protocol.py"}
DESKTOP_ASSETS = {"install-plugin.py", "configure-desktop.py", "package.json", "openclaw.plugin.json", "index.js", "client.js"}
REQUIRED = {"gateway/model-gateway.py",
            "diagnostics/diagnostic_events.py", "diagnostics/diagnostics_uploader.py",
            *(f"network/clawbox_network/{name}" for name in NETWORK_FILES),
            *(f"network/desktop-assets/{name}" for name in DESKTOP_ASSETS)}
MEMBER = re.compile(r"(?:gateway/model-gateway\.py|network/clawbox_network/[a-z_]+\.py)")


def sync_directory(path):
    fd = os.open(path, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_json(path, value):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            json.dump(value, output, separators=(",", ":"))
            output.flush()
            os.fsync(output.fileno())
            os.replace(temporary, path)
            sync_directory(path.parent)
        finally:
            temporary.unlink(missing_ok=True)


def unpack(bundle, destination):
    names = set()
    total = 0
    with tarfile.open(fileobj=bundle, mode="r|gz") as archive:
        for entry in archive:
            total += entry.size
            allowed = entry.name in REQUIRED or MEMBER.fullmatch(entry.name)
            if (not entry.isfile() or not allowed or entry.name in names
                    or len(names) >= 256 or not 0 <= entry.size <= 4 * 1024 * 1024
                    or total > 32 * 1024 * 1024):
                raise ValueError("Invalid board bundle entry")
            names.add(entry.name)
            path = destination / entry.name
            path.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(entry) as source, path.open("xb") as output:
                shutil.copyfileobj(source, output)
                output.flush()
                os.fsync(output.fileno())
    if not REQUIRED <= names:
        raise ValueError("Incomplete board bundle")
    for directory, _, _ in os.walk(destination, topdown=False):
        sync_directory(directory)


def board_compatible():
    compatible = Path("/proc/device-tree/compatible").read_bytes().split(b"\0")
    if b"rockchip,rk3568" not in compatible:
        raise ValueError("Board is not an RK3568")


def systemctl(*args):
    subprocess.run(["/usr/bin/systemctl", *args], check=True, timeout=120)


def diagnostics_service(action):
    try:
        systemctl(action, DIAGNOSTICS)
    except (OSError, subprocess.SubprocessError) as error:
        print(f"Could not {action} {DIAGNOSTICS}: {type(error).__name__}", flush=True)


def stop_services():
    systemctl("stop", *SERVICES)
    gateway_result = subprocess.check_output(
        ["/usr/bin/systemctl", "show", "--property=Result", "--value", SERVICES[1]], timeout=10,
    )
    if gateway_result.strip() != b"success":
        raise RuntimeError("Gateway did not finish active requests before the stop deadline")
    diagnostics_service("stop")


def healthy():
    # The network unit is Type=notify and sends READY only after registering BLE advertising.
    for unit in SERVICES:
        systemctl("is-active", "--quiet", unit)
    network = subprocess.run(["/usr/bin/nmcli", "-t", "-f", "STATE", "general"],
                             check=True, timeout=10, capture_output=True, env={**os.environ, "LC_ALL": "C"})
    if not network.stdout.startswith(b"connected"):
        raise RuntimeError("Board network is offline")
    connection = http.client.HTTPConnection("127.0.0.1", 18792, timeout=5)
    try:
        connection.request("GET", "/health")
        if connection.getresponse().status != 200:
            raise RuntimeError("Gateway health check failed")
    finally:
        connection.close()


class Updater:
    def __init__(self, app=APP, state=STATE, config=CONFIG):
        self.app, self.state = app, state
        self.releases = app / "releases"
        self.journal = state / "status.json"
        self.configuration = json.loads((config / "feed.json").read_text(encoding="utf-8"))
        self.key = load_pem_public_key((config / "release-key.pem").read_bytes())
        if not isinstance(self.key, Ed25519PublicKey):
            raise ValueError("Expected an Ed25519 verification key")

    def installed(self):
        target = Path(os.readlink(self.app / "current"))
        if target.parent != Path("releases") or not (self.app / target).is_dir():
            raise ValueError("Invalid active release path")
        version(target.name)
        return target.name

    def status(self):
        if self.journal.exists():
            return json.loads(self.journal.read_text(encoding="utf-8"))
        return {"phase": "idle"}

    def record(self, phase, target, previous=None, **extra):
        write_json(self.journal, {"phase": phase, "target": target, "previous": previous, **extra})

    def selected(self, target):
        config = self.configuration
        if config["state_schema"] != 1:
            raise ValueError("Unsupported provisioned state schema")
        board_compatible()
        with fetch(config["url"]) as response:
            data = response.read(MAX_MANIFEST + 1)
        manifest = read_manifest(data, self.key)
        release = manifest["release"]
        checkpoint = checkpoint_path(self.state, config["channel"])
        digest = hashlib.sha256(data).hexdigest()
        accepted = False
        if checkpoint.exists():
            previous = json.loads(checkpoint.read_text(encoding="utf-8"))
            accepted = release == previous["release"]
            if version(release) < version(previous["release"]) or (accepted and digest != previous["digest"]):
                raise ValueError("Stale release manifest")
        installed = version(self.installed())
        if version(release) >= installed and not accepted:
            write_json(checkpoint, {"release": release, "digest": digest})
        if release != target or version(target) <= installed:
            raise ValueError("Selected release is no longer an eligible upgrade")
        return select_artifact(manifest, *BOARD_ARTIFACT)

    def switch(self, target):
        version(target)
        if not (self.releases / target).is_dir():
            raise ValueError("Release is missing")
        temporary = self.app / "current.next"
        temporary.unlink(missing_ok=True)
        temporary.symlink_to(Path("releases") / target, target_is_directory=True)
        os.replace(temporary, self.app / "current")
        sync_directory(self.app)

    def stage(self, target, artifact):
        with tempfile.TemporaryDirectory(prefix=".stage-", dir=self.releases) as work:
            staging = Path(work) / "release"
            staging.mkdir()
            with tempfile.TemporaryFile(dir=work) as bundle:
                with fetch(artifact["url"]) as source:
                    verify_artifact(source, bundle, artifact)
                bundle.seek(0)
                unpack(bundle, staging)
            dest = self.releases / target
            if dest.exists():
                shutil.rmtree(dest)
            staging.rename(dest)
            sync_directory(self.releases)

    def rollback(self, target, previous):
        self.record("rolling_back", target, previous)
        systemctl("stop", *SERVICES)
        diagnostics_service("stop")
        self.switch(previous)
        diagnostics_service("restart")
        systemctl("start", *SERVICES)
        self.check_health()
        self.record("rolled_back", target, previous)

    @staticmethod
    def check_health():
        deadline = time.monotonic() + 25
        while True:
            try:
                healthy()
                return
            except (OSError, subprocess.SubprocessError, RuntimeError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(1)

    def recover(self):
        status = self.status()
        phase = status["phase"]
        if phase in {"activating", "checking_health", "rolling_back"}:
            try:
                self.rollback(status["target"], status["previous"])
            except Exception as error:
                self.record("rollback_failed", status["target"], status["previous"])
                print(f"OTA recovery ended with {type(error).__name__}", flush=True)
        elif phase in {"queued", "verifying", "downloading"}:
            self.record("interrupted", status["target"])

    def update(self, target):
        version(target)
        previous = self.installed()
        activating = False
        try:
            self.record("verifying", target, previous)
            artifact = self.selected(target)
            self.record("downloading", target, previous)
            self.stage(target, artifact)
            self.record("activating", target, previous)
            activating = True
            stop_services()
            self.switch(target)
            diagnostics_service("restart")
            systemctl("start", *SERVICES)
            self.record("checking_health", target, previous)
            self.check_health()
            self.record("succeeded", target, previous)
        except Exception:
            if not activating:
                self.record("failed", target, previous)
                raise
            try:
                self.rollback(target, previous)
            except Exception:
                self.record("rollback_failed", target, previous)
                raise
            raise
