# ClawBox OTA upgrade guide

One release ID identifies the Windows Quantum Harness installer and the matching application bundle for the RK3568 box. This guide covers publishing a release, installing it for the first time, and bringing an older installation onto OTA.

The repository contains the publishing and update tools. A signed pilot on the intended HTTPS feeds and physical RK3568 hardware is still required before stable promotion.

## From source code to the OTA feed

There are **seven steps** from the private source repository to the public stable feed. The CNB pilot job performs steps 2–5. Steps 1 and 6 are operator work, and the stable promotion job performs step 7.

| Step | What happens |
| --- | --- |
| 1. Prepare the release | Select the source revision on private CNB `main`. Run repository verification. Choose a new three-part release ID, the next pilot sequence, and an expiry in UTC. Configure the protected Windows runner, the OTA signing key, and HTTPS feed URLs before the first build. |
| 2. Build both packages | Build the Windows x64 NSIS installer and its blockmap, generate Windows update metadata, and package the two box application services from the same source revision. |
| 3. Sign and verify | Sign the pilot manifest with the OTA key. The manifest records the release, channel, sequence, expiry, hardware and state schema, and each package’s URL, size, and SHA-256 digest. |
| 4. Upload versioned assets | Upload the four versioned attachments to the separate public CNB release repository. Download and hash the public attachments to confirm they match the manifest. |
| 5. Publish the pilot feed | Upload the signed pilot manifest to the pilot feed after the attachments are available. Read it back to confirm publication. |
| 6. Qualify the pilot | Verify anonymous downloads from Windows and the box. Test installation and updates on real hardware with two signed releases. |
| 7. Promote to stable | Publish a new signed stable manifest with its own sequence and expiry. It points to the exact assets tested on pilot. Verify the stable feed after publication. |

The publishing script initializes the pinned upstream submodule when building the release. The source repository stays private, and devices retrieve the public feed and attachments over HTTPS without a CNB token.

### Published files

| File | Location and purpose |
| --- | --- |
| Windows `.exe` | Versioned release tag such as `v1.5.0`. Run it for the initial Windows installation or manual recovery. |
| Matching `.exe.blockmap` | Same versioned tag. Electron uses it for differential downloads when it has a usable installer cache. |
| `latest.yml` | Same versioned tag. Contains Electron’s Windows update metadata for that release. Both channels can reference the same file. |
| `ClawBox-1.5.0-rk3568.tar.gz` | Same versioned tag. Contains the `clawbox-network` and `quantum-model-gateway` application code. The signed manifest records the bundle digest. |
| `manifest.json` | One signed file at each channel’s feed URL. Each points to the corresponding immutable versioned attachments. |

The default feed URLs are:

- Pilot — [ota-pilot/manifest.json](https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-pilot/manifest.json)
- Stable — [ota-stable/manifest.json](https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-stable/manifest.json)

If CNB’s channel URLs fail qualification, the channel manifests can use Tencent COS HTTPS. The versioned packages stay on CNB. Configure both feed URLs before packaging Windows or provisioning boxes.

### Configure the release runner

Use a dedicated Windows CNB runner tagged `clawbox-ota-windows` for the protected `main` branch. Install PowerShell 7.4+, Git, the .NET SDK specified by the repository, Python 3.11+ with the board and branding dependencies, and the upstream Windows packaging prerequisites. Use one runner and serialize trial publication and stable promotion.

Create the public CNB repository `quantum.intelligence/claw-box-releases` with a `main` branch containing only public material. Give the runner’s `QUANTUM_CNB_RELEASE_TOKEN` release read/write access scoped to that repository. Keep the source repository private.

For first-time setup, run these commands in PowerShell on the protected runner with OpenSSL installed. Replace the paths with files in a secure directory outside the checkout. The first command that invokes OpenSSL generates the Ed25519 private key. The second exports its public key.

