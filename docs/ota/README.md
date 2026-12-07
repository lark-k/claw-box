# ClawBox OTA Policy

ClawBox ships one coordinated OTA release with two independently installable packages. The first release covers Quantum Harness on Windows and the `clawbox-network` and `quantum-model-gateway` services on the RK3568 box. Debian images, kernels, and drivers require a separate maintenance and recovery plan.

Start an in-app update from a connected Windows desktop. The updater brings the box and desktop to the latest signed release on their configured channel, updating the box first when both need an update. Normal use requires matching release IDs. Other paired PCs may temporarily lose access until they update.

## Current status

The repository contains the OTA updater, factory provisioning, and the CNB pilot and stable publishing jobs. The protected runner supplies the OTA signing key, Authenticode credential, and publishing token. Preview builds remain unsigned. A signed pilot on the intended CNB feeds and RK3568 hardware is required before stable promotion. [Release runbook](../../docs/development/ota-release.md)

## Contents

- [Getting started](#getting-started)
- [Installing updates](#installing-updates)
- [Publishing releases](#publishing-releases)
- [Testing and recovery](#testing-and-recovery)
- [Follow-up](#follow-up)

## Getting started

### Factory provisioning

There are no deployed boxes to migrate. Provision the first boxes with a complete OTA-managed application release, the on-demand updater service, the trusted public verification key, and the configured HTTPS feed. Record the initial release ID and persistent-state schema. Keep SSH identity, pairing records, Wi-Fi settings, and gateway credentials outside versioned code directories. The exact file hash in the older in-place migration applies only to that legacy script. OTA uses bundle hashes to verify downloads and checks supported hardware and state separately. [Legacy box migration script](../../scripts/board/install-quantum-services.py)

Publish the matching Authenticode-signed Windows installer with the update button and progress view. [Desktop release process](../../docs/development/harness-next.md#quantum-品牌安装包)

## Installing updates

### Upgrade policy

- **Require a live connection to start.** The user starts the update from Windows. The desktop must be able to read the box's release ID and update status over the paired SSH connection. Unpaired PCs and PCs with an offline box cannot start an in-app update.
- **Require matching release IDs for normal use.** Check at startup and on reconnect. Keep release ID, update start, and status operations available across a version mismatch so the desktop can offer and track the update. Before updating the box, warn that other paired PCs may temporarily lose access until they update.
- **Target the latest signed release on the configured channel.** Update only components behind that target. If either installed release is newer than the feed's target, stop and show both installed releases and the feed release. This can happen after switching from pilot to stable, withdrawing a release, or installing a newer build manually.

| Desktop | Box | Latest on channel | Action |
| --- | --- | --- | --- |
| 1.4 | 1.5 | 1.5 | Update Windows only. |
| 1.5 | 1.4 | 1.5 | Update the box only. |
| 1.4 | 1.5 | 1.6 | Update the box to 1.6, then Windows to 1.6. |
| 1.5 | 1.5 | 1.6 | Update the box to 1.6, then Windows to 1.6. |

### Update procedure

1. **Check for updates.** Read both installed release IDs, fetch and verify the channel metadata over HTTPS, and show the target release and which components will update.
2. **Start the selected release.** When the user selects **Install update**, download and verify the Windows installer if Windows needs updating. If the box also needs updating, finish this download and verification before starting the box update. Send the selected release ID over paired SSH. The on-demand box updater independently verifies the signed release metadata, hardware and state requirements, and bundle integrity before staging a complete release. Installation authority stays with the box updater.
3. **Show progress and activate the box.** The box allows one update at a time and runs independently of the SSH session. The desktop shows download, verification, restart, health check, and rollback progress. After active requests finish, the box switches to the staged release atomically, restarts both services, and runs its local checks. It retains the previous known-good release and the update status.
4. **Finish on Windows.** Before applying the verified Windows installer, confirm that the box is reachable and running the target release. If the box was updated, reconnect as needed and confirm success and health from the retained update status. If the box update is pending, fails, or rolls back, keep Windows on its current release. After a Windows update, reconnect and confirm that both release IDs match and the gateway responds.

## Publishing releases

### Release repositories and HTTPS storage

Keep source and build configuration in the private CNB `claw-box` repository. Use a separate public CNB repository, proposed as `quantum.intelligence/claw-box-releases`, for distribution. Keep its Git contents limited to a public README and release notes so the source archives CNB generates from its tags contain only public material. Upload packages and metadata as CNB Release attachments. The planned release job will use protected publishing and signing credentials. Anyone can download the public attachments, and neither updater needs a CNB token. [CNB release permissions](https://docs.cnb.cool/en/guide/role-permissions.html#release-version)

#### Release files

| Release attachment | Purpose |
| --- | --- |
| `QuantumHarness-1.5.0-Setup.exe` | Authenticode-signed Windows NSIS installer for manual installations and updates. |
| `QuantumHarness-1.5.0-Setup.exe.blockmap` | Block locations and checksums used by the desktop updater to select byte ranges from the installer. |
| `latest.yml` | Windows update metadata for the stable channel. The pilot channel has its own update metadata. |
| Signed RK3568 application bundle | Versioned package for the box's two application services. |
| Signed release metadata | Coordinated release ID, component versions, package URLs and hashes, supported hardware, and persistent-state requirements. |

#### Update channels

Use CNB's built-in HTTPS release attachment URLs directly from Windows and the box. The initial plan needs no custom domain, separate object store, or application backend. Use versioned tags for installer, blockmap, and box bundle URLs, for example `https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/v1.5.0/QuantumHarness-1.5.0-Setup.exe`. Keep previously published artifacts available at their original URLs. Use separate, stable HTTPS entry points for pilot and stable metadata. CNB's `latest` download route is a candidate for stable. Verify both channel URLs and promotion behavior before embedding them in the bootstrap builds. If CNB cannot provide reliable channel URLs, use static HTTPS storage for the feeds. [Example CNB `latest` feed](https://github.com/cnskycn/deepseek-harness-desktop/releases) · [Tencent COS default HTTPS endpoints](https://cloud.tencent.com/document/product/436/56560)

CI uploads the versioned files before publishing the signed pilot metadata. After pilot validation, publish stable metadata pointing to the same tested artifacts. Both updaters verify signed release metadata and artifact integrity before installing.

### CI signing and device verification

Before the first OTA release, generate the OTA signing key and protect private-key access in the release signing environment. Configure the release job to sign the release metadata and RK3568 bundle, and to sign the Windows installer with the separate Authenticode credential. Provide the trusted public verification key through factory provisioning and the signed Windows installer. The release job can also use that public key to verify the signed outputs before publishing. [Electron Builder auto-update](https://www.electron.build/docs/features/auto-update/) · [The Update Framework specification](https://theupdateframework.github.io/specification/latest/)

### Windows differential downloads

Configure Electron's generic provider with `useMultipleRangeRequest: false`. A one-byte request to each of two public CNB Windows release attachments returned `206 Partial Content` after redirects. A request for two ranges against the DeepSeek Harness attachment returned only the first range. The desktop updater can use the old and new blockmaps and its cached installer to fetch changed bytes from the new `.exe`, one range per request. If differential download is unavailable, the updater can download the full signed installer. [Tested CNB installer](https://cnb.cool/cnskycn/deepseek-harness-desktop/-/releases/download/latest/DeepSeek-Harness-Setup-1.4.5.exe) · [Electron Builder generic provider options](https://www.electron.build/docs/api/builder-util-runtime.interface.genericserveroptions/#usemultiplerangerequest)

Before promoting the pilot, test an update between two signed ClawBox builds using the intended CNB URLs. Confirm anonymous metadata and package downloads from Windows and the box, verify that the desktop downloads only the changed installer ranges when its cache is present, and verify the full-installer fallback with an empty cache.

### Hosting alternatives

| Option | How it fits |
| --- | --- |
| **GitHub Releases** | Keep source on CNB and publish binaries to a separate public GitHub repo if both devices can reliably reach GitHub. Electron has a built-in GitHub provider, and the box updater can fetch release assets over HTTPS. [Electron Builder auto-update](https://www.electron.build/v26/docs/features/auto-update/) · [GitHub release download links](https://docs.github.com/en/repositories/releasing-projects-on-github/linking-to-releases) |
| **CNB Releases** | The selected plan uses public release attachments for anonymous downloads and Electron's generic HTTPS provider. Verify the pilot and stable metadata URLs and unattended downloads from both devices before embedding the feeds in bootstrap builds. [CNB release permissions](https://docs.cnb.cool/en/guide/role-permissions.html#release-version) · [Electron Builder generic provider](https://www.electron.build/docs/publish/) |
| **Static storage under your own domain** | Serve files directly from object storage through HTTPS URLs such as `https://updates.example.com/pilot/` and `https://updates.example.com/stable/`. If access must be restricted per customer or device, an authentication layer can issue short-lived download URLs. |

## Testing and recovery

### Health checks, rollback, and release validation

- **On the box**, verify that both services start, BLE advertising is active, the network service is healthy, and the local gateway responds independently of upstream model availability. Preserve existing pairing and Wi-Fi settings. The initiating desktop verifies it can reconnect using its existing pairing.
- **On rollback**, restore the previous known-good box release if activation checks fail. State migrations must preserve that release's ability to run. If the desktop has already moved to a newer release when a box rollback occurs, show **Update required** and use the same connected update procedure to recover when an eligible release is available.
- **If the Windows app cannot connect to the box and read its version**, the user must update the app manually. This can happen if a new PC cannot pair or if a previously paired PC cannot reconnect after the box updates due to version incompatibility. Get the box's current version from the PC that started the update or from the operator. Download and run the signed Windows installer for that version from CNB, then reopen the app and connect to the box.
- **Before promotion**, test BLE discovery and pairing from a fresh PC, Wi-Fi provisioning, model discovery, and a streaming chat with matching releases on real hardware. Also test mismatch handling with two paired PCs, box-only and desktop-only updates, a coordinated update, interrupted connectivity, a failed service restart with rollback, and a feed that offers a release older than an installed component.

## Follow-up

- [ ] Define who handles Debian security patches, kernel and driver fixes, and base image upgrades on supported RK3568 boxes. Document a manual maintenance and recovery procedure for changes that can affect boot or network access. Keep the first OTA release focused on application updates.
