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
| 3. 签名并验证 | 用 Authenticode 对 Windows 安装包签名，用 OTA 密钥对盒子应用包摘要和试点清单签名。清单记录发布版本、渠道、序号、到期时间、硬件和状态结构版本，以及各软件包的 URL、大小和 SHA-256 摘要。 |
| 4. 上传版本化产物 | 将四个版本化附件上传到独立的公开 CNB 发布仓库。下载公开附件并核对哈希，确认它们与清单一致。 |
| 5. 发布试点更新源 | 附件可下载后，将签名的试点清单上传到试点更新源。重新下载清单确认发布结果。 |
| 6. 验收试点版本 | 从 Windows 和盒子验证匿名下载，并用两个签名版本在实际硬件上测试安装和更新。 |
| 7. 转为稳定版 | 发布新的签名稳定渠道清单，使用独立的序号和到期时间，指向试点验收通过的同一批产物。发布后验证稳定更新源。 |

运行器和签名凭据的配置见[发布操作手册](../development/ota-release.md)。发布脚本会在构建时初始化固定版本的上游子模块。源代码仓库保持私有，设备通过 HTTPS 获取公开更新源和附件，无需 CNB 令牌。

### 发布文件

| 文件 | 存放位置和用途 |
| --- | --- |
| 签名的 Windows `.exe` | 位于 `v1.5.0` 等版本标签下，用于首次安装 Windows 应用或手动恢复。 |
| 对应的 `.exe.blockmap` | 位于同一版本标签下。Electron 在安装包缓存可用时使用它进行差分下载。 |
| `latest.yml` | 位于同一版本标签下，包含该版本的 Electron Windows 更新元数据。两个渠道均可引用同一文件。 |
| `ClawBox-1.5.0-rk3568.tar.gz` | 位于同一版本标签下，包含 `clawbox-network` 和 `quantum-model-gateway` 的应用代码。签名的软件包摘要记录在清单中。 |
| `manifest.json` | 每个渠道的更新源 URL 各提供一份签名文件，指向对应且发布后保持不变的版本化附件。 |

默认更新源地址

- 试点渠道：[ota-pilot/manifest.json](https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-pilot/manifest.json)
- 稳定渠道：[ota-stable/manifest.json](https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-stable/manifest.json)

如果 CNB 的渠道 URL 验收未通过，可通过腾讯云 COS 的 HTTPS 地址提供渠道清单。版本化软件包仍存放在 CNB。打包 Windows 安装包或配置盒子前，先确定两个更新源 URL。

### 上传并转为稳定版