```powershell
# Point the release job to the private key on the protected runner.
$env:QUANTUM_OTA_SIGNING_KEY_PATH = 'C:/secure/<ota-private-key>.pem'
# Choose where to write the public PEM for device provisioning.
$publicKeyPath = 'C:/secure/<ota-public-key>.pem'
# Stop if the path already holds a key used by existing devices.
if (Test-Path -LiteralPath $env:QUANTUM_OTA_SIGNING_KEY_PATH) { throw 'A signing key already exists at this path' }
# Generate the Ed25519 private key used to sign release manifests.
openssl genpkey -algorithm ED25519 -out $env:QUANTUM_OTA_SIGNING_KEY_PATH
# Stop on generation failure so the export uses a valid private key.
if ($LASTEXITCODE -ne 0) { throw 'Could not generate the OTA signing key' }
# Export the public key for signature verification on devices.
openssl pkey -in $env:QUANTUM_OTA_SIGNING_KEY_PATH -pubout -out $publicKeyPath
# Stop if the public PEM could not be exported for provisioning.
if ($LASTEXITCODE -ne 0) { throw 'Could not export the OTA public key' }
```

Keep the private PEM on the protected runner. Transfer the public PEM to factory provisioning through a trusted process. The OTA key signs the manifest that covers the installer’s size and SHA-256 digest. The Windows installer is unsigned.

Before provisioning devices, verify anonymous reads and manifest replacement at both feed URLs. If using Tencent COS, configure the runner’s `coscmd` for the feed bucket and set `QUANTUM_OTA_PILOT_FEED` and `QUANTUM_OTA_STABLE_FEED` to its public HTTPS `pilot/manifest.json` and `stable/manifest.json` URLs before building the first installer. Windows chooses the embedded URL according to the paired box’s channel.

### Prepare the source revision

Run in PowerShell 7.4+ from the repository root on Windows. Continue after the verification command succeeds.

```powershell
# Run the repository build and test checks before publishing.
pwsh -NoProfile -File scripts/ci/Verify.ps1
# Stop this step if verification fails.
if ($LASTEXITCODE -ne 0) { throw 'Repository verification failed' }
```

### Upload and promote

