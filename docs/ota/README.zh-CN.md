# ClawBox OTA 更新策略

[English](README.md) · [OTA 操作指南](operation-guidence.zh-CN.md)

ClawBox 的每个 OTA 版本包含两个可独立安装的配套软件包。首个版本覆盖 Windows 上的 Quantum Harness，以及 RK3568 盒子上的 `clawbox-network` 和 `quantum-model-gateway` 服务。Debian 系统镜像、内核和驱动程序需要单独制定维护和恢复方案。

**更新源**（也叫「更新渠道」，简称「渠道」）是设备通过固定 HTTPS 地址读取的更新索引。ClawBox 提供试点和稳定两个更新源。

用户在已连接盒子的 Windows 桌面端发起应用内更新。更新程序将盒子和桌面端更新到所选更新源提供的最新签名版本。两端都需要更新时，先更新盒子。两端的发布版本号必须一致才能正常使用。其他已配对的电脑可能会暂时失去访问权限，直到完成更新。

## 当前状态

仓库已包含 OTA 更新程序、出厂配置脚本和发布脚本。发布人员可以在本地 PowerShell 中运行脚本，也可以在配置好执行环境后从 CNB 网页触发同一个脚本。当前 Windows 安装包未进行代码签名。转为稳定版前，需通过预定的 CNB 更新源和实际 RK3568 硬件验证签名试点版本。[OTA 操作指南](operation-guidence.zh-CN.md)

## 目录

