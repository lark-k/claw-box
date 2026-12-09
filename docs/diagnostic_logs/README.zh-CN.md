# 日志上报

[English](README.md)

Quantum Harness 和 ClawBox 上报结构化日志，用于排查盒子连接、模型请求和更新问题。Windows 桌面应用收集盒子伴随进程的事件，盒子收集网络服务和模型网关的事件。两端都向独立部署的 HTTPS 接收服务发送日志。[日志上报 API v1 契约](../api/diagnostics-v1.md)定义了请求、响应和存储格式。

## 工作原理

1. 客户端采集允许列表中达到当前级别阈值的事件，写入有容量和保留期限限制的本地磁盘队列。
2. 后台任务通过 `POST /api/v1/diagnostics/logs` 批量上报。每批最多 100 条，总大小不超过 256 KiB。收到成功确认后，客户端推进队列进度。重试沿用原事件 ID，接收服务据此去重。
3. 接收服务可在响应中通过 `minimumSeverity`、`validForSeconds` 和 `pollAfterSeconds` 下发采集策略。客户端启动时和策略过期后使用 `warning`。策略设为 `off` 时暂停采集和事件上报，仍可发送空请求获取策略。

接收服务用独立令牌鉴权，令牌绑定到桌面安装 UUID 或盒子出厂序列号。盒子每批还会附带一次 `serialNumber`，包括获取策略的空请求。接收服务使用令牌绑定确定来源，并记录上报的序列号供审计。可用 `pairingId` 和 `operationId` 关联两端事件。

## 配置 Windows 桌面端

由运行 Quantum Harness 的 Windows 用户在仓库根目录执行初始化脚本。先取得持久的安装 UUID，在接收服务中登记为 `desktop` 来源，再获取对应令牌。

```powershell
./scripts/release/Initialize-DesktopDiagnostics.ps1
```

将分配的令牌以一行纯文本保存到私有文件，然后带上下列两个参数再次执行。Quantum Harness 运行后会使用 Windows 提供的安全存储加密暂存的凭据，并删除暂存文件。原始令牌文件由配置系统负责保管和清理。

```powershell
./scripts/release/Initialize-DesktopDiagnostics.ps1 -Endpoint '<https-log-upload-endpoint>' -TokenFile '<desktop-token-file-path>'
```

| 参数 | 用途 | 示例 |
| --- | --- | --- |
| `-Endpoint` | 以 `/api/v1/diagnostics/logs` 结尾的 HTTPS 接收地址 | `https://logs.example.com/api/v1/diagnostics/logs` |
| `-TokenFile` | 保存此安装实例原始令牌的文件路径 | `C:/secure/desktop-log-token.txt` |
| `-UserDataDirectory` | 可选，用于指定应用数据目录。两次运行使用同一目录，升级时保留它。 | 默认 `%APPDATA%/Quantum Harness` |

## 配置盒子

在接收服务登记盒子的出厂序列号，来源类型为 `box`，并为这台盒子分配固定令牌。新盒子按[阶段 2A](../ota/operation-guidence.zh-CN.md#阶段-2a在新电脑和盒子上安装)操作，已安装的盒子按[阶段 2B](../ota/operation-guidence.zh-CN.md#阶段-2b在已安装的设备上重新部署)操作。

| 指南中的变量 | 初始化脚本参数 | 示例 |
| --- | --- | --- |
| `box_serial` | `--box-serial <factory-box-serial>` | `BOX-EXAMPLE-001` |
| `diagnostics_endpoint` | `--diagnostics-endpoint <https-log-upload-endpoint>` | `https://logs.example.com/api/v1/diagnostics/logs` |
| `diagnostics_token` | `--diagnostics-token-stdin` 从标准输入读取原始令牌 | `example-box-token-7Jk3mR9q` |

请将示例替换为实际部署值。OTA 指南提供完整命令，包括 `--channel`、`--feed`、`--manifest`、`--bundle`、`--key` 和 `--gateway-config`。阶段 2B 会在停服务前用 `--check-diagnostics` 检查输入或现有配置。已有配置完整时会直接复用。

首次初始化时，脚本将序列号写入 `/etc/clawbox/serial-number`，将令牌写入 `/etc/quantum-diagnostics/token`，并将 `enabled: true` 和接收地址 `endpoint` 写入 `/etc/quantum-diagnostics/config.json`。这些文件由 root 所有，创建权限为 `0600`。初始化脚本随后启动 `quantum-diagnostics.service`。

日常 OTA 更新会从当前版本重启上报服务。设备身份、令牌和队列在更新及回滚时保留。网关和网络服务的事件保留生成时的版本。旧版 OTA 更新器需要先通过阶段 2B 替换，再安装包含上报程序的版本。重新部署后，桌面需要重新配对。

## 验证与故障排查

- 在接收服务按桌面安装 UUID 或盒子序列号确认已收到请求。客户端将最近的上报状态和队列统计写入 `status.json`。桌面端位于应用数据目录的 `diagnostics/spool/`，盒子端位于 `/var/lib/quantum-diagnostics/spool/`。
- 在盒子上运行 `sudo systemctl status quantum-diagnostics.service` 和 `sudo journalctl -u quantum-diagnostics.service -b` 查看服务状态。接收服务不可达时，上报服务可以继续运行，符合条件的事件留在队列中等待重试。
- 如需停用上报并清空待上传事件，在客户端运行时将桌面应用数据目录的 `diagnostics/admin.json` 或盒子的 `/etc/quantum-diagnostics/config.json` 中的 `enabled` 设为 `false`。

## 添加日志事件

使用 API 契约中的事件名称和属性。新增事件时，同步更新客户端允许列表和契约。日志中避免包含凭据、Wi-Fi 密码、提示词和原始异常文本。

```ts
// 桌面 OTA 集成
diagnostics.updateFailed()
```

```python
# 盒子模型网关
emit("box.gateway.stream_failed", pairing_id, operation_id)
```