On the private CNB repository’s `main` branch, use **Publish OTA pilot** with the release version, pilot sequence, and UTC expiry. The equivalent command below runs the same job from the repository root on the protected Windows runner. Use the [runner setup above](#configure-the-release-runner). Replace the private-key path and use the scoped publishing token from protected configuration. Use a new three-part version, a sequence greater than the previous pilot sequence, and a future UTC expiry in `YYYY-MM-DDTHH:mm:ssZ` form.

```powershell
# Tell the publisher which private key to use for the manifest.
$env:QUANTUM_OTA_SIGNING_KEY_PATH = 'C:/secure/<ota-private-key>.pem'
# Reuse the runner’s token if it is already configured.
if (-not $env:QUANTUM_CNB_RELEASE_TOKEN) {
    # Read a publishing token without displaying it on screen.
    $env:QUANTUM_CNB_RELEASE_TOKEN = Read-Host 'CNB release token' -MaskInput
}
# Assign the three-part version shared by the Windows and box packages.
$releaseVersion = '<release-version>'
# Set the next pilot sequence so clients can reject older manifests.
$pilotSequence = [long]'<pilot-sequence>'
# Set the UTC time after which devices reject this manifest.
$pilotExpiry = '<pilot-expiry-utc>'
# Build and verify the release, then publish the artifacts before the pilot manifest.
./scripts/release/Invoke-OtaRelease.ps1 -Channel Pilot -Version $releaseVersion -Sequence $pilotSequence -Expires $pilotExpiry
```

The job prints its output directory under `artifacts/releases/ota/`. It publishes the four versioned files before the manifest. If publication is interrupted, run the following on the same runner with the original signed manifest and adjacent files. Use the same runner setup and release version. Retain the signed release manifest for manual verification after the channel advances. Use format-2 manifests for initial provisioning, publication, and retries.

```powershell
# Resume with the original signed manifest and files to keep the published bytes identical.
./scripts/release/Invoke-OtaRelease.ps1 -Channel Pilot -Version $releaseVersion -ResumePilotManifest 'C:/<release-output>/pilot-manifest.json'
```

After the pilot passes on real hardware, use **Promote OTA to stable** on CNB, or run the following from the same protected runner. Use the qualified release version, the next sequence for the stable channel, and a future UTC expiry. Then verify the stable feed.

```powershell
# Set the next sequence for the stable channel.
$stableSequence = [long]'<stable-sequence>'
# Set the UTC expiry for the stable manifest.
$stableExpiry = '<stable-expiry-utc>'
# Verify the tested artifacts and publish a stable manifest pointing to them.
./scripts/release/Invoke-OtaRelease.ps1 -Channel Stable -Version $releaseVersion -Sequence $stableSequence -Expires $stableExpiry
```

### Verify the feed

The [example manifest](README.md#example-manifest) shows the four SHA-256 digests and one OTA signature. Run from the repository root with Python and `cryptography` available. Obtain the public PEM through a separate trusted channel. Set the version and sequence to the values recorded by the release operator. The command needs no CNB token and prints four `Verified` lines for the current Windows and RK3568 release.

On Windows, use PowerShell. For stable, set the stable URL, channel, and sequence.

```powershell
# Select the public feed to ask for the signed manifest.
$feed = 'https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-pilot/manifest.json'
# Record the independently obtained public key and the expected channel, version, and sequence.
$verify = @{
    key = 'C:/<trusted-path>/clawbox-release-key.pem'
    channel = 'pilot'
    version = '<release-version>'
    sequence = '<pilot-sequence>'
}
# Build the reusable argument list for feed and local installer verification.
$verifyArgs = @('--key', $verify.key, '--channel', $verify.channel, '--version', $verify.version, '--sequence', $verify.sequence)
# Verify the manifest signature and compare every public artifact with its signed size and hash.
python -B scripts/release/verify-ota-release.py --feed $feed @verifyArgs
# Stop if any manifest or download check fails.
if ($LASTEXITCODE -ne 0) { throw 'OTA verification failed' }
```

On the box, use a Linux shell. Replace the channel, feed URL, and sequence when verifying stable. Keep these shell variables for provisioning.

```sh
# Select the public feed to verify.
feed='https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-pilot/manifest.json'
# Set the channel the signed manifest must identify.
channel='pilot'
# Set the release version supplied by the operator.
release_version='<release-version>'
# Set the expected sequence to catch an older or unexpected feed entry.
sequence='<pilot-sequence>'
# Point to the trusted public PEM obtained separately from the release.
public_key='/path/to/clawbox-release-key.pem'
# Verify the signed manifest and its public artifacts from the box.
python3 -B scripts/release/verify-ota-release.py --feed "$feed" \
  --key "$public_key" --channel "$channel" --version "$release_version" --sequence "$sequence"
```

To verify a saved manifest and its public attachments, use `--manifest <path-to-manifest.json>` in place of `--feed`. Then follow the [pilot qualification checklist](#qualify-the-pilot-and-inspect-failures).

### Verify a Windows installer before manual installation

Release or operations staff verify the Windows installer against the signed manifest before sharing its download link. This applies to first-time installation, legacy migration, and manual recovery. In-app OTA performs verification automatically.

In PowerShell from the source checkout, reuse `$feed` and `$verifyArgs` from the feed verification section. For a stable installation, set them to the stable manifest URL, channel, version, and sequence before running the commands. Use the exact installer filename from the versioned release attachment. For recovery after the channel advances, skip the manifest download and set `$manifestPath` to the matching, unexpired signed manifest retained by the operator. The command selects `windows-x64/installer`. Once it prints `Verified windows-x64/installer`, share the official download link for that version.

```powershell
# Create an isolated temporary folder for this installation’s downloads.
$stageDir = New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ('clawbox-ota-' + [guid]::NewGuid()))
# Choose where to save the manifest used to verify the installer.
$manifestPath = Join-Path $stageDir.FullName 'manifest.json'
# Set the local destination using the exact release attachment name.
$installer = Join-Path $stageDir.FullName '<versioned-installer-filename>.exe'
# Set the HTTPS URL for the versioned installer attachment.
$installerUrl = 'https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/v<release-version>/<versioned-installer-filename>.exe'
# Download the manifest, allowing only HTTPS even after redirects.
curl.exe --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --output $manifestPath $feed
# Stop if the manifest download failed so verification has a complete file.
if ($LASTEXITCODE -ne 0) { throw 'Could not download the release manifest' }
# Download the Windows installer over HTTPS for local verification.
curl.exe --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --output $installer $installerUrl
# Stop if the installer download failed.
if ($LASTEXITCODE -ne 0) { throw 'Could not download the Windows installer' }
# Verify the manifest signature and compare the local installer with its signed size and hash.
python -B scripts/release/verify-ota-release.py --manifest $manifestPath --installer $installer @verifyArgs
# Stop if verification fails so users only receive verified installers.
if ($LASTEXITCODE -ne 0) { throw 'OTA installer verification failed' }
```

## Install on a fresh PC and box

1. **Prepare the stable release for installation.** Use the same release on the new PC and box after it passes pilot qualification and is published to the stable channel. Get the release version and stable sequence from the release operator, obtain the trusted OTA public key separately, and get the private model gateway configuration from the box operator. If the stable feed uses object storage, replace the CNB URL below with the deployed stable HTTPS manifest URL. For a pilot box, use the corresponding pilot feed URL, channel, release version, and sequence.

   On the box, set the parameters in a Linux shell and use the same terminal for step 2.

   ```sh
   # Set the stable manifest URL for initial installation and future box updates.
   feed='https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-stable/manifest.json'
   # Configure the box for stable and require the manifest to declare that channel.
   channel='stable'
   # Set the expected release and stable sequence to check against the manifest.
   release_version='<release-version>'
   sequence='<stable-sequence>'
   # Point to the independently obtained public key to verify the manifest signature.
   public_key='/path/to/clawbox-release-key.pem'
   ```

2. **Provision the box once.** Start with a clean supported RK3568 image and a correct clock. The image needs the RK3568 drivers, Python with D-Bus, GLib and cryptography, OpenSSH with loopback forwarding, NetworkManager, BlueZ, and Avahi. From the box’s source checkout, reuse the Linux variables set in step 1. Use the private gateway configuration prepared by the operator. The bootstrap verifies the downloaded bundle against the signed manifest and starts both services. The status command should print `active` twice.

   ```sh
   # Stop on an error so a failed download or check blocks provisioning.
   set -e
   # Create a temporary directory for the manifest and box bundle.
   board_stage=$(mktemp -d)
   # Build the bundle filename for the chosen release.
   bundle="ClawBox-$release_version-rk3568.tar.gz"
   # Point to the public attachment directory for that exact version.
   artifact_base="https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/v$release_version"
   # Point to the operator’s private model gateway configuration.
   gateway_config='/path/to/private-model-gateway.json'
   # Save the channel manifest locally over HTTPS so it can be verified before use.
   curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
     --output "$board_stage/manifest.json" "$feed"
   # Download the matching RK3568 bundle into the same directory.
   curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
     --output "$board_stage/$bundle" "$artifact_base/$bundle"
   # Verify the target release and compare the local bundle with the signed size and digest.
   python3 -B scripts/release/verify-ota-release.py --manifest "$board_stage/manifest.json" \
     --key "$public_key" --channel "$channel" --version "$release_version" --sequence "$sequence" \
     --bundle "$board_stage/$bundle"
   # Install the verified bundle as root and configure the feed, trust key, and gateway.
   sudo python3 -B scripts/board/bootstrap-ota.py --channel "$channel" --feed "$feed" \
     --manifest "$board_stage/manifest.json" --bundle "$board_stage/$bundle" \
     --key "$public_key" --gateway-config "$gateway_config"
   # Confirm the networking and pairing service is active.
   systemctl is-active clawbox-network.service
   # Confirm the model gateway service is active.
   systemctl is-active quantum-model-gateway.service
   # Read recent service logs from this boot to check for startup errors.
   sudo journalctl -u clawbox-network.service -u quantum-model-gateway.service -b --no-pager -n 80
   ```

3. **Install on Windows.** Open the official download link shared by release or operations staff. Download the Windows `.exe` that matches the box release and double-click it to install.
4. **Connect the box and use OTA.** After installation, open **More → Connect box** in Quantum Harness. Pair over Ethernet or Bluetooth, complete Wi-Fi setup if needed, then check model discovery and a streaming chat. For later updates, open **More → Connect box → Application updates**, select **Check for updates**, and then **Install update** if an eligible release is offered. Keep the desktop open to follow progress.

## Redeploy on existing devices

### Deploy the new version

Use the box's local console and a source checkout that matches the OTA release. The commands below are for the legacy installation with both application services enabled and running. They keep the OS, SSH host keys, and NetworkManager Wi-Fi profiles. Take a restorable disk image before starting. Use a clean image if the OS lacks the required drivers or dependencies. This procedure has yet to be tested on a physical box.

1. **Prepare and verify the signed release.** From a repository checkout outside the legacy application directories, enter an administrator Bash shell with `sudo bash`. Fill in the stable version and sequence provided by the release operator. Keep the trusted public key outside the old application directories. The commands copy the existing gateway configuration to a private staging directory. Change `gateway_config` if operations staff supplied a replacement. Run the next two blocks in the same shell. Continue only after each succeeds.

   ```bash
   # Set the stable feed URL, expected version and sequence, and local inputs.
   feed='https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-stable/manifest.json'
   release_version='<release-version>'
   sequence='<stable-sequence>'
   public_key='/path/to/clawbox-release-key.pem'
   gateway_config='/var/lib/quantum-harness/model-gateway.json'
   # Derive the versioned bundle filename and download URL.
   bundle="ClawBox-$release_version-rk3568.tar.gz"
   artifact_base="https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/v$release_version"
   # Create a private staging directory for the downloaded files.
   stage=$(mktemp -d /root/clawbox-ota-stage.XXXXXX)
   (
     # Stop the preparation block if any check or download fails.
     set -e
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
     # Download the stable manifest and versioned bundle over HTTPS.
     curl -fsSL --proto '=https' --proto-redir '=https' -o "$stage/manifest.json" "$feed"
     curl -fsSL --proto '=https' --proto-redir '=https' -o "$stage/$bundle" "$artifact_base/$bundle"
     # Verify the signed manifest and compare the local bundle with it.
     /usr/bin/python3 -B scripts/release/verify-ota-release.py --manifest "$stage/manifest.json" \
       --key "$public_key" --channel stable --version "$release_version" \
       --sequence "$sequence" --bundle "$stage/$bundle"
   )
   ```

2. **Back up the legacy installation and run OTA bootstrap.** Save the printed backup path. If any command fails after the backup path is printed, use the rollback block below. The script preserves administrator SSH keys and removes legacy ClawBox pairing entries from the live file so PCs can pair again.

   ```bash
   (
     # Stop on errors and restrict access to backup files.
     set -e
     umask 077
     # Confirm both legacy units are enabled and running and that OTA has not been provisioned.
     for unit in clawbox-network.service quantum-model-gateway.service; do
       test "$(systemctl is-enabled "$unit")" = enabled
       systemctl is-active --quiet "$unit"
     done
     for path in /opt/clawbox-ota /etc/clawbox-ota /var/lib/clawbox-ota \
       /etc/systemd/system/clawbox-ota.service /etc/systemd/system/clawbox-ota-recover.service; do
       test ! -e "$path" && test ! -L "$path" || exit 1
     done
     # Create a private backup and record which paths belong to the legacy installation.
     backup=$(mktemp -d /root/clawbox-pre-ota.XXXXXX)
     printf '%s\n' /opt/clawbox-network /opt/quantum-harness \
       /var/lib/clawbox-network /var/lib/quantum-harness \
       /etc/systemd/system/clawbox-network.service \
       /etc/systemd/system/quantum-model-gateway.service \
       /etc/avahi/services/clawbox.service > "$backup/legacy-paths"
     printf 'Migration backup: %s\n' "$backup"
     # Stop and disable the old services before moving their files.
     systemctl disable --now clawbox-network.service quantum-model-gateway.service
     while IFS= read -r path; do
       if [ -e "$path" ] || [ -L "$path" ]; then
         mkdir -p "$backup/old$(dirname "$path")"
         mv -- "$path" "$backup/old$path"
       fi
     done < "$backup/legacy-paths"
     # Back up authorized_keys and keep entries other than ClawBox's restricted pairing keys.
     keys=/root/.ssh/authorized_keys
     if [ -e "$keys" ] || [ -L "$keys" ]; then
       test -f "$keys" && test ! -L "$keys" || exit 1
       cp -p -- "$keys" "$backup/authorized_keys"
       tmp_keys=$(mktemp /root/.ssh/authorized_keys.ota.XXXXXX)
       awk '!(/command="\/bin\/false"/ && /no-pty/ && / ssh-ed25519 [A-Za-z0-9+\/=]+ clawbox-reverse-tunnel$/)' \
         "$keys" > "$tmp_keys"
       mv -- "$tmp_keys" "$keys"
     else
       touch "$backup/no-authorized-keys"
     fi
     # Mark the point after which any new files belong to the OTA installation.
     touch "$backup/bootstrap-started"
     # Install the verified release, OTA services, feed configuration, and public key.
     /usr/bin/python3 -B scripts/board/bootstrap-ota.py --channel stable --feed "$feed" \
       --manifest "$stage/manifest.json" --bundle "$stage/$bundle" \
       --key "$public_key" --gateway-config "$stage/model-gateway.json"
     # Confirm that the applications and on-demand updater are running.
     systemctl is-active clawbox-network.service quantum-model-gateway.service clawbox-ota.service
     # Inspect startup logs before pairing PCs again.
     journalctl -u clawbox-network.service -u quantum-model-gateway.service -u clawbox-ota.service -b --no-pager -n 100
   )
   ```

3. **Install the matching Windows release and validate.** Back up Windows app data and workspaces. Download the official `.exe` supplied by release or operations staff and double-click it. Close Quantum Harness Next before installing over an existing installation with the same installer identity. The older WPF app uses a separate identity and its data does not migrate automatically. Pair the PCs again, confirm that the desktop and box show the same release, and test model discovery and a streaming chat. Keep the backup until these checks pass. [Windows installation and upgrade notes](../development/harness-next.md)

### Restore the previous installation after a failed deployment

Run on the box's local console in administrator Bash. Set `backup` to the exact path printed during migration. The commands save the OTA files for diagnosis, restore legacy files and SSH authorizations, and restart the old services. Run the block once. If it fails partway, keep the backup and use the disk image to recover, or inspect the saved files before retrying.

```bash
(
  # Stop on errors so a failed restoration does not start the old services.
  set -eo pipefail
  umask 077
  backup='/root/clawbox-pre-ota.REPLACE_ME'
  # Confirm the chosen backup contains the migration's saved paths.
  test -f "$backup/legacy-paths"
  if [ -f "$backup/bootstrap-started" ]; then
    # Stop the new services and disable boot-time OTA recovery before moving their units.
    for unit in clawbox-ota.service clawbox-ota-recover.service clawbox-network.service quantum-model-gateway.service; do
      if [ -e "/etc/systemd/system/$unit" ]; then
        systemctl disable --now "$unit"
      fi
    done
    # Move the new installation aside while keeping its files and logs available.
    {
      cat "$backup/legacy-paths"
      printf '%s\n' /opt/clawbox-ota /etc/clawbox-ota /var/lib/clawbox-ota \
        /etc/systemd/system/clawbox-ota.service /etc/systemd/system/clawbox-ota-recover.service
    } | while IFS= read -r path; do
      if [ -e "$path" ] || [ -L "$path" ]; then
        mkdir -p "$backup/ota$(dirname "$path")"
        mv -- "$path" "$backup/ota$path"
      fi
    done
  fi
  # Restore the old files that were moved, including after a partial cutover.
  while IFS= read -r path; do
    if [ -e "$backup/old$path" ] || [ -L "$backup/old$path" ]; then
      mkdir -p "$(dirname "$path")"
      mv -- "$backup/old$path" "$path"
    fi
  done < "$backup/legacy-paths"
  # Save the current authorized_keys and reinstate the original file if it existed.
  keys=/root/.ssh/authorized_keys
  if [ -f "$backup/authorized_keys" ] || [ -f "$backup/no-authorized-keys" ]; then
    if [ -e "$keys" ] || [ -L "$keys" ]; then
      mv -- "$keys" "$backup/ota-authorized_keys"
    fi
    if [ -f "$backup/authorized_keys" ]; then
      cp -p -- "$backup/authorized_keys" "$keys"
    fi
  fi
  # Reload systemd and discovery, then restart and check the legacy services.
  systemctl daemon-reload
  systemctl reload-or-restart avahi-daemon.service
  systemctl enable --now clawbox-network.service quantum-model-gateway.service
  systemctl is-active clawbox-network.service quantum-model-gateway.service
)
```

For a clean-image cutover, restore or flash a supported RK3568 image and follow [the fresh installation procedure](#install-on-a-fresh-pc-and-box). Keep the old disk image until the new setup is verified.

## What happens during an update

An in-app update begins from a paired PC with a live connection to the box. When both devices need an update, Windows downloads and verifies its installer first. The box then stages and installs its bundle, checks its services, and rolls back if activation fails. Windows installs only after the box reports success and is healthy on the target release. If either device is ahead of the channel, the app stops and shows the installed and offered release IDs.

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
