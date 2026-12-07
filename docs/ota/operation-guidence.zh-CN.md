# ClawBox OTA 操作指南

[English](operation-guidence.md) · [OTA 更新策略](README.zh-CN.md)

Windows 上的 Quantum Harness 安装包和 RK3568 盒子上的配套应用包共用一个发布版本号。本指南说明如何发布版本、首次安装，以及如何将旧安装切换到 OTA。

仓库已包含发布和更新工具。转为稳定版前，仍需通过预定的 HTTPS 更新源和实际 RK3568 硬件验证签名试点版本。

## 从源代码到 OTA 更新源

从私有源代码仓库到公开的稳定更新源，共有 **七个步骤**。CNB 试点发布任务执行第 2 至第 5 步，运维人员负责第 1 步和第 6 步，稳定发布任务执行第 7 步。

| 步骤 | 操作 |
| --- | --- |
| 1. 准备发布 | 在私有 CNB 仓库的 `main` 分支上选择源代码修订版本，运行仓库验证。选定新的三段式发布版本号、下一个试点发布序号和 UTC 到期时间。首次构建前，配置受保护的 Windows 运行器、签名凭据和 HTTPS 更新源 URL。 |
| 2. 构建两端软件包 | 从同一源代码修订版本构建 Windows x64 NSIS 安装包及其 blockmap，生成 Windows 更新元数据，并打包盒子上的两个应用服务。 |
| 3. 签名并验证 | 用 OTA 私钥签署试点清单。清单记录发布版本、渠道、序号、到期时间、硬件和状态结构版本，以及各软件包的 URL、大小和 SHA-256 摘要。 |
| 4. 上传版本化产物 | 将四个版本化附件上传到独立的公开 CNB 发布仓库。下载公开附件并核对哈希，确认它们与清单一致。 |
| 5. 发布试点更新源 | 附件可下载后，将签名的试点清单上传到试点更新源。重新下载清单确认发布结果。 |
| 6. 验收试点版本 | 从 Windows 和盒子验证匿名下载，并用两个签名版本在实际硬件上测试安装和更新。 |
| 7. 转为稳定版 | 发布新的签名稳定渠道清单，使用独立的序号和到期时间，指向试点验收通过的同一批产物。发布后验证稳定更新源。 |

发布脚本会在构建时初始化固定版本的上游子模块。源代码仓库保持私有，设备通过 HTTPS 获取公开更新源和附件，无需 CNB 令牌。

### 发布文件

| 文件 | 存放位置和用途 |
| --- | --- |
| Windows `.exe` | 位于 `v1.5.0` 等版本标签下，用于首次安装 Windows 应用或手动恢复。 |
| 对应的 `.exe.blockmap` | 位于同一版本标签下。Electron 在安装包缓存可用时使用它进行差分下载。 |
| `latest.yml` | 位于同一版本标签下，包含该版本的 Electron Windows 更新元数据。两个渠道均可引用同一文件。 |
| `ClawBox-1.5.0-rk3568.tar.gz` | 位于同一版本标签下，包含 `clawbox-network` 和 `quantum-model-gateway` 的应用代码。签名的软件包摘要记录在清单中。 |
| `manifest.json` | 每个渠道的更新源 URL 各提供一份签名文件，指向对应且发布后保持不变的版本化附件。 |

默认更新源地址

- 试点渠道：[ota-pilot/manifest.json](https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-pilot/manifest.json)
- 稳定渠道：[ota-stable/manifest.json](https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-stable/manifest.json)

如果 CNB 的渠道 URL 验收未通过，可通过腾讯云 COS 的 HTTPS 地址提供渠道清单。版本化软件包仍存放在 CNB。打包 Windows 安装包或配置盒子前，先确定两个更新源 URL。

### 配置发布运行器

在受保护的 `main` 分支上使用标记为 `clawbox-ota-windows` 的专用 Windows CNB 运行器。安装 PowerShell 7.4+、Git、仓库指定的 .NET SDK、Python 3.11+、盒子和品牌构建依赖，以及上游 Windows 打包所需工具。使用同一台运行器，依次执行试点发布和稳定晋升。

创建公开 CNB 仓库 `quantum.intelligence/claw-box-releases`，其 `main` 分支只存放可公开内容。运行器的 `QUANTUM_CNB_RELEASE_TOKEN` 只需该仓库的发布读写权限。源代码仓库保持私有。