在私有 CNB 仓库的 `main` 分支上选择 **Publish OTA pilot**，输入发布版本号、试点发布序号和 UTC 到期时间。任务先上传四个版本化产物，再发布试点清单。如果上传中断，保留原始签名产物目录，并按说明继续发布。[恢复上传步骤](../development/ota-release.md#publish-and-qualify-the-pilot)

试点验收通过后，选择 **Promote OTA to stable**，输入已验收的发布版本号、下一个稳定发布序号和 UTC 到期时间。任务先验证试点清单和公开附件，再发布稳定渠道清单。保留早期版本的附件，供手动恢复和差分更新使用。

### 验证更新源

1. 在 Windows 和盒子上，无需凭据即可打开对应渠道的 HTTPS 地址。确认它指向预期版本，并确认所有版本化附件都可以匿名下载。
2. 在安装了 Python 和盒子端所需依赖的机器上，从仓库根目录运行以下检查。使用配置设备时提供的可信 OTA 验签公钥 PEM 文件，并填写渠道、预期版本和发布序号。转为稳定版后，对稳定更新源重复检查。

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

3. 在 Windows 上检查下载的安装包的 Authenticode 状态，并确认签名证书的主题与预期发布者一致。

   ```powershell
   $signature = Get-AuthenticodeSignature -LiteralPath 'C:\path\to\installer.exe'
   if ($signature.Status -ne 'Valid') { throw "Invalid installer signature ($($signature.Status))" }
   $signature.SignerCertificate.Subject
   ```

4. 在试点硬件上测试仅更新 Windows、仅更新盒子和两端一起更新。检查 BLE 配对、Wi-Fi 配置、模型发现和流式对话。测试有缓存时的差分下载、回退到完整安装包下载、第二台已配对电脑仍运行旧版本、连接中断，以及启动失败或断电后的回滚。[试点验收清单](../development/ota-release.md#publish-and-qualify-the-pilot)

## 在新电脑和盒子上安装

1. **选择渠道和版本。** 常规使用选择已验收的稳定版本，测试设备可使用试点版本。准备签名清单、配套盒子应用包和 Windows 安装包、可信 OTA 验签公钥，以及私有模型网关配置。
2. **对盒子执行一次初始配置。** 从受支持的干净 RK3568 镜像开始，并确保盒子的系统时间正确。在盒子的源代码检出目录中运行初始配置命令。示例使用试点渠道。若使用稳定渠道，请改用稳定渠道的清单和 URL，并传入 `--channel stable`。

   ```sh
   sudo python3 -B scripts/board/bootstrap-ota.py --channel pilot \
     --feed 'https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download/ota-pilot/manifest.json' \
     --manifest /path/to/manifest.json --bundle /path/to/ClawBox-1.5.0-rk3568.tar.gz \
     --key /path/to/clawbox-release-key.pem --gateway-config /path/to/private-model-gateway.json
   ```

3. **在 Windows 上安装。** 验证并运行相同发布版本号的签名安装包。在 Quantum Harness 中打开 **更多 → 连接盒子**。通过以太网或蓝牙配对，按需完成 Wi-Fi 配置，然后检查模型发现和流式对话。
4. **后续版本使用 OTA。** 连接盒子后，打开 **更多 → 连接盒子 → 应用更新**，选择 **检查更新**。如果有符合条件的版本，再选择 **安装更新**。保持桌面应用打开以查看进度。

## 将现有安装切换到 OTA

旧安装需要执行一次手动切换。当前盒子初始配置脚本要求使用干净镜像，并会拒绝已有应用路径或服务单元。用旧脚本安装的盒子当前没有受支持的原地迁移方式。

1. **备份旧环境。** 保留可用于恢复的旧盒子镜像，并安全备份网关配置、SSH 身份、配对记录和网络设置。替换桌面应用之前，备份 Windows 应用数据和工作区。将这些备份用于恢复。当前初始配置脚本不会导入旧状态。
2. **配置干净的盒子镜像。** 使用替代盒子，或在保存恢复镜像后重新刷写现有盒子。按上文执行相同的一次性初始配置，通过 `--gateway-config` 提供所需的网关配置，并准备重新配对电脑。旧盒子脚本和 OTA 初始配置脚本管理不同的文件目录结构。
3. **手动安装匹配的签名 Windows 安装包。** 如果已安装的 Quantum Harness Next 与签名安装包使用同一安装标识，请退出应用后执行覆盖安装。验证通过前保留备份。较早的 WPF 桌面端使用独立的安装标识，应用数据不会自动迁移到 Quantum Harness Next。[Windows 安装和更新说明](../development/harness-next.md)
4. **配对并验证。** 将每台电脑连接到已配置的盒子，确认两端使用相同的发布版本号。在后续版本使用应用内更新前，验证模型发现和流式对话。

## 更新时会发生什么

应用内更新由已配对且与盒子保持连接的电脑发起。两端都需要更新时，Windows 先下载并验证安装包。随后，盒子准备并安装应用包，检查服务状态，启用失败时执行回滚。盒子报告更新成功且目标版本运行正常后，Windows 才会安装更新。如果任一端的版本高于渠道提供的版本，应用将停止更新并显示已安装版本和可用版本。

正常使用要求两端版本一致，因此其他已配对电脑可能暂时失去访问权限。如果某台电脑无法连接盒子并读取其版本号，请向发起更新的电脑或运维人员确认版本，然后手动运行对应的签名 Windows 安装包。回滚和运维恢复流程见[发布操作手册](../development/ota-release.md#promote-and-recover)和[OTA 更新策略](README.zh-CN.md)。
