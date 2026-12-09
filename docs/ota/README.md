# ClawBox OTA Policy

[简体中文](README.zh-CN.md) · [OTA operations guide](operation-guidence.md)

ClawBox ships one coordinated OTA release with two independently installable packages. The first release covers Quantum Harness on Windows and the `clawbox-network` and `quantum-model-gateway` services on the RK3568 box. Debian images, kernels, and drivers require a separate maintenance and recovery plan.

An **update feed**, also called an **update channel** or **channel**, is the update index a device reads from a fixed HTTPS URL. ClawBox provides pilot and stable update feeds.

Start an in-app update from a connected Windows desktop. The updater brings the box and desktop to the latest signed release on their configured update feed, updating the box first when both need an update. Normal use requires matching release IDs. Other paired PCs may temporarily lose access until they update.

## Current status

The repository contains the OTA updater, factory provisioning, and the publishing script. Release operators can run the script in a local PowerShell terminal or trigger it from the CNB web UI once the job environment is configured. Windows installers are currently unsigned. A signed pilot on the intended CNB feeds and RK3568 hardware is required before stable promotion. [OTA operations guide](operation-guidence.md)

## Contents

- [Getting started](#getting-started)
- [Publishing releases](#publishing-releases)
  - [Release repositories and HTTPS storage](#release-repositories-and-https-storage)
  - [Software signing and verification](#software-signing-and-verification)
- [Installing updates](#installing-updates)
- [Testing and recovery](#testing-and-recovery)
- [TODO](#todo)
- [Appendix on Windows packaging options](#appendix-on-windows-packaging-options)

## Getting started

### Factory provisioning

There are no deployed boxes to migrate. Provision the first boxes with a complete OTA-managed application release, the on-demand updater service, the trusted public verification key, and the configured HTTPS feed. Record the initial release ID and persistent-state schema. Keep SSH identity, pairing records, Wi-Fi settings, and gateway credentials outside versioned code directories. The exact file hash in the older in-place migration applies only to that legacy script. OTA uses bundle hashes to verify downloads and checks supported hardware and state separately. [Legacy box migration script](../../scripts/board/install-quantum-services.py)

Publish the matching Windows installer with the update button and progress view. [Desktop release process](../development/harness-next.md#quantum-品牌安装包)

## Publishing releases

### Release repositories and HTTPS storage

Keep source and build configuration in the private CNB `claw-box` repository. The current publishing script uses the public CNB repository `quantum.intelligence/claw-box-releases` for distribution. Keep its Git contents limited to a public README and release notes so the source archives CNB generates from its tags contain only public material. Upload packages and metadata as CNB Release attachments. The publishing script uses protected publishing and signing credentials. Anyone can download the public attachments, and neither updater needs a CNB token. [CNB release permissions](https://docs.cnb.cool/en/guide/role-permissions.html#release-version)

#### Regular versioned Releases hold the packages

Each software version has a regular Release in the public CNB repository, such as `v1.5.0`. It holds the four software attachments and the signed manifest for that version. The publishing script creates or reuses this Release, uploads the attachments, and verifies them.

| Versioned Release attachment | Purpose |
| --- | --- |
| `QuantumHarness-1.5.0-Setup.exe` | Windows NSIS installer for manual installations and updates. |
| `QuantumHarness-1.5.0-Setup.exe.blockmap` | Block locations and checksums used by the desktop updater to select byte ranges from the installer. |
| `latest.yml` | Windows update metadata for the release. Pilot and stable can reference the same file. |
| RK3568 application bundle | Versioned package for the box's two application services. |
| `manifest.json` | The only signed manifest for the version. Update feeds pointing to that version serve byte-identical copies. |

#### Two fixed update feeds each hold one signed manifest

With default CNB hosting, each update feed uses a special Release with a fixed name. Its signed `manifest.json` identifies the version currently offered and links to the four software attachments in the regular versioned Release. The publishing script reuses the two special Releases and replaces the relevant manifest when the update feed advances.

| Fixed update feed Release | Complete attachment list | Who uses it |
| --- | --- | --- |
| `ota-pilot` | Signed `manifest.json` only | Pilot devices install and validate new versions first. |
| `ota-stable` | Signed `manifest.json` only | Devices in regular use see a new version after pilot qualification. |

When the user selects **Check for updates** in the paired Windows app, it reads the fixed URL for the connected box's update feed. The app can discover the next release without knowing its version number in advance. The two independent indexes let pilot and stable devices see different releases at the same time.

#### Manifest versions and legacy publication fields

Format 3 signs one manifest per release. The manifest has no expiry, and its bytes and attachments stay fixed after publication. A update feed can advance to a higher release. Devices use their installed release and the highest release accepted on their update feed as a floor. Provision new or factory-reset devices with the qualified release. The configured HTTPS URL supplies the current update feed manifest.

Format 2 used `pilotSequence` and `stableSequence` to order reissued manifests for the same software version independently on each update feed. It used `pilotExpiry` and `stableExpiry` to limit the lifetime of a signed manifest, allowing a device to reject an expired manifest even if it had never seen a newer one. All four publishing parameters are retired.

#### Publication order

**Publish the four software attachments and the signed manifest in the regular versioned Release before updating a update feed index.** The download URLs are then available when devices read the new index, and stable promotion can verify the same signed manifest later.

1. **Upload and verify the versioned attachments.** First upload the four software attachments to `v1.5.0`. Confirm they can be downloaded anonymously and match the signed sizes and digests. Then upload the signed `manifest.json` to the same versioned Release and download it from its public URL to verify its contents.
2. **Publish the pilot index.** Publish `manifest.json` to `ota-pilot` so pilot devices can discover `v1.5.0`. Verify installation, updates, and rollback on real devices.
3. **Publish the stable index.** After pilot validation, publish the exact signed `manifest.json` from `v1.5.0` to `ota-stable`. The signature and four attachments stay the same.

Keep published attachments available at their original URLs. If Tencent COS hosts the manifests, retain two fixed update feed URLs and continue publishing attachments in regular versioned CNB Releases. [Publishing commands and feed URLs](operation-guidence.md#phase-1-from-source-code-to-the-ota-feed)

### Software signing and verification

Each new update feed manifest has **four SHA-256 digests and one Ed25519 signature**. The four digests cover the Windows installer, its blockmap, the Windows update metadata (`latest.yml`), and the RK3568 box bundle. Each artifact entry also records its URL and size. The publishing script signs the manifest payload with the OTA private key, covering all four digests. The Windows installer and box bundle have no separate OTA signatures. This count covers the manifest fields. Electron’s SHA-512 metadata checks and the signatures on OTA control requests are separate.

**The signing input** consists of the fixed `clawbox-ota-manifest-v1` prefix, a zero byte, and the original bytes obtained by Base64-decoding `payload`, in that order. Devices verify those bytes directly, without regenerating the JSON.

- **Digest (SHA-256)** checks whether the downloaded file matches the recorded bytes. Anyone can calculate a digest without a key.
- **Signature (Ed25519)** proves that the holder of the OTA private key approved the exact manifest bytes. The desktop and box use the trusted public key to check the signature before relying on the digests.

When a release moves from pilot to stable, the publishing script copies the qualified signed manifest unchanged. Both update feeds serve byte-identical manifests for that release.

#### Example manifest

The published `manifest.json` has exactly these two top-level fields. Both values are Base64 strings. The example uses placeholders for the encoded values.

```json
{
  "payload": "<Base64-encoded manifest payload>",
  "signature": "<Base64-encoded Ed25519 signature>"
}
```

For a Base64 format example, `eyJmb3JtYXQiOjN9` encodes the abbreviated payload `{"format":3}`, and `AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA==` encodes 64 zero bytes. The release script generates the published payload and signature.

Decoding `payload` reveals the JSON structure below. The release, URLs, sizes, and digests are illustrative.

Format 3 uses a flat artifact list. Each entry identifies its intended platform or device with `target` and its purpose with `role`. The pair is unique within a manifest. To add a supported target, add entries with its target name and the roles it needs, then teach its updater to select those entries. Existing targets keep the same fields.

```json
{
  "format": 3,
  "release": "1.5.0",
  "hardware": "rk3568",
  "state_schema": 1,
  "artifacts": [
    {
      "target": "windows-x64",
      "role": "installer",
      "url": "https://example.test/releases/v1.5.0/quantum-harness-1.5.0-win-x64-unsigned.exe",
      "size": 120000000,
      "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    },
    {
      "target": "windows-x64",
      "role": "blockmap",
      "url": "https://example.test/releases/v1.5.0/quantum-harness-1.5.0-win-x64-unsigned.exe.blockmap",
      "size": 42000,
      "sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    },
    {
      "target": "windows-x64",
      "role": "update_metadata",
      "url": "https://example.test/releases/v1.5.0/latest.yml",
      "size": 380,
      "sha256": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc"
    },
    {
      "target": "rk3568",
      "role": "bundle",
      "url": "https://example.test/releases/v1.5.0/ClawBox-1.5.0-rk3568.tar.gz",
      "size": 1250000,
      "sha256": "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"
    }
  ]
}
```

Each OTA control request also carries one signature from the paired PC over a fresh challenge, the operation, and the target release when applicable. The box verifies it with the recorded pairing public key. This signature authorizes the request. The SSH handshake separately authenticates the connection.

In-app updates verify the release automatically. For first-time installation, legacy migration, or manual recovery, release or operations staff [verify the installer](operation-guidence.md#2a1-install-and-pair-the-devices) before sharing the official download link. Users download and double-click the installer. Windows may warn about or block the unsigned installer under local policy.

### Windows differential downloads

Configure Electron's generic provider with `useMultipleRangeRequest: false`. A one-byte request to each of two public CNB Windows release attachments returned `206 Partial Content` after redirects. A request for two ranges against the DeepSeek Harness attachment returned only the first range. The desktop updater can use the old and new blockmaps and its cached installer to fetch changed bytes from the new `.exe`, one range per request. If differential download is unavailable, the updater can download the full installer. [Tested CNB installer](https://cnb.cool/cnskycn/deepseek-harness-desktop/-/releases/download/latest/DeepSeek-Harness-Setup-1.4.5.exe) · [Electron Builder generic provider options](https://www.electron.build/docs/api/builder-util-runtime.interface.genericserveroptions/#usemultiplerangerequest)

Before promoting the pilot, test an update between two ClawBox releases with signed manifests using the intended CNB URLs. Confirm anonymous metadata and package downloads from Windows and the box, verify that the desktop downloads only the changed installer ranges when its cache is present, and verify the full-installer fallback with an empty cache.

The desktop downloads the new blockmap from the URL in the signed manifest and checks its size and SHA-256 digest before handing the bytes to Electron Updater. Electron handles the previous blockmap and requests installer byte ranges directly from storage. If the new blockmap is unavailable, larger than 16 MiB, invalid, or fails verification, Electron falls back to the full installer. The desktop verifies the completed installer on either path.

### Hosting alternatives

| Option | How it fits |
| --- | --- |
| **GitHub Releases** | Keep source on CNB and publish binaries to a separate public GitHub repo if both devices can reliably reach GitHub. Electron has a built-in GitHub provider, and the box updater can fetch release assets over HTTPS. [Electron Builder auto-update](https://www.electron.build/v26/docs/features/auto-update/) · [GitHub release download links](https://docs.github.com/en/repositories/releasing-projects-on-github/linking-to-releases) |
| **CNB Releases** | The selected plan uses public release attachments for anonymous downloads and Electron's generic HTTPS provider. Verify the pilot and stable metadata URLs and unattended downloads from both devices before embedding the feeds in bootstrap builds. [CNB release permissions](https://docs.cnb.cool/en/guide/role-permissions.html#release-version) · [Electron Builder generic provider](https://www.electron.build/docs/publish/) |
| **Static storage under your own domain** | Serve files directly from object storage through HTTPS URLs such as `https://updates.example.com/pilot/` and `https://updates.example.com/stable/`. If access must be restricted per customer or device, an authentication layer can issue short-lived download URLs. |

## Installing updates

### Upgrade policy

- **Require a live connection to start.** The user starts the update from Windows. The desktop must be able to read the box's release ID and update status over the paired SSH connection. Unpaired PCs and PCs with an offline box cannot start an in-app update.
- **Require matching release IDs for normal use.** Check at startup and on reconnect. Keep release ID, update start, and status operations available across a version mismatch so the desktop can offer and track the update. Before updating the box, warn that other paired PCs may temporarily lose access until they update.
- **Target the latest signed release on the configured update feed.** Update only components behind that target. If either installed release is newer than the feed's target, stop and show both installed releases and the feed release. This can happen after switching from pilot to stable, withdrawing a release, or installing a newer build manually.

| Desktop | Box | Latest on update feed | Action |
| --- | --- | --- | --- |
| 1.4 | 1.5 | 1.5 | Update Windows only. |
| 1.5 | 1.4 | 1.5 | Update the box only. |
| 1.4 | 1.5 | 1.6 | Update the box to 1.6, then Windows to 1.6. |
| 1.5 | 1.5 | 1.6 | Update the box to 1.6, then Windows to 1.6. |

### Update procedure

1. **Check for updates.** Read both installed release IDs, fetch and verify the update feed metadata over HTTPS, and show the target release and which components will update.
2. **Start the selected release.** When the user selects **Install update**, download and verify the Windows installer if Windows needs updating. If the box also needs updating, finish this download and verification before starting the box update. Send the selected release ID over paired SSH. The on-demand box updater independently verifies the signed release metadata, hardware and state requirements, and bundle integrity before staging a complete release. Installation authority stays with the box updater.
3. **Show progress and activate the box.** The box allows one update at a time and runs independently of the SSH session. The desktop shows download, verification, restart, health check, and rollback progress. After active requests finish, the box switches to the staged release atomically, restarts both services, and runs its local checks. It retains the previous known-good release and the update status.
4. **Finish on Windows.** Before applying the verified Windows installer, confirm that the box is reachable and running the target release. If the box was updated, reconnect as needed and confirm success and health from the retained update status. If the box update is pending, fails, or rolls back, keep Windows on its current release. After a Windows update, reconnect and confirm that both release IDs match and the gateway responds.

## Testing and recovery

### Health checks, rollback, and release validation

- **On the box**, verify that both services start, BLE advertising is active, the network service is healthy, and the local gateway responds independently of upstream model availability. Preserve existing pairing and Wi-Fi settings. The initiating desktop verifies it can reconnect using its existing pairing.
- **On rollback**, restore the previous known-good box release if activation checks fail. State migrations must preserve that release's ability to run. If the desktop has already moved to a newer release when a box rollback occurs, show **Update required** and use the same connected update procedure to recover when an eligible release is available.
- **If the Windows app cannot connect to the box and read its version**, the user must update the app manually. This can happen if a new PC cannot pair or if a previously paired PC cannot reconnect after the box updates due to version incompatibility. Ask the operator for the official download link matching the box’s current release. Download and double-click the installer, then reopen the app and connect to the box.
- **Before promotion**, test BLE discovery and pairing from a fresh PC, Wi-Fi provisioning, model discovery, and a streaming chat with matching releases on real hardware. Also test mismatch handling with two paired PCs, box-only and desktop-only updates, a coordinated update, interrupted connectivity, a failed service restart with rollback, and a feed that offers a release older than an installed component.

## TODO

- [ ] Obtain a publicly trusted Windows Authenticode code-signing credential. Sign and timestamp the installer in CI, verify the expected publisher in the desktop updater, and test manual installation on a clean PC.

- [ ] Define who handles Debian security patches, kernel and driver fixes, and base image upgrades on supported RK3568 boxes. Document a manual maintenance and recovery procedure for changes that can affect boot or network access. Keep the first OTA release focused on application updates.

## Appendix on Windows packaging options

- **`--unsigned`** is a command-line flag for [`package-target.ts`](../../src/Quantum.Harness.Upstream/apps/desktop/scripts/package-target.ts) in the upstream submodule. ClawBox’s Windows packaging script passes it automatically when building the pilot installer, so the installer ships without Authenticode signing. The OTA job still signs the release manifest, which records the installer’s size and SHA-256 digest. [ClawBox Windows packaging script](../../scripts/release/Publish-HarnessNext.ps1)
- **`PACKAGE_WINDOWS_COMPRESSION_LEVEL`** is an optional build-time environment variable from the upstream Windows packaging workflow. The upstream workflow accepts `3` or `7`. To request `7` for a build, set `$env:PACKAGE_WINDOWS_COMPRESSION_LEVEL = '7'` in the PowerShell session where you run the pilot publishing command. The ClawBox CNB job does not set this variable. [Upstream packaging workflow](../../src/Quantum.Harness.Upstream/.github/workflows/windows-package.yml)
- **Unsigned build behavior**. The packaging setup validates and applies the compression override even in unsigned builds. An explicitly selected packaging preset supplies the non-secret defaults. With no override or configured level, compression defaults to `3`. Stable promotion reuses the pilot installer without recompressing it. [ClawBox branding build setup](../../src/Quantum.Brand/apply.py)
