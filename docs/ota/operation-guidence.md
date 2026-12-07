# ClawBox OTA upgrade guide

One release ID identifies the Windows Quantum Harness installer and the matching application bundle for the RK3568 box. This guide covers publishing a release, installing it for the first time, and bringing an older installation onto OTA.

The repository contains the publishing and update tools. A signed pilot on the intended HTTPS feeds and physical RK3568 hardware is still required before stable promotion.

## From source code to the OTA feed

There are **seven steps** from the private source repository to the public stable feed. The CNB pilot job performs steps 2–5. Steps 1 and 6 are operator work, and the stable promotion job performs step 7.

| Step | What happens |
| --- | --- |
| 1. Prepare the release | Select the source revision on private CNB `main`. Run repository verification. Choose a new three-part release ID, the next pilot sequence, and an expiry in UTC. Configure the protected Windows runner, signing credentials, and HTTPS feed URLs before the first build. |
| 2. Build both packages | Build the Windows x64 NSIS installer and its blockmap, generate Windows update metadata, and package the two box application services from the same source revision. |
| 3. Sign and verify | Sign the Windows installer with Authenticode. Sign the box bundle digest and pilot manifest with the OTA key. The manifest records the release, channel, sequence, expiry, hardware and state schema, and each package’s URL, size, and SHA-256 digest. |
| 4. Upload versioned assets | Upload the four versioned attachments to the separate public CNB release repository. Download and hash the public attachments to confirm they match the manifest. |
| 5. Publish the pilot feed | Upload the signed pilot manifest to the pilot feed after the attachments are available. Read it back to confirm publication. |
| 6. Qualify the pilot | Verify anonymous downloads from Windows and the box. Test installation and updates on real hardware with two signed releases. |
| 7. Promote to stable | Publish a new signed stable manifest with its own sequence and expiry. It points to the exact assets tested on pilot. Verify the stable feed after publication. |

For runner setup and signing credentials, see the [release runbook](../../docs/development/ota-release.md). The publishing script initializes the pinned upstream submodule when building the release. The source repository stays private, and devices retrieve the public feed and attachments over HTTPS without a CNB token.

### Published files

| File | Location and purpose |
| --- | --- |
| Signed Windows `.exe` | Versioned release tag such as `v1.5.0`. Run it for the initial Windows installation or manual recovery. |
| Matching `.exe.blockmap` | Same versioned tag. Electron uses it for differential downloads when it has a usable installer cache. |
| `latest.yml` | Same versioned tag. Contains Electron’s Windows update metadata for that release. Both channels can reference the same file. |
| `ClawBox-1.5.0-rk3568.tar.gz` | Same versioned tag. Contains the `clawbox-network` and `quantum-model-gateway` application code. The signed bundle digest is carried in the manifest. |
| `manifest.json` | One signed file at each channel’s feed URL. Each points to the corresponding immutable versioned attachments. |

The default feed URLs are:

- Pilot — [ota-pilot/manifest.json](https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-pilot/manifest.json)
- Stable — [ota-stable/manifest.json](https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-stable/manifest.json)

If CNB’s channel URLs fail qualification, the channel manifests can use Tencent COS HTTPS. The versioned packages stay on CNB. Configure both feed URLs before packaging Windows or provisioning boxes.

### Upload and promote