首次配置时，在已安装 OpenSSL 的受保护运行器上打开 PowerShell，运行下面的命令。将路径改为源码检出目录之外的安全路径。第一条 OpenSSL 命令生成 Ed25519 私钥，第二条导出公钥。

```powershell
# 指定受保护运行器上的私钥路径，供发布任务签名。
$env:QUANTUM_OTA_SIGNING_KEY_PATH = 'C:/secure/<ota-private-key>.pem'
# 指定公钥 PEM 的导出路径，供设备初始配置使用。
$publicKeyPath = 'C:/secure/<ota-public-key>.pem'
# 检查路径是否已有私钥，避免覆盖设备正在信任的密钥。
if (Test-Path -LiteralPath $env:QUANTUM_OTA_SIGNING_KEY_PATH) { throw 'A signing key already exists at this path' }
# 生成用于签署发布清单的 Ed25519 私钥。
openssl genpkey -algorithm ED25519 -out $env:QUANTUM_OTA_SIGNING_KEY_PATH
# 生成失败就停止，确保后续从有效私钥导出公钥。
if ($LASTEXITCODE -ne 0) { throw 'Could not generate the OTA signing key' }
# 导出公钥，供设备验证发布清单签名。
openssl pkey -in $env:QUANTUM_OTA_SIGNING_KEY_PATH -pubout -out $publicKeyPath
# 公钥导出失败就停止，避免初始配置时缺少验签公钥。
if ($LASTEXITCODE -ne 0) { throw 'Could not export the OTA public key' }
```

私钥 PEM 仅保存在受保护的运行器上，公钥 PEM 通过可信流程交给出厂配置人员。OTA 密钥签署发布清单，签名覆盖 Windows 安装包的大小和 SHA-256 摘要。Windows 安装包本身未签名。

配置设备前，验证两个更新源均可匿名读取，且新清单能正常替换旧清单。若使用腾讯云 COS，在运行器上为更新源存储桶配置 `coscmd`，并在构建首个安装包前，将 `QUANTUM_OTA_PILOT_FEED` 和 `QUANTUM_OTA_STABLE_FEED` 分别设为公开的 HTTPS `pilot/manifest.json` 和 `stable/manifest.json` 地址。Windows 根据已配对盒子的渠道选择安装包内置的更新地址。

### 准备发布源码

在 Windows 上从仓库根目录运行以下 PowerShell 7.4+ 命令。验证成功后再继续。

```powershell
# 发布前运行仓库的构建和测试检查。
pwsh -NoProfile -File scripts/ci/Verify.ps1
# 验证失败时停止此步骤。
if ($LASTEXITCODE -ne 0) { throw 'Repository verification failed' }
```

### 上传并转为稳定版

