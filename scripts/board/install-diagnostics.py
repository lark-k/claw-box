"""Install the optional diagnostics service from a managed release checkout on the box."""
import os
from pathlib import Path
import shutil
import subprocess


def main():
    if os.geteuid() != 0:
        raise SystemExit("Run as root")
    if Path("/opt/clawbox-ota/control/service.py").is_file():
        raise SystemExit("This box uses OTA. Follow the OTA redeployment and diagnostics provisioning guides.")
    source = Path(__file__).resolve().parents[2] / "src/Quantum.ModelGateway"
    library = Path("/usr/local/lib/quantum-diagnostics")
    systemd = Path("/etc/systemd/system")
    library.mkdir(mode=0o755, parents=True, exist_ok=True)
    for name in ("diagnostic_events.py", "diagnostics_uploader.py"):
        shutil.copyfile(source / name, library / name)
    shutil.copyfile(source / "quantum-diagnostics.service", systemd / "quantum-diagnostics.service")
    for name in ("quantum-model-gateway.service", "clawbox-network.service"):
        overrides = systemd / (name + ".d")
        overrides.mkdir(mode=0o755, exist_ok=True)
        (overrides / "diagnostics.conf").write_text(
            f"[Service]\nEnvironment=PYTHONPATH={library}\n", encoding="ascii")
    subprocess.run(["systemctl", "daemon-reload"], check=True, timeout=30)


if __name__ == "__main__":
    main()