- [开始使用](#开始使用)
- [发布版本](#发布版本)
  - [发布仓库和 HTTPS 存储](#发布仓库和-https-存储)
  - [软件签名与校验机制](#软件签名与校验机制)
- [安装更新](#安装更新)
- [测试与恢复](#测试与恢复)
- [待办](#待办)
- [附录：Windows 打包选项](#附录windows-打包选项)

## 开始使用

### 出厂配置

目前没有需要迁移的已部署盒子。为首批盒子安装由 OTA 管理的完整应用版本，并配置按需启动的更新服务、可信的验签公钥和 HTTPS 更新源。记录初始发布版本号和持久化状态的结构版本。SSH 身份、配对记录、Wi-Fi 设置和网关凭据应存放在版本化代码目录之外。旧版原地迁移脚本中的精确文件哈希仅适用于该脚本。OTA 通过软件包哈希验证下载，并单独检查硬件和持久化状态是否兼容。[旧版盒子迁移脚本](../../scripts/board/install-quantum-services.py)

发布对应的 Windows 安装包。安装后的应用提供更新按钮和进度界面。[桌面端发布流程](../development/harness-next.md#quantum-品牌安装包)

## 发布版本

### 发布仓库和 HTTPS 存储

源代码和构建配置保存在私有 CNB `claw-box` 仓库中。当前发布脚本固定使用公开 CNB 仓库 `quantum.intelligence/claw-box-releases` 分发产物。公开仓库的 Git 内容仅包含公开的 README 和发布说明，使 CNB 根据标签生成的源码归档也只包含公开内容。软件包和元数据作为 CNB Release 附件上传。发布脚本使用受保护的发布和签名凭据。公开附件允许匿名下载，两端的更新程序均无需 CNB 令牌。[CNB 发布权限](https://docs.cnb.cool/en/guide/role-permissions.html#release-version)

#### 普通版本 Release 存放软件包

在 CNB 的公开发布仓库中，每个软件版本对应一个普通 Release，例如 `v1.5.0`。该 Release 存放四个软件附件和该版本的签名清单。发布脚本先创建或复用这个 Release，再上传并验证附件。

| 版本 Release 的附件 | 用途 |
| --- | --- |
| `QuantumHarness-1.5.0-Setup.exe` | Windows NSIS 安装包，用于手动安装和更新。 |
| `QuantumHarness-1.5.0-Setup.exe.blockmap` | 记录数据块的位置和校验值，供桌面端更新程序选择安装包中的字节范围。 |
| `latest.yml` | 本次发布的 Windows 更新元数据。试点与稳定更新源可引用同一份文件。 |
| RK3568 应用包 | 盒子上两个应用服务的版本化软件包。 |
| `manifest.json` | 该版本唯一的签名清单。更新源指向该版本时，提供字节完全一致的副本。 |

#### 两个固定更新源各存一份签名清单

默认由 CNB 托管时，两个更新源分别使用固定名称的特殊 Release。各自的签名 `manifest.json` 记录当前开放的版本，并指向普通版本 Release 里的四个软件附件。发布新版本时，脚本复用这两个特殊 Release，并在对应的更新源替换清单。

| 固定更新源 Release | 完整附件列表 | 给哪些设备使用 |
| --- | --- | --- |
| `ota-pilot` | 仅签名 `manifest.json` | 试点设备先安装和验证新版本。 |
| `ota-stable` | 仅签名 `manifest.json` | 日常使用的设备在试点验收通过后才看到新版本。 |

用户在已配对的 Windows 应用里点击 **检查更新** 时，应用按所连接盒子的更新源读取对应的固定地址。普通 Release 的版本号会随发布变化，固定的更新源地址让应用无需事先知道下一个版本号。两个独立的索引让试点和稳定设备在同一时间可以看到不同的版本。

#### 清单版本与历史设计

格式 3 为每个版本签发一份不设有效期的清单，发布后清单和附件都保持原样。更新源只能前进到更高的软件版本。设备以已安装版本和本更新源已接受的最高版本为下限。首次安装或恢复出厂时，使用已验收的版本。设备依赖所配置的 HTTPS 地址获取当前清单。

旧版格式 2 用 `pilotSequence` 和 `stableSequence` 分别给两个更新源的清单排序，使设备能区分同一软件版本重新签发的清单。`pilotExpiry` 和 `stableExpiry` 则限制已签名旧清单的可用时间，即使设备从未见过新版也会拒绝过期清单。这四个发布参数已停用。

#### 发布顺序

**必须先发布普通版本 Release 的四个软件附件和签名清单，再更新更新源索引。** 这样，设备读到新索引时，清单列出的下载地址已经可用，后续稳定晋升也能核对同一份签名清单。

1. **上传并验证版本附件。** 先把四个软件附件上传到 `v1.5.0`，确认它们可匿名下载，且大小和摘要符合签名清单。再把签名 `manifest.json` 上传到同一版本 Release，从公开 URL 下载并核对其内容。
2. **发布试点索引。** 再将 `manifest.json` 发布到 `ota-pilot`，让试点设备发现 `v1.5.0`，并在真实设备上验证安装、更新和回滚。
3. **发布稳定索引。** 试点通过后，将 `v1.5.0` 中同一份签名 `manifest.json` 原样发布到 `ota-stable`。签名和四个附件保持原样。

已经发布的附件应继续通过原 URL 提供下载。若更新源清单改由腾讯云 COS 托管，仍保留两个固定的更新源地址，附件依然存放在 CNB 的普通版本 Release 中。[操作命令与更新源地址](operation-guidence.zh-CN.md#阶段-1从源代码到-ota-更新源)

### 软件签名与校验机制

每份新发布清单有 **4 个 SHA-256 摘要和 1 个 Ed25519 签名**。4 个摘要分别对应 Windows 安装包、安装包的 blockmap、Windows 更新元数据（`latest.yml`）和 RK3568 盒子应用包。每个文件条目还记录下载地址和大小。发布脚本用 OTA 私钥签署清单正文，4 个摘要都在签名覆盖范围内。Windows 安装包和盒子应用包都没有独立的 OTA 签名。这里统计的是发布清单中的字段。Electron 使用的 SHA-512 校验值和 OTA 控制请求的签名另行计算。

**签名输入**是固定前缀 `clawbox-ota-manifest-v1`、一个零字节和 `payload` 解码后的原始字节，按此顺序拼接。设备验签时直接使用解码后的字节，无需重新生成 JSON。

- **摘要（SHA-256）**用来核对下载的文件内容是否与记录一致。任何人都可以计算摘要，无需密钥。
- **签名（Ed25519）**用来确认这份清单由持有 OTA 私钥的发布方签署。桌面端和盒子先用可信公钥验签，再用清单里的摘要核对各自下载的文件。

同一版本从试点发布到稳定更新源时，发布脚本原样复制已经验收的签名清单。两个更新源提供的文件字节完全一致。

#### 清单样例

发布后的 `manifest.json` 外层只有以下两个字段。示例中的值是占位文字，实际值都是 Base64 字符串。

```json
{
  "payload": "<Base64 编码的清单正文>",
  "signature": "<Base64 编码的 Ed25519 签名>"
}
```

简化的正文 `{"format":3}` 的 Base64 编码是 `eyJmb3JtYXQiOjN9`。64 字节全零值的编码是 `AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA==`，仅用来展示签名字段的编码格式。发布文件的正文和签名由发布脚本生成。

将 `payload` 做 Base64 解码，就能看到下面的正文结构。版本号、地址、大小和摘要均为示例。

格式 3 用平铺列表记录发布文件。每条记录用 `target` 标明适用平台或设备，用 `role` 标明文件用途。同一份清单中两者的组合必须唯一。新增支持目标时，添加该目标所需的文件条目，并让对应更新程序按目标和用途选择文件。已有目标沿用相同字段。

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

每个 OTA 控制请求还携带一个电脑配对签名，覆盖一次性挑战值、操作及适用时的目标版本。盒子用已记录的配对公钥验签，以确认请求权限。SSH 握手单独验证连接双方的身份。

应用内更新会自动验签。首次安装、旧版迁移或手动恢复时，由发布或运维人员[验证安装包](operation-guidence.zh-CN.md#2a1-安装并连接设备)后提供官方下载链接。用户下载安装包并双击运行。Windows 可能按本地策略对未签名的安装包显示警告或阻止运行。

### Windows 差分下载

将 Electron 通用发布源配置为 `useMultipleRangeRequest: false`。对两个公开的 CNB Windows 发布附件各请求一个字节，重定向后均返回 `206 Partial Content`。对 DeepSeek Harness 附件在同一请求中指定两个字节范围时，仅返回第一个范围。桌面端更新程序可以利用新旧 blockmap 和缓存的安装包，从新的 `.exe` 中按需下载发生变化的字节，每次请求一个范围。差分下载不可用时，可回退到下载完整的安装包。[用于测试的 CNB 安装包](https://cnb.cool/cnskycn/deepseek-harness-desktop/-/releases/download/latest/DeepSeek-Harness-Setup-1.4.5.exe) · [Electron Builder 通用发布源选项](https://www.electron.build/docs/api/builder-util-runtime.interface.genericserveroptions/#usemultiplerangerequest)

将试点版本转为稳定版之前，使用预定的 CNB URL，在两个带有签名清单的 ClawBox 发布版本之间测试更新。确认 Windows 和盒子均可匿名下载元数据和软件包，确认有缓存时桌面端仅下载安装包中变化的范围，并验证缓存为空时可以下载完整安装包。

桌面端从签名清单记录的地址下载新版本的 blockmap，核对文件大小和 SHA-256 摘要，再把验证通过的文件交给 Electron Updater。旧版本的 blockmap 仍由 Electron 处理，安装包中的字节范围也由 Electron 直接向存储服务请求。如果新 blockmap 无法下载、超过 16 MiB、无法解析或未通过校验，Electron 会改为下载完整安装包。两种下载方式都要校验最终的安装包。

### 备选托管方案

| 方案 | 适用方式 |
| --- | --- |
| **GitHub Releases** | 如果 Windows 和盒子都能稳定访问 GitHub，可将源代码留在 CNB，将二进制产物发布到独立的公开 GitHub 仓库。Electron 内置 GitHub 发布源支持，盒子更新程序可通过 HTTPS 获取发布附件。[Electron Builder 自动更新](https://www.electron.build/v26/docs/features/auto-update/) · [GitHub 发布下载链接](https://docs.github.com/en/repositories/releasing-projects-on-github/linking-to-releases) |
| **CNB Releases** | 当前方案使用公开发布附件提供匿名下载，并使用 Electron 的通用 HTTPS 发布源。将更新源写入初始安装构建之前，先验证试点与稳定更新源的元数据 URL，以及两端的无人值守下载。[CNB 发布权限](https://docs.cnb.cool/en/guide/role-permissions.html#release-version) · [Electron Builder 通用发布源](https://www.electron.build/docs/publish/) |
| **自有域名下的静态存储** | 由对象存储直接提供文件，使用 `https://updates.example.com/pilot/` 和 `https://updates.example.com/stable/` 等 HTTPS 地址。若需按客户或设备限制访问，可通过身份验证服务签发短时有效的下载链接。 |

## 安装更新

### 更新规则

- **发起更新前必须保持连接。** 用户从 Windows 发起更新。桌面端必须能通过配对建立的 SSH 连接读取盒子的发布版本号和更新状态。电脑尚未配对或盒子离线时，无法发起应用内更新。
- **正常使用要求两端发布版本号一致。** 启动和重新连接时检查版本。版本不一致时，仍可读取版本号、发起更新和查询状态，让桌面端可以提示并跟踪更新。更新盒子前，应提示其他已配对电脑可能暂时失去访问权限，直到这些电脑完成更新。
- **以所选更新源提供的最新签名版本为目标。** 仅更新低于目标版本的组件。如果任一端的已安装版本高于更新源中的目标版本，则停止并显示两端的已安装版本和更新源版本。从试点更新源切换到稳定更新源、撤回发布版本或手动安装较新的构建都可能出现这种情况。

| 桌面端 | 盒子 | 更新源最新版本 | 操作 |
| --- | --- | --- | --- |
| 1.4 | 1.5 | 1.5 | 仅更新 Windows。 |
| 1.5 | 1.4 | 1.5 | 仅更新盒子。 |
| 1.4 | 1.5 | 1.6 | 先将盒子更新到 1.6，再将 Windows 更新到 1.6。 |
| 1.5 | 1.5 | 1.6 | 先将盒子更新到 1.6，再将 Windows 更新到 1.6。 |

### 更新流程

1. **检查更新。** 读取两端的已安装版本号，通过 HTTPS 获取并验证更新源元数据，再显示目标版本和将要更新的组件。
2. **开始安装所选版本。** 用户选择 **安装更新** 后，如果 Windows 需要更新，先下载并验证 Windows 安装包。如果盒子也需要更新，完成 Windows 安装包的下载和验证后再启动盒子更新。桌面端通过配对建立的 SSH 连接发送所选发布版本号。盒子上的按需更新程序独立验证签名元数据、硬件和状态要求以及软件包完整性，随后准备完整应用版本。盒子更新程序负责执行安装。
3. **显示进度并启用盒子新版本。** 盒子每次只运行一个更新任务，任务可脱离 SSH 会话继续执行。桌面端显示下载、验证、重启、健康检查和回滚进度。正在处理的请求结束后，盒子以原子方式切换到已准备的新版本，重启两个服务并执行本地检查。盒子保留上一个已知可用版本及更新状态。
4. **完成 Windows 更新。** 启动已验证的 Windows 安装包前，确认盒子可以访问且正在运行目标版本。如果盒子刚完成更新，必要时重新连接，并通过保留的更新状态确认更新成功且服务健康。如果盒子更新仍在进行、失败或已回滚，Windows 保持当前版本。Windows 更新后，重新连接并确认两端发布版本号一致，且网关能够响应。

## 测试与恢复

### 健康检查、回滚和发布验证

- **在盒子上**确认两个服务都已启动、BLE 广播正常、网络服务健康，且本地网关无需访问上游模型也能响应。保留既有配对记录和 Wi-Fi 设置。发起更新的桌面端应验证能否通过原有配对重新连接。
- **回滚时**，如果启用新版本后的检查失败，则恢复盒子上一个已知可用版本。持久化状态迁移必须保证该版本仍可运行。如果盒子回滚时桌面端已更新到较新版本，显示 **需要更新**。有符合条件的版本时，使用同一套联网更新流程恢复。
- **如果 Windows 应用无法连接盒子并读取其版本号**，用户需要手动更新应用。新电脑无法配对，或已配对电脑因版本不兼容而在盒子更新后无法重连时，可能出现这种情况。向运维人员获取与盒子当前版本匹配的官方下载链接，下载安装包并双击运行，然后重新打开应用并连接盒子。
- **转为稳定版之前**，用实际硬件和版本一致的两端进行验收，包括新电脑的 BLE 发现和配对、Wi-Fi 配置、模型发现和流式对话。还要测试两台已配对电脑的版本不一致场景、仅更新盒子、仅更新桌面端、两端一起更新、连接中断、服务重启失败后回滚，以及更新源版本低于已安装版本的情况。

## 待办

- [ ] 获取公开受信任的 Windows Authenticode 代码签名凭据。在 CI 中为安装包签名并加盖时间戳，在桌面更新程序中验证预期发布者，并在全新电脑上测试手动安装。

- [ ] 明确支持的 RK3568 盒子上的 Debian 安全补丁、内核和驱动修复以及基础镜像升级由谁负责。为可能影响启动或网络访问的改动编写手动维护和恢复流程。首个 OTA 版本仅覆盖应用更新。

## 附录：Windows 打包选项

- **`--unsigned`** 是上游子模块中 Windows 打包入口 [`package-target.ts`](../../src/Quantum.Harness.Upstream/apps/desktop/scripts/package-target.ts) 的命令行参数。ClawBox 构建试点安装包时会自动传入它，生成没有 Authenticode 签名的安装包。OTA 发布任务仍会签署发布清单，清单记录安装包的大小和 SHA-256 摘要。[ClawBox Windows 打包脚本](../../scripts/release/Publish-HarnessNext.ps1)
- **`PACKAGE_WINDOWS_COMPRESSION_LEVEL`** 是上游 Windows 打包工作流的可选构建环境变量，支持 `3` 或 `7`。如果要指定 `7`，在运行试点发布命令的 PowerShell 会话中设置 `$env:PACKAGE_WINDOWS_COMPRESSION_LEVEL = '7'`。ClawBox 的 CNB 任务目前未设置此变量。[上游 Windows 打包工作流](../../src/Quantum.Harness.Upstream/.github/workflows/windows-package.yml)
- **未签名构建的压缩设置**。打包程序会验证并应用压缩覆盖值。显式选择打包预设时，采用其中的非机密默认设置。未设置覆盖值或压缩级别时，默认使用 `3`。试点转为稳定时沿用原来的安装包，无需重新压缩。[ClawBox 品牌构建配置](../../src/Quantum.Brand/apply.py)