在私有 CNB 仓库的 `main` 分支选择 **Publish OTA pilot**，输入发布版本、试点序号和 UTC 到期时间。也可以在受保护的 Windows 发布机上，从仓库根目录运行以下等效命令。按上文[配置发布运行器](#配置发布运行器)。替换私钥路径，使用受保护配置中的发布令牌。版本号须为新的三段式版本，序号须大于上次试点序号，到期时间须为将来时间，格式为 `YYYY-MM-DDTHH:mm:ssZ`。

```powershell
# 指定发布脚本签署清单时使用的私钥。
$env:QUANTUM_OTA_SIGNING_KEY_PATH = 'C:/secure/<ota-private-key>.pem'
# 优先使用运行器已配置的发布令牌。
if (-not $env:QUANTUM_CNB_RELEASE_TOKEN) {
    # 以遮罩方式输入发布令牌，避免在屏幕上显示。
    $env:QUANTUM_CNB_RELEASE_TOKEN = Read-Host 'CNB release token' -MaskInput
}
# 设置 Windows 和盒子软件包共用的三段式版本号。
$releaseVersion = '<release-version>'
# 设置下一个试点序号，供设备识别并拒绝旧清单。
$pilotSequence = [long]'<pilot-sequence>'
# 设置 UTC 到期时间，设备在到期后会拒绝此清单。
$pilotExpiry = '<pilot-expiry-utc>'
# 构建并验证发布产物，先上传文件，再发布试点清单。
./scripts/release/Invoke-OtaRelease.ps1 -Channel Pilot -Version $releaseVersion -Sequence $pilotSequence -Expires $pilotExpiry
```

任务会输出 `artifacts/releases/ota/` 下的产物目录。四个版本化文件先上传，清单最后发布。如果中断，在同一发布机上用原来的签名清单及同目录文件续传。沿用运行器设置和发布版本。保留签名清单，以便更新源切换版本后仍可手动验签。首次配置、发布和续传均使用格式 2 清单。

```powershell
# 使用原签名清单及同目录文件续传，确保已上传产物的内容一致。
./scripts/release/Invoke-OtaRelease.ps1 -Channel Pilot -Version $releaseVersion -ResumePilotManifest 'C:/<release-output>/pilot-manifest.json'
```

真实设备试点通过后，在 CNB 选择 **Promote OTA to stable**，或在同一受保护的发布机运行以下命令。使用通过验收的版本号、下一个稳定渠道序号和将来的 UTC 到期时间。发布后再验证稳定更新源。

```powershell
# 设置稳定渠道的下一个发布序号。
$stableSequence = [long]'<stable-sequence>'
# 设置稳定清单的 UTC 到期时间。
$stableExpiry = '<stable-expiry-utc>'
# 核验已通过试点的产物，并发布指向这些产物的稳定清单。
./scripts/release/Invoke-OtaRelease.ps1 -Channel Stable -Version $releaseVersion -Sequence $stableSequence -Expires $stableExpiry
```

### 验证更新源

[清单样例](README.zh-CN.md#清单样例)展示了四个 SHA-256 摘要和一个 OTA 签名。从仓库根目录运行，环境需有 Python 和 `cryptography`。通过独立的可信渠道获取验签公钥文件，使用发布人员记录的版本号和序号。命令无需 CNB 令牌。针对当前 Windows 和 RK3568 发布，通过后应看到四行 `Verified`。

在 Windows 上使用 PowerShell。验证稳定版时，换成稳定渠道的地址、渠道名和发布序号。

```powershell
# 指定公开更新源地址，供脚本下载签名清单。
$feed = 'https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-pilot/manifest.json'
# 填写独立获取的公钥，以及预期的渠道、版本和序号。
$verify = @{
    key = 'C:/<trusted-path>/clawbox-release-key.pem'
    channel = 'pilot'
    version = '<release-version>'
    sequence = '<pilot-sequence>'
}
# 整理成可复用的脚本参数，供更新源和本地安装包验证使用。
$verifyArgs = @('--key', $verify.key, '--channel', $verify.channel, '--version', $verify.version, '--sequence', $verify.sequence)
# 验证清单签名，并按清单核对所有公开文件的大小和摘要。
python -B scripts/release/verify-ota-release.py --feed $feed @verifyArgs
# 清单或下载文件的任一检查失败时停止。
if ($LASTEXITCODE -ne 0) { throw 'OTA verification failed' }
```

在盒子上使用 Linux shell。验证稳定版时同样替换地址、渠道名和序号。后续初始配置会用到这些变量。

```sh
# 指定要验证的公开更新源。
feed='https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-pilot/manifest.json'
# 指定签名清单应标明的渠道。
channel='pilot'
# 填写发布人员提供的版本号。
release_version='<release-version>'
# 填写预期序号，以发现过旧或不符合预期的清单。
sequence='<pilot-sequence>'
# 指定独立于发布文件取得的可信公钥 PEM 路径。
public_key='/path/to/clawbox-release-key.pem'
# 从盒子验签，并验证公开发布文件是否与清单一致。
python3 -B scripts/release/verify-ota-release.py --feed "$feed" \
  --key "$public_key" --channel "$channel" --version "$release_version" --sequence "$sequence"
```

验证已保存的清单和对应的公开附件时，用 `--manifest <清单文件路径>` 替换 `--feed`。然后执行[试点验收和故障检查](#试点验收和故障检查)。

### 手动安装前验证 Windows 安装包

发布或运维人员应在向用户提供下载链接前，用签名清单验证对应的 Windows 安装包。这适用于首次安装、旧版迁移和手动恢复。应用内 OTA 自动验证。

在 PowerShell 中从源码检出目录运行，沿用「验证更新源」中的 `$feed` 和 `$verifyArgs`。为正式安装验证时，先将这两个变量改为稳定清单地址、稳定渠道、对应版本和序号。从版本化发布附件取得安装包的准确文件名。如果渠道已更新到其他版本，跳过下载清单的命令，将 `$manifestPath` 指向运维人员留存的对应签名清单。清单须仍在有效期内。命令选择 `windows-x64/installer` 条目。看到 `Verified windows-x64/installer` 后，即可向用户提供该版本的官方安装包下载链接。

```powershell
# 为本次安装创建独立的临时下载目录。
$stageDir = New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ('clawbox-ota-' + [guid]::NewGuid()))
# 指定用于验证安装包的清单保存路径。
$manifestPath = Join-Path $stageDir.FullName 'manifest.json'
# 使用发布附件的准确文件名设置本地保存路径。
$installer = Join-Path $stageDir.FullName '<versioned-installer-filename>.exe'
# 指定对应版本安装包附件的 HTTPS 地址。
$installerUrl = 'https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/v<release-version>/<versioned-installer-filename>.exe'
# 下载清单，重定向后的地址也必须使用 HTTPS。
curl.exe --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --output $manifestPath $feed
# 清单下载失败时停止，避免用不完整的文件验证。
if ($LASTEXITCODE -ne 0) { throw 'Could not download the release manifest' }
# 通过 HTTPS 下载 Windows 安装包，供本地校验。
curl.exe --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --output $installer $installerUrl
# 安装包下载失败时停止。
if ($LASTEXITCODE -ne 0) { throw 'Could not download the Windows installer' }
# 验证清单签名，再按清单核对本地安装包的大小和摘要。
python -B scripts/release/verify-ota-release.py --manifest $manifestPath --installer $installer @verifyArgs
# 校验失败时停止，避免向用户提供未通过验证的安装包。
if ($LASTEXITCODE -ne 0) { throw 'OTA installer verification failed' }
```

## 在新电脑和盒子上安装

1. **准备正式安装的稳定版本。** 新电脑和盒子使用已通过试点验收并发布到稳定渠道的同一版本。从发布人员处确认版本号和稳定渠道的发布序号，并通过独立的可信渠道取得 OTA 验签公钥。向运维人员取得盒子使用的私有模型网关配置。若稳定更新源使用对象存储，请将下方的 CNB 地址替换为实际的稳定清单 HTTPS 地址。配置试点盒子时，填写对应的试点更新地址、渠道、版本和序号。

   在盒子上用 Linux shell 设置第 2 步所需的参数，并在同一个终端继续执行。

   ```sh
   # 指定稳定渠道的签名清单地址，供首次安装和后续盒子 OTA 使用。
   feed='https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-stable/manifest.json'
   # 将盒子配置到稳定渠道，并要求清单标明同一渠道。
   channel='stable'
   # 填写预期版本和稳定渠道序号，以便核对清单。
   release_version='<release-version>'
   sequence='<stable-sequence>'
   # 指定独立获取的可信公钥，用于验证清单签名。
   public_key='/path/to/clawbox-release-key.pem'
   ```

2. **对盒子执行一次初始配置。** 使用受支持的干净 RK3568 镜像并校准时间。镜像需包含 RK3568 驱动、支持 D-Bus、GLib 和 cryptography 的 Python、支持回环端口转发的 OpenSSH，以及 NetworkManager、BlueZ 和 Avahi。从盒子的源码检出目录运行，沿用第 1 步设置的 Linux 变量，并使用运维人员准备的私有网关配置。初始配置脚本按签名清单验证下载的应用包并启动两个服务。状态命令应输出两行 `active`。

   ```sh
   # 任一命令出错即停止，避免下载或校验失败后继续配置。
   set -e
   # 为清单和盒子应用包创建临时目录。
   board_stage=$(mktemp -d)
   # 根据所选版本生成盒子包文件名。
   bundle="ClawBox-$release_version-rk3568.tar.gz"
   # 指定该版本的公开附件地址。
   artifact_base="https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/v$release_version"
   # 指定运维人员准备的私有模型网关配置文件。
   gateway_config='/path/to/private-model-gateway.json'
   # 通过 HTTPS 保存渠道清单，使用前先在本地验证。
   curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
     --output "$board_stage/manifest.json" "$feed"
   # 将匹配版本的 RK3568 盒子应用包下载到同一目录。
   curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
     --output "$board_stage/$bundle" "$artifact_base/$bundle"
   # 验签并确认目标版本，再核对本地盒子包的大小和摘要。
   python3 -B scripts/release/verify-ota-release.py --manifest "$board_stage/manifest.json" \
     --key "$public_key" --channel "$channel" --version "$release_version" --sequence "$sequence" \
     --bundle "$board_stage/$bundle"
   # 以管理员权限安装已验证的盒子包，并配置更新源、公钥和网关。
   sudo python3 -B scripts/board/bootstrap-ota.py --channel "$channel" --feed "$feed" \
     --manifest "$board_stage/manifest.json" --bundle "$board_stage/$bundle" \
     --key "$public_key" --gateway-config "$gateway_config"
   # 确认盒子的网络和配对服务已运行。
   systemctl is-active clawbox-network.service
   # 确认模型网关服务已运行。
   systemctl is-active quantum-model-gateway.service
   # 查看本次启动的近期服务日志，检查是否有启动错误。
   sudo journalctl -u clawbox-network.service -u quantum-model-gateway.service -b --no-pager -n 80
   ```

3. **在 Windows 上安装。** 打开发布或运维人员提供的官方下载链接，下载与盒子版本一致的 Windows `.exe` 安装包，双击运行。
4. **连接盒子并使用 OTA。** 安装完成后，在 Quantum Harness 中打开 **更多 → 连接盒子**，通过以太网或蓝牙配对，按需完成 Wi-Fi 配置，然后检查模型发现和流式对话。后续升级时，打开 **更多 → 连接盒子 → 应用更新**，选择 **检查更新**。如果有符合条件的版本，再选择 **安装更新**。保持桌面应用打开以查看进度。

## 将现有安装切换到 OTA

旧安装需要执行一次手动切换。当前盒子初始配置脚本要求使用干净镜像，并会拒绝已有应用路径或服务单元。用旧脚本安装的盒子当前没有受支持的原地迁移方式。

1. **备份旧环境。** 保留可用于恢复的旧盒子镜像，并安全备份网关配置、SSH 身份、配对记录和网络设置。替换桌面应用之前，备份 Windows 应用数据和工作区。将这些备份用于恢复。当前初始配置脚本不会导入旧状态。
2. **配置干净的盒子镜像。** 使用替代盒子，或在保存恢复镜像后重新刷写现有盒子。按上文执行相同的一次性初始配置，通过 `--gateway-config` 提供所需的网关配置，并准备重新配对电脑。旧盒子脚本和 OTA 初始配置脚本管理不同的文件目录结构。
3. **手动安装匹配的 Windows 安装包。** 如果已安装的 Quantum Harness Next 与安装包使用同一安装标识，请使用发布或运维人员已验证并提供的安装包。退出应用后执行覆盖安装。验证通过前保留备份。较早的 WPF 桌面端使用独立的安装标识，应用数据不会自动迁移到 Quantum Harness Next。[Windows 安装和更新说明](../development/harness-next.md)
4. **配对并验证。** 将每台电脑连接到已配置的盒子，确认两端使用相同的发布版本号。在后续版本使用应用内更新前，验证模型发现和流式对话。

## 更新时会发生什么

应用内更新由已配对且与盒子保持连接的电脑发起。两端都需要更新时，Windows 先下载并验证安装包。随后，盒子准备并安装应用包，检查服务状态，启用失败时执行回滚。盒子报告更新成功且目标版本运行正常后，Windows 才会安装更新。如果任一端的版本高于渠道提供的版本，应用将停止更新并显示已安装版本和可用版本。

正常使用要求两端版本一致，因此其他已配对电脑可能暂时失去访问权限。如果某台电脑无法连接盒子并读取其版本号，请向运维人员确认盒子的当前版本，并获取对应版本的官方下载链接。下载安装包后双击运行。回滚和运维恢复流程见[试点验收和故障检查](#试点验收和故障检查)和[OTA 更新策略](README.zh-CN.md)。

### 试点验收和故障检查

- 用签名清单验证初始 Windows 安装包，在两台电脑安装并分别与盒子配对。发布较新的试点版，测试仅更新 Windows、仅更新盒子和两端一起更新。
- 验证 BLE 发现和配对、Wi-Fi 设置、模型发现及流式对话。检查第二台电脑是否会暂时失去访问权限，并测试启用新版本时断线重连。
- 使用缓存安装包测试 HTTP 范围差分下载，并验证无缓存时回退到完整下载。确认渠道版本低于任一端的已安装版本时不会提供更新。测试启动失败或断电后的回滚。

启用失败时，检查保留的更新状态和两个应用服务的日志。如果回滚也失败，须由运维人员恢复后再发起更新。Debian 系统镜像、内核和驱动按各自的维护流程处理。

在桌面应用中发起更新后，从盒子的 Linux shell 运行以下命令。状态文件记录最近一次更新结果，日志包含更新、服务启动和恢复信息。

```sh
# 读取保留的更新结果，查看目标版本和最近阶段。
sudo cat /var/lib/clawbox-ota/status.json
# 查看本次启动的更新器和应用日志，定位启用或回滚失败的原因。
sudo journalctl -u clawbox-ota.service -u clawbox-network.service -u quantum-model-gateway.service -b --no-pager -n 100
```
