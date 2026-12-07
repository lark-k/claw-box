# ClawBox OTA release runbook

## Configure the release runner

- Use a dedicated Windows CNB runner tagged `clawbox-ota-windows` for the protected `main` branch. Install PowerShell 7.4+, Git, the repository’s .NET SDK, Python 3.11+ with the board and branding dependencies, and the upstream Windows signing prerequisites. Use one release runner and serialize publication and promotion.
- Create the public CNB repository `quantum.intelligence/claw-box-releases` with a `main` branch containing only public material. Set `QUANTUM_CNB_RELEASE_TOKEN` on the runner with release read/write access scoped to that repository. Keep the source repository private.
- Generate the Ed25519 release key on the protected signing machine. Set `QUANTUM_OTA_SIGNING_KEY_PATH` to the private PEM outside the checkout. Transfer the public PEM to factory provisioning through the trusted provisioning process.
- Set `DSH_PACKAGING_CONFIG_DIR` to an absolute path outside the checkout. Put `DSH_DESKTOP_AUTO_UPDATE_ENV=production` in `presets/production.env`. Put the Authenticode certificate path, SignTool path, key container and token PIN in `secrets/windows-signing.env` using the upstream Windows signing template. ClawBox OTA supplies its own release policy.

```powershell
# Generate the OTA signing key and export the public verification key.
openssl genpkey -algorithm ED25519 -out $env:QUANTUM_OTA_SIGNING_KEY_PATH
openssl pkey -in $env:QUANTUM_OTA_SIGNING_KEY_PATH -pubout -out clawbox-release-key.pem
```

The default channel URLs use the `ota-pilot` and `ota-stable` release tags and the `manifest.json` attachment. Verify anonymous reads and end-to-end replacement behavior before provisioning. When using Tencent COS, configure the protected runner’s `coscmd` for the feed bucket and set `QUANTUM_OTA_PILOT_FEED` and `QUANTUM_OTA_STABLE_FEED` to its public HTTPS `pilot/manifest.json` and `stable/manifest.json` URLs. Configure both endpoints before building the first installer. Windows selects the appropriate embedded URL based on the paired box’s provisioned channel.

## Publish and qualify the pilot

On CNB’s `main` branch, run **Publish OTA pilot** with a three-part release ID, a publication sequence greater than the previous pilot sequence, and an expiry in UTC. The job builds the Authenticode-signed installer, blockmap, Windows metadata, and box bundle. It signs the manifest and publishes the immutable attachments before exposing the pilot feed. Keep previous versioned attachments available for differential downloads and manual recovery.

If publication stops after the manifest is signed, retain the output directory printed in the build log. Resume with the original signed manifest and adjacent artifacts so any attachments already uploaded keep their original bytes.

```powershell
# Resume pilot publication with the original release artifacts.
./scripts/release/Invoke-OtaRelease.ps1 -Channel Pilot -Version 1.5.0 -ResumePilotManifest C:/path/to/pilot-manifest.json
```

Use the signed pilot manifest, its versioned box bundle, the trusted public PEM, and a private gateway configuration to provision a factory image. The image needs the RK3568 drivers, Python with D-Bus, GLib and cryptography, OpenSSH with loopback forwarding, NetworkManager, BlueZ, and Avahi. Set a correct system clock before verifying an expiring manifest. Run this from the source checkout on the clean box.

```sh
# Install the first application release, provision the pilot feed, and start the services.
sudo python3 -B scripts/board/bootstrap-ota.py --channel pilot \
  --feed 'https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-pilot/manifest.json' \
  --manifest /path/to/manifest.json --bundle /path/to/ClawBox-rk3568.tar.gz \
  --key /path/to/clawbox-release-key.pem --gateway-config /path/to/private-model-gateway.json
```

Install the matching signed Windows installer on two PCs. Pair both, publish a newer pilot, then test desktop-only, box-only, and coordinated updates. Verify BLE discovery, pairing, Wi-Fi setup, model discovery and streaming, temporary loss of access from the second PC, reconnect during activation, and rollback after a failed restart or power interruption. Test both the cached installer path with HTTP byte ranges and the full-installer fallback. Check that a feed behind either installed release offers no installation.

## Promote and recover

After the pilot passes, use **Promote OTA to stable** with its release ID and a fresh stable sequence and expiry. The job verifies the pilot signature and the publicly served packages and signs a stable manifest pointing to those same packages.

For a failed activation, inspect the retained status and the two application units on the box. A failed rollback requires operator recovery before another OTA starts.

```sh
# Inspect the last OTA result and application startup messages.
sudo cat /var/lib/clawbox-ota/status.json
sudo journalctl -u clawbox-ota.service -u clawbox-network.service -u quantum-model-gateway.service -b
```

If a Windows app cannot connect and read the box release, get the release ID from the operator or initiating PC, then install that version’s signed Windows installer from the public release repository. Debian, kernels, and drivers follow separate maintenance procedures.
