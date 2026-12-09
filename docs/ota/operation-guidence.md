# ClawBox OTA upgrade guide

[简体中文](operation-guidence.zh-CN.md) · [OTA policy](README.md)

One release ID identifies the Windows Quantum Harness installer and the matching application bundle for the RK3568 box. This guide covers publishing a release, installing it for the first time, and bringing an older installation onto OTA.

An **update feed** is the update index a device reads from a fixed HTTPS URL. In the box provisioning command, `--channel` sets the update feed ID (`pilot` or `stable`), and `--feed` sets the HTTPS URL of the signed manifest.

The repository contains the publishing and update tools. A signed pilot on the intended HTTPS feeds and physical RK3568 hardware is still required before stable promotion.

## Contents

- [Placeholders and example values](#placeholders-and-example-values)
- [Phase 1: From source code to the OTA feed](#phase-1-from-source-code-to-the-ota-feed)
  - [Release attachments and update feed URLs](#release-attachments-and-update-feed-urls)
  - [1. Prepare for manual publishing](#1-prepare-for-manual-publishing)
  - [2. Verify the source revision](#2-verify-the-source-revision)
  - [3. Create the versioned Release and publish the pilot index](#3-create-the-versioned-release-and-publish-the-pilot-index)
    - [Resume after an interruption](#resume-after-an-interruption)
  - [4. Qualify the pilot release](#4-qualify-the-pilot-release)
    - [4.1 Verify the update feed manifest and public attachments](#41-verify-the-update-feed-manifest-and-public-attachments)
    - [4.2 Test on physical devices](#42-test-on-physical-devices)
  - [5. Publish the stable index](#5-publish-the-stable-index)
- [Phase 2A: Install on a fresh PC and box](#phase-2a-install-on-a-fresh-pc-and-box)
  - [2A.1 Install and pair the devices](#2a1-install-and-pair-the-devices)
- [Phase 2B: Redeploy on existing devices](#phase-2b-redeploy-on-existing-devices)
- [Phase 3: In-app OTA updates and troubleshooting](#phase-3-in-app-ota-updates-and-troubleshooting)
  - [Qualify the pilot and inspect failures](#qualify-the-pilot-and-inspect-failures)
- [Appendix A: Publish from the CNB web UI](#appendix-a-publish-from-the-cnb-web-ui)
- [Appendix B: Switch the update feed on an installed box](#appendix-b-switch-the-update-feed-on-an-installed-box)

Choose the phase 2 procedure that matches your devices. Follow 2A for a fresh setup, 2B to redeploy an existing installation, or Phase 3 for routine application updates on a box with OTA.

At the start of each new PowerShell 7.4+ session, run these two lines. PowerShell then stops the current block when a command fails.

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
```

## Placeholders and example values

Replace the entire `<placeholder>` with your value and keep the surrounding quotes in commands. The tokens, domains, and paths below illustrate the format. Use a public-key path appropriate for the machine running the command.

| Placeholder | Example value |
| --- | --- |
| `<release-version>` | `1.5.0` |
| `<pilot-or-stable>` | `pilot` |
| `<ota-private-key-pem-path>` | `C:/secure/ota-private.pem` |
| `<ota-public-key-pem-path>` | `C:/release/ota-public.pem` |
| `<trusted-ota-public-key-pem-path>` | `/root/ota/ota-public.pem` or `C:/release/ota-public.pem` |
| `<cnb-release-token>` | `example-cnb-release-token` |
| `<pilot-manifest-path>` | `C:/release/ota/1.5.0/pilot-manifest.json` |
| `<signed-manifest-path>` | `/root/ota/manifest.json` or `C:/release/ota/1.5.0/manifest.json` |
| `<downloaded-windows-installer-path>` | `C:/Downloads/quantum-harness-1.5.0-win-x64-unsigned.exe` |
| `<private-model-gateway-config-path>` | `/root/ota/model-gateway.json` |
| `<factory-box-serial>` | `BOX-EXAMPLE-001` |
| `<log-upload-endpoint>` | `https://logs.example.com/api/v1/diagnostics/logs` |
| `<box-specific-diagnostics-token>` | `example-box-token-7Jk3mR9q` |
| `<redeployment-backup-directory>` | `/root/clawbox-pre-ota.A1b2C3` |
| `<feed-config-backup-path>` | `/etc/clawbox-ota/feed.json.backup.A1b2C3` |

## Phase 1: From source code to the OTA feed

For version `1.5.0`, upload and verify the four software attachments and signed manifest in the `v1.5.0` Release. Then publish to the `ota-pilot` update feed, qualify the pilot, and publish to the `ota-stable` update feed. [OTA policy](README.md#publishing-releases)

The table outlines the release workflow. Follow the numbered instructions below to publish manually.

| Step | What happens |
| --- | --- |
| Prepare the release | Select the source revision on private CNB `main`. Run repository verification. Choose a new three-part release ID higher than the current pilot version. Prepare the publishing tools, OTA private signing key, publishing token, and HTTPS feed URLs before the first build. |
| Build both packages | Build the Windows x64 NSIS installer and its blockmap, generate Windows update metadata, and package the two box application services from the same source revision. |
| Sign and verify | Sign the release’s only manifest with the OTA key. It records the release, hardware and state schema, and each package’s URL, size, and SHA-256 digest. |
| Create the versioned Release and upload assets | Create or reuse the `v1.5.0` Release in the public CNB release repository and upload all four attachments. Download the attachments from their public URLs to verify sizes and digests. Then upload and verify the signed manifest under the same versioned Release. |
| Publish the pilot index | After verifying the four attachments and signed manifest in the versioned Release, publish the exact `manifest.json` to `ota-pilot`. Read it back to confirm publication. |
| Qualify the pilot | Verify anonymous downloads from Windows and the box. Test installation and updates on real hardware with two signed releases. |
| Publish the stable index | After pilot qualification, publish the exact signed `manifest.json` from the versioned Release to `ota-stable`. Verify the stable feed after publication. |

The publishing script initializes the pinned upstream submodule when building the release. The source repository stays private, and devices retrieve the public feed and attachments over HTTPS without a CNB token.

### Release attachments and update feed URLs

With default CNB hosting, the regular Release archives a specific version. The update feeds use two fixed special Releases, `ota-pilot` and `ota-stable`, that are reused across versions. The table shows the complete list of published attachments.

| File | Regular versioned Release, e.g. `v1.5.0` | Pilot update feed `ota-pilot` | Stable update feed `ota-stable` |
| --- | --- | --- | --- |
| Windows `.exe` | Windows installer | — | — |
| Matching `.exe.blockmap` | Block map for Electron differential downloads | — | — |
| `latest.yml` | Electron Windows update metadata | — | — |
| `ClawBox-1.5.0-rk3568.tar.gz` | RK3568 box application bundle | — | — |
| `manifest.json` | The only signed manifest for that version | Signed manifest for the current pilot version | Signed manifest for the current stable version |

Each update feed holds only `manifest.json`, a byte-identical copy of the signed manifest in the corresponding versioned Release. It records the download URL, size, and SHA-256 digest of all four software attachments.

Default update feed URLs

- Pilot — [ota-pilot/manifest.json](https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-pilot/manifest.json)
- Stable — [ota-stable/manifest.json](https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-stable/manifest.json)

> **Important: Use separate URLs for pilot and stable, and match each update feed ID to its URL.** Format 3 signs one manifest per version. Pilot and stable use the same manifest when they offer the same version. Devices fetch the manifest from the configured URL, so a stable URL pointing to the pilot manifest can expose a pilot release before it passes qualification.
>
> When building the Windows installer, use the stable manifest URL if you override `QUANTUM_OTA_STABLE_FEED`. The box commands derive the default CNB URL from `channel`. When overriding `feed`, use the manifest URL for the selected update feed. The box fetches from `--feed`, while Windows uses the ID reported by the box to select its embedded URL. The defaults above already use separate URLs.

If CNB’s update feed URLs fail qualification, the update feed manifests can use Tencent COS HTTPS. The versioned packages stay on CNB. Configure both feed URLs before packaging Windows or provisioning boxes.

### 1. Prepare for manual publishing

Open PowerShell on your Windows computer and change to the root of your local repository checkout. Run the publishing commands below in that terminal. Install PowerShell 7.4+, Git, the repository's .NET SDK, Python 3.11+ with the board and branding dependencies, and the upstream Windows packaging prerequisites.

Create the public CNB repository `quantum.intelligence/claw-box-releases` with a `main` branch containing only public material. Obtain a CNB token with Release read/write access to that repository and set `$env:QUANTUM_CNB_RELEASE_TOKEN` when publishing. Keep the source repository private.

To create the signing key for the first time, run these commands in PowerShell on Windows with OpenSSL installed. Choose output paths in a secure directory outside the checkout, generate the Ed25519 private key, and export its public key. Set the signing key path in the current PowerShell session after both OpenSSL commands succeed.

```powershell
# Choose where to write the new private PEM.
$privateKeyPath = '<ota-private-key-pem-path>'
# Choose where to write the public PEM for device provisioning.
$publicKeyPath = '<ota-public-key-pem-path>'
# Stop if the path already holds a key used by existing devices.
if (Test-Path -LiteralPath $privateKeyPath) { throw 'A signing key already exists at this path' }
# Generate the Ed25519 private key used to sign release manifests.
openssl genpkey -algorithm ED25519 -out $privateKeyPath
# Export the public key for signature verification on devices.
openssl pkey -in $privateKeyPath -pubout -out $publicKeyPath
# Set the private key path that the publishing script reads from this PowerShell session.
$env:QUANTUM_OTA_SIGNING_KEY_PATH = $privateKeyPath
```

Keep the private PEM in a secure location outside the checkout. Transfer the public PEM to factory provisioning through a trusted process. The OTA key signs the manifest that covers the installer’s size and SHA-256 digest. The Windows installer is unsigned.

Before provisioning devices, verify anonymous reads and manifest replacement at both feed URLs. If using Tencent COS, configure `coscmd` locally for the feed bucket and set `QUANTUM_OTA_PILOT_FEED` and `QUANTUM_OTA_STABLE_FEED` to its public HTTPS `pilot/manifest.json` and `stable/manifest.json` URLs before building the first installer. Windows chooses the embedded URL according to the paired box’s update feed.

### 2. Verify the source revision

Run in PowerShell 7.4+ from the repository root on Windows. Continue after the verification command succeeds.

```powershell
# Run the repository build and test checks before publishing.
pwsh -NoProfile -File scripts/ci/Verify.ps1
```

### 3. Create the versioned Release and publish the pilot index

`-Channel` selects the publishing operation. With default CNB hosting, `Pilot` builds a new release, uploads the versioned attachments, then replaces the `manifest.json` attachment on the `ota-pilot` Release through the CNB API. `Stable` uploads the same qualified signed manifest as the `manifest.json` attachment on the `ota-stable` Release. The script calls the API with the publishing token and downloads the manifest again to verify it. Devices continue using their fixed feed URLs.

Run the commands below in PowerShell from the root of your local checkout. Replace the private key path and token placeholder and enter a new three-part version higher than the current pilot version.

```powershell
# Tell the publisher which private key to use for the manifest.
$env:QUANTUM_OTA_SIGNING_KEY_PATH = '<ota-private-key-pem-path>'
# When publishing manually, replace the placeholder with a CNB token that has release read/write access.
$env:QUANTUM_CNB_RELEASE_TOKEN = '<cnb-release-token>'
# Assign the three-part version shared by the Windows and box packages.
$releaseVersion = '<release-version>'
# A new pilot release rebuilds the Windows installer and blockmap from the checked-out source and generates latest.yml.
# Package the box network service and model gateway, then sign the pilot manifest locally.
# Create or reuse the versioned Release and verify all four uploaded attachments before updating ota-pilot/manifest.json.
./scripts/release/Invoke-OtaRelease.ps1 -Channel Pilot -Version $releaseVersion
```

#### Resume after an interruption

The script prints its output directory under `artifacts/releases/ota/`. If publication is interrupted, resume with the original signed manifest and adjacent files. Use the same environment settings and release version. Retain the signed release manifest for manual verification after the update feed advances. Use format-3 manifests for initial provisioning, publication, and retries.

```powershell
# Resume with the original signed manifest and the Windows and RK3568 artifacts beside it. This skips building and packaging.
./scripts/release/Invoke-OtaRelease.ps1 -Channel Pilot -Version $releaseVersion -ResumePilotManifest '<pilot-manifest-path>'
```

### 4. Qualify the pilot release

#### 4.1 Verify the update feed manifest and public attachments

Use this check to qualify a published release. The script downloads the manifest from the update feed URL, verifies its signature and expected version, then downloads and checks every public attachment it references. The [example manifest](README.md#example-manifest) shows the four SHA-256 digests and one OTA signature. Run from the repository root with Python and `cryptography` available. Obtain the public PEM through a separate trusted source. The command needs no CNB token and prints four `Verified` lines for the current Windows and RK3568 release.

On Windows, use PowerShell. For stable, set `$channel` to `stable` and use its expected release version.

```powershell
# Select the public feed to ask for the signed manifest.
$channel = 'pilot'
$feed = "https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-$channel/manifest.json"
# Record the independently obtained public key and expected release version.
$verify = @{
    key = '<trusted-ota-public-key-pem-path>'
    version = '<release-version>'
}
# Build the reusable argument list for feed and local installer verification.
$verifyArgs = @('--key', $verify.key, '--version', $verify.version)
# Verify the manifest signature and compare every public artifact with its signed size and hash.
python -B scripts/release/verify-ota-release.py --feed $feed @verifyArgs
```

On the box, use a Linux shell. When verifying stable, set `channel` to `stable` and use its expected release version. Keep these shell variables for provisioning.

```sh
# Select the update feed and derive its signed manifest URL from the feed ID.
channel='pilot'
feed="https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-$channel/manifest.json"
# Set the release version supplied by the operator.
release_version='<release-version>'
# Point to the trusted public PEM obtained separately from the release.
public_key='<trusted-ota-public-key-pem-path>'
# Verify the signed manifest and its public artifacts from the box.
python3 -B scripts/release/verify-ota-release.py --feed "$feed" \
  --key "$public_key" --version "$release_version"
```

To verify a saved manifest and its public attachments, use `--manifest <signed-manifest-path>` in place of `--feed`.

#### 4.2 Test on physical devices

Follow the [pilot qualification checklist](#qualify-the-pilot-and-inspect-failures) to test installation and updates on real hardware. Publish the stable index after the pilot passes.

### 5. Publish the stable index

After the pilot passes on real hardware, run the following in your local PowerShell terminal with the qualified release version. If you opened a new terminal, set the signing key path, publishing token, and `$releaseVersion` again. The script verifies that the pilot manifest matches the versioned Release, then publishes the exact same signed file to `ota-stable`. Then [verify the stable feed](#41-verify-the-update-feed-manifest-and-public-attachments).

```powershell
# Verify the published pilot artifacts, then copy the signed manifest to ota-stable.
./scripts/release/Invoke-OtaRelease.ps1 -Channel Stable -Version $releaseVersion
```

## Phase 2A: Install on a fresh PC and box

### 2A.1 Install and pair the devices

1. **Prepare the stable release for installation.** Use the same release on the new PC and box after it passes pilot qualification and is published to the stable update feed. Get the release version from the release operator, obtain the trusted OTA public key separately, and get the private model gateway configuration from the box operator. If the selected feed uses object storage, set `feed` to its deployed HTTPS manifest URL. For a pilot box, set `channel` to `pilot` and use its release version.

   On the box, set the parameters in a Linux shell and use the same terminal for step 2.

   ```sh
   # Select the update feed and derive its signed manifest URL from the feed ID.
   channel='stable'
   feed="https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-$channel/manifest.json"
   # Set the expected release to check against the manifest.
   release_version='<release-version>'
   # Point to the independently obtained public key to verify the manifest signature.
   public_key='<trusted-ota-public-key-pem-path>'
   # Set the download URL and filename for the versioned box bundle.
   artifact_base="https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/v$release_version"
   bundle="ClawBox-$release_version-rk3568.tar.gz"
   gateway_config='<private-model-gateway-config-path>'
   # Set the factory serial number, HTTP or HTTPS log upload endpoint, and raw token.
   set +x
   box_serial='<factory-box-serial>'
   diagnostics_endpoint='<log-upload-endpoint>'
   diagnostics_token='<box-specific-diagnostics-token>'
   ```

2. **Provision the box once.** Start with a clean supported RK3568 image and a correct clock. The image needs the RK3568 drivers, Python with D-Bus, GLib and cryptography, OpenSSH with loopback forwarding, NetworkManager, BlueZ, and Avahi. From the box’s source checkout, reuse the Linux variables set in step 1 and use the private gateway configuration prepared by the operator. The bootstrap verifies the downloaded bundle against the signed manifest and starts the network service, model gateway, log uploader, and OTA updater.

   Before provisioning, register the box with the log receiver as `source=box` and `sourceId=<factory-box-serial>`, and assign a distinct token. Fill in the gateway configuration path, serial number, log upload endpoint, and raw box token in step 1. Run the block below in Bash in the same terminal. Provide the real token through a private provisioning script or system to keep it out of terminal history. Bootstrap writes the device identity, log upload configuration, and root-only token file. The checks should print four `active` lines. Confirm that the receiver accepted a log upload request for the serial number. [Log upload guide](../diagnostic_logs/README.md)

   ```bash
   # Stop on an error so a failed download or check blocks provisioning.
   set -e
   set +x
   # Create a temporary directory for the manifest and box bundle.
   board_stage=$(mktemp -d)
   # Save the update feed manifest locally over HTTPS so it can be verified before use.
   curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
     --output "$board_stage/manifest.json" "$feed"
   # Download the matching RK3568 bundle into the same directory.
   curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
     --output "$board_stage/$bundle" "$artifact_base/$bundle"
   # Verify the target release and compare the local bundle with the signed size and digest.
   python3 -B scripts/release/verify-ota-release.py --manifest "$board_stage/manifest.json" \
     --key "$public_key" --version "$release_version" \
     --bundle "$board_stage/$bundle"
   # Install the verified bundle as root and configure the feed, trust key, and gateway.
   # Save the update feed ID and manifest URL in /etc/clawbox-ota/feed.json on the box.
   printf '%s\n' "$diagnostics_token" |
     sudo python3 -B scripts/board/bootstrap-ota.py --channel "$channel" --feed "$feed" \
       --manifest "$board_stage/manifest.json" --bundle "$board_stage/$bundle" \
       --key "$public_key" --gateway-config "$gateway_config" \
       --box-serial="$box_serial" --diagnostics-endpoint="$diagnostics_endpoint" --diagnostics-token-stdin
   unset diagnostics_token
   # Check the network, gateway, log uploader, and OTA updater.
   for unit in clawbox-network.service quantum-model-gateway.service quantum-diagnostics.service clawbox-ota.service; do
     systemctl is-active "$unit"
   done
   # Read recent service logs from this boot to check for startup errors.
   sudo journalctl -u clawbox-network.service -u quantum-model-gateway.service -u quantum-diagnostics.service -u clawbox-ota.service -b --no-pager -n 80
   ```

3. **Install on Windows.**

   **3.1 Download the installer.** Open the official download link shared by release or operations staff. Download the Windows `.exe` that matches the box release.

   **3.2 Verify the local installer (optional).** Before distributing the file, installing offline, or restoring an older release, release or operations staff can check the size and SHA-256 of the downloaded `.exe` against the signed manifest. Run the following from the repository root before starting the installer. Use `$feed` and `$verifyArgs` from [release verification](#41-verify-the-update-feed-manifest-and-public-attachments) with the update feed and version that match the installer.

   ```powershell
   $installer = '<downloaded-windows-installer-path>'
   python -B scripts/release/verify-ota-release.py --feed $feed --installer $installer @verifyArgs
   ```

   If the update feed has advanced to another version, replace `--feed $feed` with `--manifest '<signed-manifest-path>'`. A successful check prints `Verified windows-x64/installer`.

   **3.3 Run the installer.** Double-click the `.exe` to install it.

4. **Connect the box and use OTA.** After installation, open **More → Connect box** in Quantum Harness. Pair over Ethernet or Bluetooth, complete Wi-Fi setup if needed, then check model discovery and a streaming chat. For later updates, open **More → Connect box → Application updates**, select **Check for updates**, and then **Install update** if an eligible release is offered. Keep the desktop open to follow progress.

   After pairing, Windows automatically obtains the box's log upload credentials and uploads directly. Deploy the compatible log receiver before rolling out the box and Windows releases. [Windows log upload setup](../diagnostic_logs/README.md#windows-desktop-setup)

## Phase 2B: Redeploy on existing devices

### Deploy the new version

Use the box's local console and a source checkout that matches the OTA release. Use this procedure when both application services are enabled and running, including when the box already has an older OTA updater in the layout installed by `bootstrap-ota.py`. Close Quantum Harness on all paired PCs and keep it closed until the redeploy is complete. Use this procedure to replace the updater itself. For routine application updates on an OTA-equipped box, use Phase 3.

Redeployment preserves the OS, SSH host keys, NetworkManager Wi-Fi profiles, box identity, log upload settings, token, and queued logs. It recreates OTA and pairing state. Take a restorable disk image before starting. Use a clean image if the OS lacks the required drivers or dependencies. This procedure has yet to be tested on physical boxes.

1. **Prepare and verify the signed release.** From a repository checkout outside the legacy application directories, enter an administrator Bash shell with `sudo bash`. Set `channel` to `pilot` or `stable` as directed by the release operator and fill in the corresponding version. To switch update feeds before deployment, rerun the preparation commands. Keep the trusted public key outside the old application directories. The commands copy the existing gateway configuration to a private staging directory. Change `gateway_config` if operations staff supplied a replacement. If Tencent COS hosts the selected update feed's manifest, set `feed` to its public HTTPS URL and keep `artifact_base` pointed at the versioned CNB Release. For a box being configured for log uploads for the first time, register its factory serial number with the receiver and set the serial number, endpoint, and raw token below. Run the Phase 2B command blocks in order in the same shell. Continue only after each succeeds.

   On the box, set the parameters for step 2 in the same shell.

   ```bash
   set +x
   # Choose the update feed and derive its signed manifest URL from the feed ID.
   channel='<pilot-or-stable>'
   feed="https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-$channel/manifest.json"
   release_version='<release-version>'
   public_key='<trusted-ota-public-key-pem-path>'
   # Derive the versioned bundle filename and download URL.
   bundle="ClawBox-$release_version-rk3568.tar.gz"
   artifact_base="https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/v$release_version"
   gateway_config='/var/lib/quantum-harness/model-gateway.json'
   # Set the factory serial number, HTTP or HTTPS log upload endpoint, and raw token for first-time provisioning.
   # A box already configured for log uploads keeps its saved values.
   box_serial='<factory-box-serial>'
   diagnostics_endpoint='<log-upload-endpoint>'
   diagnostics_token='<box-specific-diagnostics-token>'
   ```

   ```bash
   # Create a private staging directory for the downloaded files.
   stage=$(mktemp -d /root/clawbox-ota-stage.XXXXXX)
   (
     # Stop the preparation block if any check or download fails.
     set -e
     case "$channel" in
       pilot|stable) ;;
       *) printf '%s\n' 'Set channel to pilot or stable.' >&2; exit 1 ;;
     esac
     # Confirm that the private staging directory was created.
     test -d "$stage"
     # Verify hardware and Python dependencies before stopping the old services.
     grep -aqzFx 'rockchip,rk3568' /proc/device-tree/compatible
     /usr/bin/python3 -B -c 'import dbus, gi, cryptography'
     # Check that the two local inputs and the SSH host key are readable.
     test -r "$public_key"
     test -r "$gateway_config"
     test -r /etc/ssh/ssh_host_ed25519_key
     # Copy the gateway configuration before moving its legacy directory.
     install -m 600 -- "$gateway_config" "$stage/model-gateway.json"
     # Download the selected manifest and versioned bundle over HTTPS.
     curl -fsSL --proto '=https' --proto-redir '=https' -o "$stage/manifest.json" "$feed"
     curl -fsSL --proto '=https' --proto-redir '=https' -o "$stage/$bundle" "$artifact_base/$bundle"
     # Verify the signed manifest and compare the local bundle with it.
     /usr/bin/python3 -B scripts/release/verify-ota-release.py --manifest "$stage/manifest.json" \
       --key "$public_key" --version "$release_version" \
       --bundle "$stage/$bundle"
     printf '%s\n' "$channel" "$feed" > "$stage/verified-feed"
   )
   ```

2. **Back up the current installation and run OTA bootstrap.** The commands check the installation layout and, on a box with OTA, check that the updater has finished its work. If a check fails before a backup path is printed, resolve the reported issue before continuing. Save the printed path. If a later command fails, use the rollback block below. The commands preserve administrator SSH keys and remove ClawBox pairing entries so PCs can pair again.

   For first-time log upload provisioning, this step uses the variables from step 1 and validates them before stopping services. If log uploads are enabled, confirm after redeployment that the receiver accepted a log upload request for the serial number.

   ```bash
   (
     set -e
     umask 077
     set +x
     cmp -s -- "$stage/verified-feed" <(printf '%s\n' "$channel" "$feed") ||
       { printf '%s\n' 'Rerun the Stage 2B preparation block first.' >&2; exit 1; }
     app_units=(clawbox-network.service quantum-model-gateway.service)
     ota_units=(clawbox-ota.service clawbox-ota-recover.service)
     ota_paths=(/opt/clawbox-ota /etc/clawbox-ota /var/lib/clawbox-ota
       "/etc/systemd/system/${ota_units[0]}" "/etc/systemd/system/${ota_units[1]}")
     for unit in "${app_units[@]}"; do
       test "$(systemctl is-enabled "$unit")" = enabled
       systemctl is-active --quiet "$unit"
     done

     ota_count=0
     for path in "${ota_paths[@]}"; do
       if [ -e "$path" ] || [ -L "$path" ]; then
         ota_count=$((ota_count + 1))
       fi
     done
     units=("${app_units[@]}")
     diagnostics_unit=quantum-diagnostics.service
     diagnostics_path="/etc/systemd/system/$diagnostics_unit"
     diagnostics_paths=("$diagnostics_path")
     bootstrap=(/usr/bin/python3 -B scripts/board/bootstrap-ota.py --channel "$channel" --feed "$feed"
       --manifest "$stage/manifest.json" --bundle "$stage/$bundle"
       --key "$public_key" --gateway-config "$stage/model-gateway.json")
     diagnostics_args=()
     if [ ! -e /etc/clawbox/serial-number ] && [ ! -e /etc/quantum-diagnostics/config.json ] &&
        [ ! -e /etc/quantum-diagnostics/token ]; then
       diagnostics_args=(--box-serial="$box_serial" --diagnostics-endpoint="$diagnostics_endpoint" --diagnostics-token-stdin)
     fi
     run_bootstrap() {
       if [ "${#diagnostics_args[@]}" -gt 0 ]; then
         printf '%s\n' "$diagnostics_token" | "${bootstrap[@]}" "${diagnostics_args[@]}" "$@"
       else
         "${bootstrap[@]}" "$@"
       fi
     }
     run_bootstrap --check-diagnostics
     if [ -e "$diagnostics_path" ] || [ -L "$diagnostics_path" ]; then
       units+=("$diagnostics_unit")
     fi
     for unit in "${app_units[@]}"; do
       dropin="/etc/systemd/system/$unit.d/diagnostics.conf"
       if cmp -s -- "$dropin" <(printf '%s\n' '[Service]' 'Environment=PYTHONPATH=/usr/local/lib/quantum-diagnostics'); then
         diagnostics_paths+=("$dropin")
       fi
     done
     check_ota_idle() {
       /usr/bin/python3 -B -c '
   import json
   from pathlib import Path

   status = Path("/var/lib/clawbox-ota/status.json")
   phase = json.loads(status.read_text(encoding="utf-8"))["phase"] if status.exists() else "idle"
   if phase not in {"idle", "succeeded", "failed", "rolled_back", "interrupted"}:
       raise SystemExit("OTA status requires attention: " + repr(phase))
   '
     }
     if [ "$ota_count" -eq 0 ]; then
       for unit in "${ota_units[@]}"; do
         test "$(systemctl show -p LoadState --value "$unit")" = not-found ||
           { printf 'Unexpected OTA unit: %s\n' "$unit" >&2; exit 1; }
       done
     else
       if [ "$ota_count" -ne "${#ota_paths[@]}" ] ||
         [ ! -f /opt/clawbox-ota/control/service.py ] ||
         [ ! -d /opt/clawbox-ota/current/network ] ||
         [ ! -d /opt/clawbox-ota/current/gateway ] ||
         [ "$(readlink /opt/clawbox-network)" != /opt/clawbox-ota/current/network ] ||
         [ "$(readlink /opt/quantum-harness)" != /opt/clawbox-ota/current/gateway ] ||
         [ ! -f /etc/clawbox-ota/feed.json ] || [ ! -f /etc/clawbox-ota/release-key.pem ]; then
         printf '%s\n' 'Partial or unrecognized OTA installation.' >&2
         exit 1
       fi
       systemctl is-active --quiet "${ota_units[1]}"
       test "$(systemctl is-enabled "${ota_units[1]}")" = enabled
       units+=("${ota_units[@]}")
       check_ota_idle
     fi

     keys=/root/.ssh/authorized_keys
     test ! -L "$keys"
     if [ -e "$keys" ]; then
       test -f "$keys"
     fi
     backup=$(mktemp -d /root/clawbox-pre-ota.XXXXXX)
     printf '%s\n' /opt/clawbox-network /opt/quantum-harness \
       /var/lib/clawbox-network /var/lib/quantum-harness \
       /etc/systemd/system/clawbox-network.service \
       /etc/systemd/system/quantum-model-gateway.service \
       /etc/avahi/services/clawbox.service "${ota_paths[@]}" "${diagnostics_paths[@]}" > "$backup/paths"
     for unit in "${units[@]}"; do
       test "$(systemctl show -p FragmentPath --value "$unit")" = "/etc/systemd/system/$unit"
       enabled=$(systemctl show -p UnitFileState --value "$unit")
       active=$(systemctl show -p ActiveState --value "$unit")
       case "$enabled/$active" in
         enabled/active|enabled/inactive|disabled/active|disabled/inactive) ;;
         *) printf 'Unsupported unit state for %s: %s/%s\n' "$unit" "$enabled" "$active" >&2; exit 1 ;;
       esac
       printf '%s %s %s\n' "$unit" "$enabled" "$active"
     done > "$backup/units"
     printf 'Migration backup: %s\n' "$backup"

     if [ "$ota_count" -ne 0 ]; then
       systemctl stop "${ota_units[0]}"
       check_ota_idle
     fi
     systemctl stop "${app_units[@]}"
     if [ -e "$diagnostics_path" ] || [ -L "$diagnostics_path" ]; then
       systemctl stop "$diagnostics_unit"
     fi
     if [ "$ota_count" -ne 0 ]; then
       systemctl stop "${ota_units[1]}"
     fi
     systemctl disable "${units[@]}"
     while IFS= read -r path; do
       if [ -e "$path" ] || [ -L "$path" ]; then
         mkdir -p "$backup/old$(dirname "$path")"
         mv -T -- "$path" "$backup/old$path"
       fi
     done < "$backup/paths"

     if [ -f "$keys" ]; then
       cp -p -- "$keys" "$backup/authorized_keys.copy"
       mv -T -- "$backup/authorized_keys.copy" "$backup/authorized_keys"
       tmp_keys=$(mktemp /root/.ssh/authorized_keys.ota.XXXXXX)
       trap 'rm -f -- "$tmp_keys"' EXIT
       awk '!(/command="\/bin\/false"/ && /no-pty/ && / ssh-ed25519 [A-Za-z0-9+\/=]+ clawbox-reverse-tunnel$/)' \
         "$keys" > "$tmp_keys"
       mv -T -- "$tmp_keys" "$keys"
     else
       touch "$backup/no-authorized-keys"
     fi

     touch "$backup/bootstrap-started"
     run_bootstrap
     test "$(readlink /opt/clawbox-ota/current)" = "releases/$release_version"
     for unit in "${app_units[@]}" "$diagnostics_unit" "${ota_units[@]}"; do
       systemctl is-active "$unit"
     done
     systemctl is-enabled clawbox-ota-recover.service
     systemctl is-enabled quantum-diagnostics.service
     journalctl -u clawbox-network.service -u quantum-model-gateway.service \
       -u quantum-diagnostics.service -u clawbox-ota.service -u clawbox-ota-recover.service -b --no-pager -n 100
   )
   ```

3. **Install the matching Windows release and validate.** Back up Windows app data and workspaces. Download the official `.exe` supplied by release or operations staff and double-click it. Close Quantum Harness Next before installing over an existing installation with the same installer identity. The older WPF app uses a separate identity and its data does not migrate automatically. Pair the PCs again, confirm that the desktop and box show the same release, and test model discovery and a streaming chat. Keep the backup until these checks pass. [Windows installation and upgrade notes](../development/harness-next.md)

### Restore the previous installation after a failed deployment

Run on the box's local console in administrator Bash. Set `backup` to the exact path printed during redeployment. If bootstrap started, the commands move the new installation into the backup directory for diagnosis. They restore the previous files, SSH authorizations, and recorded unit states. An OTA-equipped box gets its old updater and recovery unit back. Run the block once. If it fails partway, keep the backup and recover from the disk image or inspect the saved files before retrying.

```bash
(
  set -e
  umask 077
  backup='<redeployment-backup-directory>'
  test -s "$backup/paths"
  test -s "$backup/units"
  if [ -f "$backup/bootstrap-started" ]; then
    for unit in clawbox-ota.service clawbox-network.service quantum-model-gateway.service quantum-diagnostics.service clawbox-ota-recover.service; do
      if [ -f "/etc/systemd/system/$unit" ]; then
        systemctl disable --now "$unit"
      fi
    done
    while IFS= read -r path; do
      if [ -e "$path" ] || [ -L "$path" ]; then
        mkdir -p "$backup/ota$(dirname "$path")"
        mv -T -- "$path" "$backup/ota$path"
      fi
    done < "$backup/paths"
  fi

  while IFS= read -r path; do
    if [ -e "$backup/old$path" ] || [ -L "$backup/old$path" ]; then
      test ! -e "$path" && test ! -L "$path" || exit 1
      mkdir -p "$(dirname "$path")"
      mv -T -- "$backup/old$path" "$path"
    fi
  done < "$backup/paths"
  keys=/root/.ssh/authorized_keys
  if [ -f "$backup/authorized_keys" ] || [ -f "$backup/no-authorized-keys" ]; then
    if [ -e "$keys" ] || [ -L "$keys" ]; then
      mv -T -- "$keys" "$backup/ota-authorized_keys"
    fi
    if [ -f "$backup/authorized_keys" ]; then
      cp -p -- "$backup/authorized_keys" "$keys"
    fi
  fi

  systemctl daemon-reload
  systemctl reload-or-restart avahi-daemon.service
  restart=()
  while read -r unit enabled active; do
    if [ "$enabled" = enabled ]; then
      systemctl enable "$unit"
    fi
    if [ "$active" = active ]; then
      restart+=("$unit")
    fi
  done < "$backup/units"
  if [ "${#restart[@]}" -gt 0 ]; then
    systemctl start "${restart[@]}"
  fi
  while read -r unit enabled active; do
    test "$(systemctl show -p UnitFileState --value "$unit")" = "$enabled"
    test "$(systemctl show -p ActiveState --value "$unit")" = "$active"
  done < "$backup/units"
)
```

For a clean-image cutover, restore or flash a supported RK3568 image and follow [the fresh installation procedure in phase 2A](#phase-2a-install-on-a-fresh-pc-and-box). Keep the old disk image until the new setup is verified.

## Phase 3: In-app OTA updates and troubleshooting

An in-app update begins from a paired PC with a live connection to the box. When both devices need an update, Windows downloads and verifies its installer first. The box then stages and installs its bundle, checks its services, and rolls back if activation fails. Windows installs only after the box reports success and is healthy on the target release. If either device is ahead of the update feed, the app stops and shows the installed and offered release IDs.

Other paired PCs may temporarily lose access because normal use requires matching releases. If a PC cannot connect and read the box version, ask the operator for the official download link matching the box’s current release. Download the installer and double-click it to install. For rollback and operator recovery, see the [pilot qualification and failure checks](#qualify-the-pilot-and-inspect-failures) and [OTA policy](README.md).

### Qualify the pilot and inspect failures

- Verify the initial Windows installer against its signed manifest, install it on two PCs, and pair both with the box. Publish a newer pilot and test Windows-only, box-only, and coordinated updates.
- Verify BLE discovery and pairing, Wi-Fi setup, model discovery, and streaming. Check temporary loss of access on the second PC and reconnect during activation.
- Test differential downloads with a cached installer and HTTP byte ranges, plus the full-installer fallback. Confirm that a feed behind either installed release offers no update. Test rollback after a failed start or power interruption.

If activation fails, inspect the recorded status and both application services. A failed rollback requires operator recovery before another OTA starts. Debian images, kernels, and drivers follow separate maintenance procedures.

After triggering the update in the desktop application, run these commands in the box’s Linux shell. The status file shows the latest update result. The journal shows update, startup, and recovery messages.

```sh
# Read the stored update result to see the target version and latest phase.
sudo cat /var/lib/clawbox-ota/status.json
# Read the updater and service logs from this boot to diagnose activation or rollback failures.
sudo journalctl -u clawbox-ota.service -u clawbox-network.service -u quantum-model-gateway.service -b --no-pager -n 100
```

## Appendix A: Publish from the CNB web UI

CNB supports repository-defined buttons. [`.cnb/web_trigger.yml`](../../.cnb/web_trigger.yml) defines **Publish OTA pilot** and **Promote OTA to stable** on the private source repository's `main` branch. The buttons ask for the release version as `OTA_VERSION`. [`.cnb.yml`](../../.cnb.yml) defines the jobs triggered by the buttons. They call the same `scripts/release/Invoke-OtaRelease.ps1` with `-Channel Pilot` and `-Channel Stable`, respectively. A code push does not trigger either job. [CNB manual pipeline triggers](https://docs.cnb.build/en/build/web-trigger.html)

The `clawbox-ota-windows` tag in `.cnb.yml` selects a Windows runner. A runner is a program installed on a Windows computer or virtual machine that receives CNB jobs and starts PowerShell. The browser submits the job, and the runner assigned by CNB executes the script. [CNB trigger rules](https://docs.cnb.build/en/build/trigger-rule.html)

To enable web publishing, provision a Windows runner with that tag and the same tools required for manual publishing. Supply `QUANTUM_CNB_RELEASE_TOKEN` and `QUANTUM_OTA_SIGNING_KEY_PATH` through the protected job environment. The token needs Release read/write access to the public release repository, and the path must point to a private PEM outside the checkout that the job can read. For custom feeds, also supply the corresponding environment variables and tools. The two YAML files provide no credential values and cannot confirm whether an eligible runner is available.

1. On the `main` branch details page in the private source repository, click **Publish OTA pilot** and enter the new version.
2. Follow the main guide to [qualify the pilot release](#4-qualify-the-pilot-release).
3. Click **Promote OTA to stable**, enter the same version, and [verify the stable feed](#41-verify-the-update-feed-manifest-and-public-attachments).

## Appendix B: Switch the update feed on an installed box

Choose either method. Use the quick switch if you know the feed URL. Use the verified switch to check the destination manifest and save a copy of the current configuration.

### Quick switch

Close Quantum Harness on all paired PCs and wait for any OTA update to finish. Then edit `/etc/clawbox-ota/feed.json` on the box with administrator privileges. To switch to the default CNB pilot feed, save these contents. To switch back to stable, use `stable` for the feed ID and `ota-stable` in the URL.

```json
{
  "channel": "pilot",
  "url": "https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-pilot/manifest.json",
  "state_schema": 1
}
```

Then restart the updater and confirm it is active. In the desktop app, select **Check updates** to confirm it can read the selected feed.

```bash
sudo systemctl restart clawbox-ota.service
systemctl is-active clawbox-ota.service
```

### Switch with verification and backup

Close Quantum Harness on all paired PCs and wait for any OTA update to finish. At the box’s local console, run `sudo bash` to open an administrator shell. Set `channel` to `pilot` or `stable` below. For a custom feed, set `feed` to the HTTPS manifest URL that the matching Windows installer uses for the selected update feed.

The block verifies the destination manifest with the box’s existing OTA key, backs up the current configuration, and restarts the updater. Save the printed backup path. Open the matching desktop release and select **Check updates** to verify the selected feed.

```bash
(
  set -e
  channel='<pilot-or-stable>'
  case "$channel" in
    pilot|stable) ;;
    *) printf '%s\n' 'Set channel to pilot or stable.' >&2; exit 1 ;;
  esac
  feed="https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-$channel/manifest.json"

  /usr/bin/python3 -B - "$channel" "$feed" <<'PY'
import json
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, "/opt/clawbox-ota/control")
from release import MAX_MANIFEST, fetch, read_manifest
from updater import CONFIG, Updater, write_json

channel, url = sys.argv[1:]
updater = Updater()
with fetch(url) as response:
    manifest = read_manifest(response.read(MAX_MANIFEST + 1), updater.key)

phase = updater.status()["phase"]
if phase not in {"idle", "succeeded", "failed", "rolled_back", "interrupted"}:
    raise SystemExit("OTA status requires attention: " + repr(phase))

config_path = CONFIG / "feed.json"
config = json.loads(config_path.read_text(encoding="utf-8"))
with tempfile.NamedTemporaryFile(prefix="feed.json.backup.", dir=CONFIG, delete=False) as saved:
    backup = Path(saved.name)
shutil.copyfile(config_path, backup)
print(f"Feed configuration backup: {backup}", flush=True)
config.update(channel=channel, url=url)
write_json(config_path, config)
print(f"Verified {channel} manifest for release {manifest['release']}")
PY

  systemctl restart clawbox-ota.service
  systemctl is-active clawbox-ota.service
)
```

To restore the previous feed, wait for any OTA update to finish, then replace the placeholder with the printed backup path and run this block in administrator Bash.

```bash
(
  set -e
  backup='<feed-config-backup-path>'
  test -f "$backup"
  mv -T -- "$backup" /etc/clawbox-ota/feed.json
  systemctl restart clawbox-ota.service
  systemctl is-active clawbox-ota.service
)
```