On the private CNB repository’s `main` branch, select **Publish OTA pilot** and enter the release ID, pilot sequence, and UTC expiry. The job uploads the four versioned assets before publishing the pilot manifest. If the upload stops partway through, retain the original signed output directory and follow the [resume procedure](../../docs/development/ota-release.md#publish-and-qualify-the-pilot).

After pilot acceptance, select **Promote OTA to stable** and enter the tested release ID, the next stable sequence, and its UTC expiry. Promotion verifies the pilot manifest and public assets, then publishes the stable manifest. Keep earlier release attachments available for manual recovery and differential updates.

### Verify the feed

1. From Windows and the box, open the expected channel’s HTTPS endpoint without credentials. Confirm it resolves to the intended release and that every versioned attachment downloads without credentials.
2. From the repository root on a machine with Python and the board dependencies, run the following check. Use the trusted OTA public PEM from provisioning and supply the channel, expected version, and publication sequence. Repeat for stable after promotion.

   ```sh
   export OTA_FEED='https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-pilot/manifest.json'
   export OTA_CHANNEL='pilot'
   export OTA_VERSION='1.5.0'
   export OTA_SEQUENCE='1'
   export OTA_KEY='/path/to/clawbox-release-key.pem'

   PYTHONPATH=src/ClawBox.Board.Ota python3 -B - <<'PY'
   import os
   from pathlib import Path

   from cryptography.hazmat.primitives.serialization import load_pem_public_key
   from release import MAX_MANIFEST, fetch, read_manifest, verify_artifact

   key = load_pem_public_key(Path(os.environ["OTA_KEY"]).read_bytes())
   with fetch(os.environ["OTA_FEED"]) as response:
       manifest = read_manifest(response.read(MAX_MANIFEST + 1), key, os.environ["OTA_CHANNEL"])
   if manifest["release"] != os.environ["OTA_VERSION"] or manifest["sequence"] != int(os.environ["OTA_SEQUENCE"]):
       raise SystemExit("Unexpected release or publication sequence")
   for name, artifact in manifest["artifacts"].items():
       with fetch(artifact["url"]) as source, open(os.devnull, "wb") as sink:
           verify_artifact(source, sink, artifact)
       print(f"Verified {name}")
   PY
   ```

3. On Windows, verify the downloaded installer’s Authenticode status and compare the certificate subject with the expected release publisher.

   ```powershell
   $signature = Get-AuthenticodeSignature -LiteralPath 'C:\path\to\installer.exe'
   if ($signature.Status -ne 'Valid') { throw "Invalid installer signature ($($signature.Status))" }
   $signature.SignerCertificate.Subject
   ```

4. On the pilot hardware, test Windows-only, box-only, and combined updates. Check BLE pairing, Wi-Fi setup, model discovery, and a streaming chat. Test a cached differential download and the full-installer fallback, a second paired PC with an older release, a dropped connection, and rollback after a failed start or power interruption. Use the [pilot checklist](../../docs/development/ota-release.md#publish-and-qualify-the-pilot).

## Install on a fresh PC and box

1. **Choose a channel and release.** Use a qualified stable release for regular use or a pilot release on test devices. Obtain the signed manifest, matching box bundle and Windows installer, the trusted OTA public key, and a private model gateway configuration.
2. **Provision the box once.** Start with a clean, supported RK3568 image and a correct system clock. Run the bootstrap from the source checkout on the box. The example uses pilot. For stable, use the stable manifest and URL and pass `--channel stable`.

   ```sh
   sudo python3 -B scripts/board/bootstrap-ota.py --channel pilot \
     --feed 'https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-pilot/manifest.json' \
     --manifest /path/to/manifest.json --bundle /path/to/ClawBox-1.5.0-rk3568.tar.gz \
     --key /path/to/clawbox-release-key.pem --gateway-config /path/to/private-model-gateway.json
   ```

3. **Install on Windows.** Verify and run the signed installer for the same release ID. In Quantum Harness, open **More → Connect box**. Pair over Ethernet or Bluetooth, complete Wi-Fi setup if needed, then check model discovery and a streaming chat.
4. **Use OTA for later releases.** While connected to the box, open **More → Connect box → Application updates**, select **Check for updates**, and then **Install update** if an eligible release is offered. Keep the desktop open to follow progress.

## Move an existing installation onto OTA

A legacy installation needs a one-time manual cutover. The current box bootstrap requires a clean image and rejects existing application paths and service units. There is no supported in-place migration for a box installed with the old scripts.

1. **Back up the old setup.** Keep a restorable image of the legacy box and a secure backup of its gateway configuration, SSH identity, pairing records, and network settings. Back up Windows application data and workspaces before replacing the desktop app. Treat those backups as recovery material. The current bootstrap does not import legacy state.
2. **Provision a clean box image.** Use a replacement box or reimage the existing box after saving the recovery image. Apply the same one-time bootstrap described above. Supply the required gateway configuration through `--gateway-config`, then plan to pair the PCs again. The old box scripts and OTA bootstrap manage different layouts.
3. **Install the matching signed Windows installer manually.** For an existing Quantum Harness Next installation with the same installer identity, use the signed package’s over-install path after closing the app. Keep the backups until you have verified the result. The older WPF desktop uses a separate installation identity and has no automatic data migration to Quantum Harness Next. See [Windows installation and upgrade notes](../../docs/development/harness-next.md).
4. **Pair and validate.** Connect each PC to the provisioned box and confirm both use the same release ID. Verify model discovery and a streaming chat before relying on in-app updates for subsequent releases.

## What happens during an update

An in-app update begins from a paired PC with a live connection to the box. When both devices need an update, Windows downloads and verifies its installer first. The box then stages and installs its bundle, checks its services, and rolls back if activation fails. Windows installs only after the box reports success and is healthy on the target release. If either device is ahead of the channel, the app stops and shows the installed and offered release IDs.

Other paired PCs may temporarily lose access because normal use requires matching releases. If a PC cannot connect and read the box version, get that version from the initiating PC or the operator and run its matching signed Windows installer manually. For rollback and operator recovery, see the [release runbook](../../docs/development/ota-release.md#promote-and-recover) and [OTA policy](README.md).
