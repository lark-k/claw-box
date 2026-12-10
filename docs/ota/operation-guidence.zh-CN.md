# ClawBox OTA 操作指南

[English](operation-guidence.md) · [OTA 更新策略](README.zh-CN.md)

Windows 上的 Quantum Harness 安装包和 RK3568 盒子上的配套应用包共用一个发布版本号。本指南说明如何发布版本、首次安装，以及如何将旧安装切换到 OTA。

**更新源**（也叫「更新渠道」，简称「渠道」）是设备通过固定 HTTPS 地址读取的更新索引。在盒子初始化命令中，`--channel` 指定更新源标识（`pilot` 或 `stable`），`--feed` 指定签名清单的 HTTPS 地址。

仓库已包含发布和更新工具。转为稳定版前，仍需通过预定的 HTTPS 更新源和实际 RK3568 硬件验证签名试点版本。

## 目录

- [变量占位符与示例](#变量占位符与示例)
- [阶段 1：从源代码到 OTA 更新源](#阶段-1从源代码到-ota-更新源)
  - [发布附件与更新源地址](#发布附件与更新源地址)
  - [1. 准备手动发布](#1-准备手动发布)
  - [2. 验证发布源码](#2-验证发布源码)
  - [3. 创建版本 Release 并发布试点索引](#3-创建版本-release-并发布试点索引)
    - [发布中断时续传](#发布中断时续传)
  - [4. 验收试点版本](#4-验收试点版本)
    - [4.1 验证更新源清单和公开附件](#41-验证更新源清单和公开附件)
    - [4.2 实机验收](#42-实机验收)
  - [5. 发布稳定索引](#5-发布稳定索引)
- [阶段 2A：在新电脑和盒子上安装](#阶段-2a在新电脑和盒子上安装)
  - [2A.1 安装并连接设备](#2a1-安装并连接设备)
- [阶段 2B：在已安装的设备上重新部署](#阶段-2b在已安装的设备上重新部署)
- [阶段 3：应用内 OTA 更新与故障排查](#阶段-3应用内-ota-更新与故障排查)
  - [试点验收和故障检查](#试点验收和故障检查)
- [附录 A：通过 CNB 网页发布](#附录-a通过-cnb-网页发布)
- [附录 B：切换已安装盒子的更新源](#附录-b切换已安装盒子的更新源)

阶段 2 按设备现状选择路径。新电脑和盒子走 2A，已有安装需要重新部署时走 2B。从日志上报功能加入前的 OTA 版本升级时，必须先按 2B 重新部署。已部署支持日志上报的 OTA 更新器后，日常更新应用时走阶段 3。

每次打开新的 PowerShell 7.4+ 会话时，先执行下面两行。后续命令失败时，PowerShell 会停止当前代码块。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
```

## 变量占位符与示例

执行命令前，用实际值替换整个 `<占位符>`，保留代码中的引号。下表中的令牌、域名和路径只用于说明格式。公钥路径按运行命令的系统填写。

| 占位符 | 示例值 |
| --- | --- |
| `<release-version>` | `1.5.0` |
| `<pilot-or-stable>` | `pilot` |
| `<ota-private-key-pem-path>` | `C:/secure/ota-private.pem` |
| `<ota-public-key-pem-path>` | `C:/release/ota-public.pem` |
| `<trusted-ota-public-key-pem-path>` | `/root/ota/ota-public.pem` 或 `C:/release/ota-public.pem` |
| `<cnb-release-token>` | `example-cnb-release-token` |
| `<pilot-manifest-path>` | `C:/release/ota/1.5.0/pilot-manifest.json` |
| `<signed-manifest-path>` | `/root/ota/manifest.json` 或 `C:/release/ota/1.5.0/manifest.json` |
| `<downloaded-windows-installer-path>` | `C:/Downloads/quantum-harness-1.5.0-win-x64-unsigned.exe` |
| `<private-model-gateway-config-path>` | `/root/ota/model-gateway.json` |
| `<factory-box-serial>` | `BOX-EXAMPLE-001` |
| `<log-upload-endpoint>` | `https://logs.example.com/api/v1/diagnostics/logs` |
| `<box-specific-diagnostics-token>` | `example-box-token-7Jk3mR9q` |
| `<redeployment-backup-directory>` | `/root/clawbox-pre-ota.A1b2C3` |
| `<feed-config-backup-path>` | `/etc/clawbox-ota/feed.json.backup.A1b2C3` |

## 阶段 1：从源代码到 OTA 更新源

以版本 `1.5.0` 为例，发布顺序是 **`v1.5.0` 版本 Release → `ota-pilot` 试点更新源 → 试点验收 → `ota-stable` 稳定更新源**。先在 `v1.5.0` 发布并验证四个软件附件和签名清单，再更新试点更新源。[OTA 更新策略](README.zh-CN.md#发布版本)

下表展示发布流程。手动发布的操作步骤见下文。

| 步骤 | 操作 |
| --- | --- |
| 准备发布 | 在私有 CNB 仓库的 `main` 分支上选择源代码修订版本，运行仓库验证。选定高于当前试点版本的新三段式版本号。首次构建前，准备发布工具、签名私钥、发布令牌和 HTTPS 更新源 URL。 |
| 构建两端软件包 | 从同一源代码修订版本构建 Windows x64 NSIS 安装包及其 blockmap，生成 Windows 更新元数据，并打包盒子上的两个应用服务。 |
| 签名并验证 | 用 OTA 私钥签署该版本唯一的清单，记录发布版本、硬件和状态结构版本，以及各软件包的 URL、大小和 SHA-256 摘要。 |
| 创建版本 Release 并上传附件 | 在公开发布仓库创建或复用 `v1.5.0` 等版本 Release，上传四个附件。通过公开地址下载附件并核对大小和哈希，再把签名清单上传到同一版本 Release 并核对内容。 |
| 发布试点索引 | 版本 Release 中的四个附件和签名清单均通过验证后，将同一份 `manifest.json` 原样发布到 `ota-pilot`。重新下载清单确认发布结果。 |
| 验收试点版本 | 从 Windows 和盒子验证匿名下载，并用两个签名版本在实际硬件上测试安装和更新。 |
| 发布稳定索引 | 试点验收通过后，将版本 Release 中同一份签名 `manifest.json` 原样发布到 `ota-stable`。 |

发布脚本会在构建时初始化固定版本的上游子模块。源代码仓库保持私有，设备通过 HTTPS 获取公开更新源和附件，无需 CNB 令牌。

### 发布附件与更新源地址

默认由 CNB 托管时，普通版本 Release 按版本存档，`ota-pilot` 和 `ota-stable` 是跨版本复用的两个固定 Release。下表列出三者存放的全部发布附件。

| 文件 | 普通版本 Release，例如 `v1.5.0` | 试点更新源 `ota-pilot` | 稳定更新源 `ota-stable` |
| --- | --- | --- | --- |
| Windows `.exe` | Windows 安装包 | — | — |
| 对应的 `.exe.blockmap` | Electron 差分下载所需的块映射 | — | — |
| `latest.yml` | Electron Windows 更新元数据 | — | — |
| `ClawBox-1.5.0-rk3568.tar.gz` | RK3568 盒子应用包 | — | — |
| `manifest.json` | 该版本唯一的签名清单 | 当前试点版本的签名清单 | 当前稳定版本的签名清单 |

每个更新源只存放 `manifest.json`。这份清单是对应版本 Release 中签名清单的原样副本，列出四个软件附件的下载地址、大小和 SHA-256 摘要。

默认更新源地址

- 试点更新源：[ota-pilot/manifest.json](https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-pilot/manifest.json)
- 稳定更新源：[ota-stable/manifest.json](https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-stable/manifest.json)

> **重要：试点和稳定更新源必须使用不同的 URL，并与各自的标识配对。** 格式 3 为每个版本签发一份清单，试点和稳定更新源提供同一版本时共用这份清单。设备根据配置的 URL 获取清单，因此把稳定 URL 指向试点清单可能让稳定设备在验收完成前发现试点版本。
>
> 构建 Windows 安装包时，如果覆盖 `QUANTUM_OTA_STABLE_FEED`，请填入稳定清单 URL。盒子命令根据 `channel` 生成默认的 CNB 地址。覆盖 `feed` 时，请使用所选更新源的清单地址。盒子按 `--feed` 获取清单，Windows 根据盒子报告的标识从安装包内置的地址中选择。上面的默认配置已将两者分开。

如果 CNB 的更新源 URL 验收未通过，可通过腾讯云 COS 的 HTTPS 地址提供更新源清单。版本化软件包仍存放在 CNB。打包 Windows 安装包或配置盒子前，先确定两个更新源 URL。

### 1. 准备手动发布

在你的 Windows 电脑上打开 PowerShell，进入本地仓库根目录。后面的发布命令都在这个终端中执行。准备 PowerShell 7.4+、Git、仓库指定的 .NET SDK、Python 3.11+、盒子和品牌构建依赖，以及上游 Windows 打包所需工具。

创建公开 CNB 仓库 `quantum.intelligence/claw-box-releases`，其 `main` 分支只存放可公开内容。准备具有该仓库 Release 读写权限的 CNB 令牌，发布时用 `$env:QUANTUM_CNB_RELEASE_TOKEN` 设置。源代码仓库保持私有。

首次生成签名密钥时，在已安装 OpenSSL 的 Windows 电脑上运行下面的命令。先在源码检出目录之外的安全位置选定输出路径，再生成 Ed25519 私钥并导出公钥。两条 OpenSSL 命令均成功后，在当前 PowerShell 会话中设置私钥路径。

```powershell
# 指定即将生成的私钥文件路径。
$privateKeyPath = '<ota-private-key-pem-path>'
# 指定公钥 PEM 的导出路径，供设备初始配置使用。
$publicKeyPath = '<ota-public-key-pem-path>'
# 检查路径是否已有私钥，避免覆盖设备正在信任的密钥。
if (Test-Path -LiteralPath $privateKeyPath) { throw 'A signing key already exists at this path' }
# 生成用于签署发布清单的 Ed25519 私钥。
openssl genpkey -algorithm ED25519 -out $privateKeyPath
# 导出公钥，供设备验证发布清单签名。
openssl pkey -in $privateKeyPath -pubout -out $publicKeyPath
# 在当前 PowerShell 会话中设置发布脚本读取的私钥路径。
$env:QUANTUM_OTA_SIGNING_KEY_PATH = $privateKeyPath
```

将私钥 PEM 存放在仓库外的安全位置，公钥 PEM 通过可信流程交给出厂配置人员。OTA 密钥签署发布清单，签名覆盖 Windows 安装包的大小和 SHA-256 摘要。Windows 安装包本身未签名。

配置设备前，验证两个更新源均可匿名读取，且新清单能正常替换旧清单。若使用腾讯云 COS，在本地为更新源存储桶配置 `coscmd`，并在构建首个安装包前，将 `QUANTUM_OTA_PILOT_FEED` 和 `QUANTUM_OTA_STABLE_FEED` 分别设为公开的 HTTPS `pilot/manifest.json` 和 `stable/manifest.json` 地址。Windows 根据已配对盒子的更新源选择安装包内置的更新地址。

### 2. 验证发布源码

在 Windows 上从仓库根目录运行以下 PowerShell 7.4+ 命令。验证成功后再继续。

```powershell
# 发布前运行仓库的构建和测试检查。
pwsh -NoProfile -File scripts/ci/Verify.ps1
```

### 3. 创建版本 Release 并发布试点索引

`-Channel` 用于选择发布操作。默认使用 CNB 托管时，`Pilot` 构建新版本并上传版本附件，然后通过 CNB API 替换 `ota-pilot` Release 的 `manifest.json` 附件。`Stable` 将验收通过的同一份签名清单上传到 `ota-stable` Release 的同名附件。脚本使用发布令牌调用 API，并重新下载清单核对结果。设备的固定更新地址保持不变。

在本地 PowerShell 中，从仓库根目录运行以下命令。替换私钥路径和令牌占位符，填写高于当前试点版本的新三段式版本号。

```powershell
# 指定发布脚本签署清单时使用的私钥。
$env:QUANTUM_OTA_SIGNING_KEY_PATH = '<ota-private-key-pem-path>'
# 设置发布仓库读写权限的 CNB 访问令牌。
$env:QUANTUM_CNB_RELEASE_TOKEN = '<cnb-release-token>'
# 设置 Windows 和盒子软件包共用的三段式版本号。
$releaseVersion = '<release-version>'
# 首次发布此试点版本时，从当前检出的源码重新构建 Windows 安装包和 blockmap，并生成 latest.yml。
# 将盒子的网络服务和模型网关打包为 RK3568 应用更新包，并在本地签署试点清单。
# 创建或复用带版本号的 Release，上传并验证四个附件后，再更新 ota-pilot 下的 manifest.json。
./scripts/release/Invoke-OtaRelease.ps1 -Channel Pilot -Version $releaseVersion
```

#### 发布中断时续传

脚本会输出 `artifacts/releases/ota/` 下的产物目录。如果中断，用原来的签名清单及同目录文件续传。沿用试点发布时的环境变量和版本号。保留签名清单，以便更新源切换版本后仍可手动验签。首次配置、发布和续传均使用格式 3 清单。

```powershell
# 续传使用原签名清单和同目录下的 Windows 与 RK3568 产物，跳过构建和打包。
./scripts/release/Invoke-OtaRelease.ps1 -Channel Pilot -Version $releaseVersion -ResumePilotManifest '<pilot-manifest-path>'
```

### 4. 验收试点版本

#### 4.1 验证更新源清单和公开附件

此检查用于发布验收。脚本从更新源 URL 下载清单，核对签名和预期版本，再下载并校验清单引用的全部公开附件。[清单样例](README.zh-CN.md#清单样例)展示了四个 SHA-256 摘要和一个 OTA 签名。从仓库根目录运行，环境需有 Python 和 `cryptography`。通过独立的可信途径获取验签公钥文件，使用发布人员记录的版本号。命令无需 CNB 令牌。针对当前 Windows 和 RK3568 发布，通过后应看到四行 `Verified`。

在 Windows 上使用 PowerShell。验证稳定版时，将 `$channel` 设为 `stable`，并填写对应版本号。

```powershell
# 指定公开更新源地址，供脚本下载签名清单。
$channel = 'pilot'
$feed = "https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-$channel/manifest.json"
# 填写独立获取的公钥，以及预期版本号。
$verify = @{
    key = '<trusted-ota-public-key-pem-path>'
    version = '<release-version>'
}
# 整理成可复用的脚本参数，供更新源和本地安装包验证使用。
$verifyArgs = @('--key', $verify.key, '--version', $verify.version)
# 验证清单签名，并按清单核对所有公开文件的大小和摘要。
python -B scripts/release/verify-ota-release.py --feed $feed @verifyArgs
```

在盒子上使用 Linux shell。验证稳定版时，将 `channel` 设为 `stable`，并填写对应版本号。后续初始配置会用到这些变量。

```sh
# 选择更新源，再根据更新源标识生成签名清单地址。
channel='pilot'
feed="https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-$channel/manifest.json"
# 填写发布人员提供的版本号。
release_version='<release-version>'
# 指定独立于发布文件取得的可信公钥 PEM 路径。
public_key='<trusted-ota-public-key-pem-path>'
# 从盒子验签，并验证公开发布文件是否与清单一致。
python3 -B scripts/release/verify-ota-release.py --feed "$feed" \
  --key "$public_key" --version "$release_version"
```

验证已保存的清单和对应的公开附件时，用 `--manifest <signed-manifest-path>` 替换 `--feed`。

#### 4.2 实机验收

在实际设备上按[试点验收清单](#试点验收和故障检查)测试安装和更新。验收通过后再发布稳定索引。

### 5. 发布稳定索引

真实设备试点通过后，在本地 PowerShell 中运行以下命令。使用通过验收的版本号。如果换了终端，先重新设置私钥路径、发布令牌和 `$releaseVersion`。脚本核验试点索引与版本 Release 中的清单完全一致，再将同一份签名清单原样发布到 `ota-stable`。发布后再[验证稳定更新源](#41-验证更新源清单和公开附件)。

```powershell
# 核验已发布的试点产物，再将现有签名清单原样发布到 ota-stable。
./scripts/release/Invoke-OtaRelease.ps1 -Channel Stable -Version $releaseVersion
```

## 阶段 2A：在新电脑和盒子上安装

### 2A.1 安装并连接设备

1. **准备正式安装的稳定版本。** 新电脑和盒子使用已通过试点验收并发布到稳定更新源的同一版本。从发布人员处确认版本号，并通过独立的可信途径取得 OTA 验签公钥。向运维人员取得盒子使用的私有模型网关配置。若所选更新源使用对象存储，请将 `feed` 设为实际使用的 HTTPS 清单地址。配置试点盒子时，将 `channel` 设为 `pilot`，并填写对应版本号。

   在盒子上用 Linux shell 设置第 2 步所需的参数，并在同一个终端继续执行。

   ```sh
   # 指定独立获取的可信公钥，用于验证清单签名。
   public_key='<trusted-ota-public-key-pem-path>'
   # 选择更新源，再根据更新源标识生成签名清单地址。
   channel='stable'
   # 填写预期版本，以便核对清单。
   release_version='<release-version>'
   feed="https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-$channel/manifest.json"
   # 指定盒子包文件名和下载地址。
   artifact_base="https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/v$release_version"
   bundle="ClawBox-$release_version-rk3568.tar.gz"
   gateway_config='<private-model-gateway-config-path>'
   # 盒子出厂序列号、日志上报 HTTP 或 HTTPS 地址和原始令牌。
   diagnostics_endpoint='<log-upload-endpoint>'
   box_serial='<factory-box-serial>'
   diagnostics_token='<box-specific-diagnostics-token>'
   ```

2. **对盒子执行一次初始配置。** 使用受支持的干净 RK3568 镜像并校准时间。镜像需包含 RK3568 驱动、支持 D-Bus、GLib 和 cryptography 的 Python、支持回环端口转发的 OpenSSH，以及 NetworkManager、BlueZ 和 Avahi。从盒子的源码检出目录运行，沿用第 1 步设置的 Linux 变量，并使用运维人员准备的私有网关配置。初始配置脚本按签名清单验证下载的应用包，并启动网络服务、模型网关、日志上报服务和 OTA 更新器。

   初始化前，在日志接收服务登记 `source=box`、`sourceId=<factory-box-serial>`，并为盒子分配独立的日志上报令牌。在代码块开头填写网关配置路径、序列号、日志上报地址和该盒子的原始令牌，再在盒子上用 Bash 执行。请通过私有运维脚本或配置系统提供实际令牌，避免将其留在终端历史中。脚本会写入设备身份文件、日志上报配置和仅 root 可读写的令牌文件。四项服务都启动后，应输出四行 `active`。随后在接收服务确认该序列号的日志上报请求已被接受。[日志上报指南](../diagnostic_logs/README.zh-CN.md)

   ```bash
   # 任一命令出错即停止，避免下载或校验失败后继续配置。
   set -e
   set +x

   # 为清单和盒子应用包创建临时目录。
   board_stage=$(mktemp -d)
   # 通过 HTTPS 保存更新源清单，使用前先在本地验证。
   curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
     --output "$board_stage/manifest.json" "$feed"
   # 将匹配版本的 RK3568 盒子应用包下载到同一目录。
   curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' \
     --output "$board_stage/$bundle" "$artifact_base/$bundle"
   # 验签并确认目标版本，再核对本地盒子包的大小和摘要。
   python3 -B scripts/release/verify-ota-release.py --manifest "$board_stage/manifest.json" \
     --key "$public_key" --version "$release_version" \
     --bundle "$board_stage/$bundle"
   # 以管理员权限安装已验证的盒子包，并配置更新源、公钥和网关。
   # 将更新源标识和清单 URL 写入盒子的 /etc/clawbox-ota/feed.json。
   printf '%s\n' "$diagnostics_token" |
     sudo python3 -B scripts/board/bootstrap-ota.py --channel "$channel" --feed "$feed" \
       --manifest "$board_stage/manifest.json" --bundle "$board_stage/$bundle" \
       --key "$public_key" --gateway-config "$gateway_config" \
       --box-serial="$box_serial" --diagnostics-endpoint="$diagnostics_endpoint" --diagnostics-token-stdin
   unset diagnostics_token
   # 检查网络、网关、日志上报和 OTA 更新器是否运行。
   for unit in clawbox-network.service quantum-model-gateway.service quantum-diagnostics.service clawbox-ota.service; do
     systemctl is-active "$unit"
   done
   # 查看本次启动的近期服务日志，检查是否有启动错误。
   sudo journalctl -u clawbox-network.service -u quantum-model-gateway.service -u quantum-diagnostics.service -u clawbox-ota.service -b --no-pager -n 80
   ```

3. **在 Windows 上安装。**

   **3.1 下载安装包。** 打开发布或运维人员提供的官方下载链接，下载与盒子版本一致的 Windows `.exe` 安装包。

   **3.2 校验本地安装包（可选）。** 发布或运维人员可在分发、离线安装或恢复旧版本前，用签名清单核对手头这个 `.exe` 的大小和 SHA-256。双击安装前，从仓库根目录运行以下命令。沿用[发布校验步骤](#41-验证更新源清单和公开附件)中的 `$feed` 和 `$verifyArgs`，填写安装包对应的更新源和版本。

   ```powershell
   $installer = '<downloaded-windows-installer-path>'
   python -B scripts/release/verify-ota-release.py --feed $feed --installer $installer @verifyArgs
   ```

   如果更新源已指向其他版本，将 `--feed $feed` 换成 `--manifest '<signed-manifest-path>'`。校验成功会输出 `Verified windows-x64/installer`。

   **3.3 运行安装包。** 双击 `.exe` 安装。

4. **连接盒子并使用 OTA。** 安装完成后，在 Quantum Harness 中打开 **更多 → 连接盒子**，通过以太网或蓝牙配对，按需完成 Wi-Fi 配置，然后检查模型发现和流式对话。后续升级时，打开 **更多 → 连接盒子 → 应用更新**，选择 **检查更新**。如果有符合条件的版本，再选择 **安装更新**。保持桌面应用打开以查看进度。

   配对后，Windows 会自动获取盒子的日志上报凭据并直接上报。请在推广盒子和 Windows 版本前，先部署兼容的日志接收服务。[Windows 日志上报配置](../diagnostic_logs/README.zh-CN.md#配置-windows-桌面端)

## 阶段 2B：在已安装的设备上重新部署

### 部署新版

在盒子本地控制台操作，使用与 OTA 发布版本匹配的源码检出目录。此流程用于两个应用服务均已启用且正在运行的盒子，也适用于已按 `bootstrap-ota.py` 的目录结构安装旧版 OTA 更新器的盒子。需要替换 OTA 更新器本身时使用本流程。开始前退出所有已配对电脑上的 Quantum Harness，完成重新部署后再打开。

**从日志上报功能加入前的 OTA 版本升级时，必须执行本阶段。** 旧版更新器会拒绝包含日志上报模块的 RK3568 应用包。重新部署会安装兼容的 OTA 更新器和 `quantum-diagnostics.service`。重新配对后，后续应用更新使用阶段 3。

重新部署会保留操作系统、SSH 主机密钥、NetworkManager 的 Wi-Fi 配置、盒子身份、日志上报配置、令牌和待上传日志，并重新创建 OTA 和配对状态。开始前先保存可恢复的磁盘镜像。如果操作系统缺少所需的驱动或依赖，请使用干净镜像。重新部署流程尚未在实体盒子上验证。

1. **准备并验证签名发布包。** 将源码检出到旧应用目录之外，在仓库根目录运行 `sudo bash`，进入管理员 Bash。按发布人员的要求将 `channel` 设为 `pilot` 或 `stable`，并填写对应版本号。若在部署前更改更新源，请重新运行准备命令。将可信公钥放在旧应用目录之外。命令会将现有网关配置复制到私有下载目录。如果运维人员提供了新配置，请修改 `gateway_config`。如果所选更新源的清单由腾讯云 COS 托管，把 `feed` 改为实际使用的 HTTPS 清单地址，`artifact_base` 继续使用 CNB 的版本 Release 地址。如果盒子首次配置日志上报，请先在接收服务登记出厂序列号，再填写下面的序列号、接收地址和原始令牌。阶段 2B 的命令块在同一个终端按顺序执行，每段成功后再继续。

   在盒子上用 Linux shell 设置第 2 步所需的参数，并在同一个终端继续执行。

   ```bash
   set +x
   # 选择更新源并根据更新源标识生成签名清单地址。
   channel='<pilot-or-stable>'
   release_version='<release-version>'
   public_key='<trusted-ota-public-key-pem-path>'
   feed="https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-$channel/manifest.json"
   # 根据版本生成盒子包文件名和下载地址。
   bundle="ClawBox-$release_version-rk3568.tar.gz"
   artifact_base="https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/v$release_version"
   gateway_config='/var/lib/quantum-harness/model-gateway.json'
   # 盒子出厂序列号、日志上报 HTTP 或 HTTPS 地址和原始令牌。已配置日志上报的盒子沿用现有值，无需重新赋值。
   diagnostics_endpoint='<log-upload-endpoint>'
   box_serial='<factory-box-serial>'
   diagnostics_token='<box-specific-diagnostics-token>'
   ```

   ```bash
   # 创建私有目录保存下载文件。
   stage=$(mktemp -d /root/clawbox-ota-stage.XXXXXX)
   (
     # 任一检查或下载失败时立即停止准备。
     set -e
     case "$channel" in
       pilot|stable) ;;
       *) printf '%s\n' 'Set channel to pilot or stable.' >&2; exit 1 ;;
     esac
     # 确认私有下载目录已经创建。
     test -d "$stage"
     # 在停止旧服务前检查硬件和 Python 依赖。
     grep -aqzFx 'rockchip,rk3568' /proc/device-tree/compatible
     /usr/bin/python3 -B -c 'import dbus, gi, cryptography'
     # 确认公钥、网关配置和现有 SSH 主机密钥可读。
     test -r "$public_key"
     test -r "$gateway_config"
     test -r /etc/ssh/ssh_host_ed25519_key
     # 移动旧目录前，先复制网关配置供初始配置使用。
     install -m 600 -- "$gateway_config" "$stage/model-gateway.json"
     # 通过 HTTPS 下载所选更新源的清单和该版本的盒子包。
     curl -fsSL --proto '=https' --proto-redir '=https' -o "$stage/manifest.json" "$feed"
     curl -fsSL --proto '=https' --proto-redir '=https' -o "$stage/$bundle" "$artifact_base/$bundle"
     # 验证清单签名，并按清单校验本地盒子包。
     /usr/bin/python3 -B scripts/release/verify-ota-release.py --manifest "$stage/manifest.json" \
       --key "$public_key" --version "$release_version" \
       --bundle "$stage/$bundle"
     printf '%s\n' "$channel" "$feed" > "$stage/verified-feed"
   )
   ```

2. **备份现有安装并执行 OTA 初始配置。** 命令会检查安装目录和服务单元。已配置 OTA 的盒子还会检查更新器是否已结束当前操作。如果检查失败且尚未输出备份路径，请先处理报告的问题。记下输出的备份路径。如果后续命令失败，使用下方的回滚命令。迁移会保留管理员 SSH 密钥，并清理旧的 ClawBox 配对条目，以便电脑重新配对。

   首次配置日志上报时，此步骤使用第 1 步填写的变量，并在停止服务前检查输入。重新部署后，若已启用日志上报，请在接收服务确认该序列号的请求已被接受。

   ```bash
   (
     set -e
     umask 077
     set +x
     cmp -s -- "$stage/verified-feed" <(printf '%s\n' "$channel" "$feed") ||
       { printf '%s\n' '请先重新运行阶段 2B 的准备命令。' >&2; exit 1; }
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

3. **安装匹配的 Windows 版本并验证。** 备份 Windows 应用数据和工作区。从发布或运维人员提供的官方链接下载 `.exe` 并双击运行。覆盖安装同一安装标识的 Quantum Harness Next 时，先退出应用。较早的 WPF 应用使用独立安装标识，应用数据不会自动迁移。重新配对电脑，确认桌面端和盒子的版本一致，并测试模型发现和流式对话。验证通过前保留备份。[Windows 安装和更新说明](../development/harness-next.md)

### 新版部署失败后恢复旧安装

在盒子本地控制台的管理员 Bash 中运行。将 `backup` 设为重新部署时输出的完整路径。如果已开始初始配置，命令会把新安装的文件移入备份目录供排查，然后恢复旧文件、SSH 授权和记录的服务状态。原先已配置 OTA 的盒子也会恢复旧更新器和恢复服务。此命令块执行一次。如果中途出错，保留备份并使用磁盘镜像恢复，或检查当前文件状态后再重试。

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

如需使用干净镜像切换，请恢复或烧录受支持的 RK3568 镜像，再按[阶段 2A 的首次安装步骤](#阶段-2a在新电脑和盒子上安装)操作。验证新安装前保留旧磁盘镜像。

## 阶段 3：应用内 OTA 更新与故障排查

从日志上报功能加入前的 OTA 版本升级时，请先执行[阶段 2B](#阶段-2b在已安装的设备上重新部署)。

应用内更新由已配对且与盒子保持连接的电脑发起。两端都需要更新时，Windows 先下载并验证安装包。随后，盒子准备并安装应用包，检查服务状态，启用失败时执行回滚。盒子报告更新成功且目标版本运行正常后，Windows 才会安装更新。如果任一端的版本高于更新源提供的版本，应用将停止更新并显示已安装版本和可用版本。

正常使用要求两端版本一致，因此其他已配对电脑可能暂时失去访问权限。如果某台电脑无法连接盒子并读取其版本号，请向运维人员确认盒子的当前版本，并获取对应版本的官方下载链接。下载安装包后双击运行。回滚和运维恢复流程见[试点验收和故障检查](#试点验收和故障检查)和[OTA 更新策略](README.zh-CN.md)。

### 试点验收和故障检查

- 用签名清单验证初始 Windows 安装包，在两台电脑安装并分别与盒子配对。发布较新的试点版，测试仅更新 Windows、仅更新盒子和两端一起更新。
- 验证 BLE 发现和配对、Wi-Fi 设置、模型发现及流式对话。检查第二台电脑是否会暂时失去访问权限，并测试启用新版本时断线重连。
- 使用缓存安装包测试 HTTP 范围差分下载，并验证无缓存时回退到完整下载。确认更新源版本低于任一端的已安装版本时不会提供更新。测试启动失败或断电后的回滚。
- 在首次安装或重新部署后，以及完成应用内更新后，确认日志接收服务收到盒子和两台已配对 Windows 电脑的新事件。按盒子序列号核对盒子事件，按各电脑的安装 UUID 核对桌面事件。即使 OTA 显示成功，也要单独验证日志上报。若未收到事件，请检查上报状态及盒子的 `quantum-diagnostics.service` 日志。[日志上报指南](../diagnostic_logs/README.zh-CN.md)

启用失败时，检查保留的更新状态和两个应用服务的日志。如果回滚也失败，须由运维人员恢复后再发起更新。Debian 系统镜像、内核和驱动按各自的维护流程处理。

在桌面应用中发起更新后，从盒子的 Linux shell 运行以下命令。状态文件记录最近一次更新结果，日志包含更新、服务启动和恢复信息。

```sh
# 读取保留的更新结果，查看目标版本和最近阶段。
sudo cat /var/lib/clawbox-ota/status.json
# 查看本次启动的更新器、应用和日志上报服务日志。
sudo journalctl -u clawbox-ota.service -u clawbox-network.service -u quantum-model-gateway.service -u quantum-diagnostics.service -b --no-pager -n 100
```

## 附录 A：通过 CNB 网页发布

CNB 提供自定义按钮功能。[`.cnb/web_trigger.yml`](../../.cnb/web_trigger.yml) 在私有源代码仓库的 `main` 分支定义了 **Publish OTA pilot** 和 **Promote OTA to stable** 两个按钮，点击时只需填写版本号 `OTA_VERSION`。[`.cnb.yml`](../../.cnb.yml) 定义点击后执行的任务，分别用 `-Channel Pilot` 和 `-Channel Stable` 调用同一个 `scripts/release/Invoke-OtaRelease.ps1`。推送代码不会触发这两项任务。[CNB 手动触发流水线文档](https://docs.cnb.cool/zh/build/web-trigger.html)

`.cnb.yml` 用 `clawbox-ota-windows` 标签选择执行任务的 Windows 运行器。运行器是安装在 Windows 电脑或虚拟机上、负责接收 CNB 任务并启动 PowerShell 的程序。浏览器负责提交任务，脚本在 CNB 分配的运行器上执行。[CNB 触发规则](https://docs.cnb.build/zh/build/trigger-rule.html)

启用网页发布前，需要单独准备带该标签的 Windows 运行器，安装与手动发布相同的工具，并在任务环境中提供 `QUANTUM_CNB_RELEASE_TOKEN` 和 `QUANTUM_OTA_SIGNING_KEY_PATH`。令牌需要公开发布仓库的 Release 读写权限，私钥路径需要指向任务能读取的仓库外 PEM 文件。自定义更新源时，也要给任务提供对应的环境变量和工具。这两个 YAML 文件没有提供凭据值，也无法确认是否已有可用的运行器。凭据通过受保护的任务环境提供。

1. 在私有源代码仓库的 `main` 分支详情页点击 **Publish OTA pilot**，输入新版本号。
2. 按正文[验收试点版本](#4-验收试点版本)。
3. 点击 **Promote OTA to stable**，输入同一版本号，再[验证稳定更新源](#41-验证更新源清单和公开附件)。

## 附录 B：切换已安装盒子的更新源

任选一种方法。已确认更新源地址时，可用简版快速切换。需要先验签并保留原配置时，请用完整版。

### 简版：手动切换

退出所有已配对电脑上的 Quantum Harness，并等待当前 OTA 更新结束。然后在盒子上以管理员权限编辑 `/etc/clawbox-ota/feed.json`。要切换到默认的 CNB 试点更新源，请保存以下内容。要切回稳定更新源，将标识改为 `stable`，并将地址中的 `ota-pilot` 改为 `ota-stable`。

```json
{
  "channel": "pilot",
  "url": "https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-pilot/manifest.json",
  "state_schema": 1
}
```

重启更新器并确认它正在运行。随后在桌面应用中选择 **检查更新**，确认可以读取所选更新源。

```bash
sudo systemctl restart clawbox-ota.service
systemctl is-active clawbox-ota.service
```

### 完整版：验签并备份后切换

退出所有已配对电脑上的 Quantum Harness，等待当前 OTA 更新结束。在盒子本地控制台执行 `sudo bash`，进入管理员 Bash。将下方的 `channel` 设为 `pilot` 或 `stable`。如果使用自定义更新源，请将 `feed` 设为对应 Windows 安装包为所选更新源使用的 HTTPS 清单地址。

命令会使用盒子现有的 OTA 公钥验证目标清单，备份当前配置，然后重启更新器。记下输出的备份路径。打开与盒子版本匹配的桌面应用，选择 **检查更新**，确认可以读取所选更新源。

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

要恢复原更新源，请等待当前 OTA 更新结束，将下方占位符替换为输出的备份路径，再在管理员 Bash 中运行。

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
