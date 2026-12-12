# 日志上报

[English](README.md)

Quantum Harness 和 ClawBox 上报结构化日志，用于排查盒子连接、模型请求和更新问题。Windows 桌面应用收集盒子伴随进程的事件，盒子收集网络服务和模型网关的事件。两端都向独立部署的 HTTP 或 HTTPS 接收服务发送日志。独立项目 `diagnostic-log-service` 的《AI盒子日志服务API文档_v1》定义了接收服务的请求和响应格式。盒子凭据交换另见[盒子日志凭据接口](../api/box-log-credentials-v1.md)。

## 工作原理

1. 客户端采集允许列表中达到当前级别阈值的事件，写入有容量和保留期限限制的本地磁盘队列。
2. 后台任务通过 `POST /api/v1/diagnostics/logs` 批量上报。每批最多 100 条，总大小不超过 256 KiB。收到成功确认后，客户端推进队列进度。重试沿用原事件 ID，接收服务据此去重。
3. 接收服务可在响应中通过 `minimumSeverity`、`validForSeconds` 和 `pollAfterSeconds` 下发采集策略。客户端启动时和策略过期后使用 `warning`。策略设为 `off` 时暂停采集和事件上报，仍可发送空请求获取策略。

每台盒子有独立的日志上报令牌。盒子和与其配对的桌面端每次请求都携带一次 `serialNumber`，包括获取策略的空请求。桌面端还会发送安装 UUID。接收服务通过令牌确定已认证的盒子序列号，并单独记录上报的序列号以便审计。可用 `pairingId` 和 `operationId` 关联两端事件。

## 配置 Windows 桌面端

将 Quantum Harness 与已初始化的盒子配对。桌面端通过已认证的连接获取令牌、接收地址和序列号，使用 Windows 安全存储缓存凭据，并直接向接收服务上报。盒子离线时，有效的缓存仍可使用。缺少凭据或接收服务拒绝令牌时，桌面端将日志留在本地，在该盒子可连接时重新获取凭据。

首次配对前的队列归属第一台成功配对的盒子。后续事件归属采集时所选的盒子。桌面端按 5 MiB 轮换日志文件，超过 7 天或队列总大小超过 20 MiB 时删除最早的待上报记录。升级时保留 Windows 应用数据目录，以保留安装 UUID、缓存凭据和队列。

先部署兼容的接收服务，再更新盒子和 Windows。如果旧接收服务使用桌面令牌绑定，请先通过旧服务完成这些队列的上报，再停用旧服务。

## 配置盒子

在接收服务登记盒子的出厂序列号，来源类型为 `box`，并为这台盒子分配固定令牌。新盒子按[阶段 2A](../ota/operation-guidence.zh-CN.md#阶段-2a在新电脑和盒子上安装)操作，已安装的盒子按[阶段 2B](../ota/operation-guidence.zh-CN.md#阶段-2b在已安装的设备上重新部署)操作。

| 指南中的变量 | 初始化脚本参数 | 示例 |
| --- | --- | --- |
| `box_serial` | `--box-serial <factory-box-serial>` | `BOX-EXAMPLE-001` |
| `diagnostics_endpoint` | `--diagnostics-endpoint <log-upload-endpoint>` | `https://logs.example.com/api/v1/diagnostics/logs` |
| `diagnostics_token` | `--diagnostics-token-stdin` 从标准输入读取原始令牌 | `example-box-token-7Jk3mR9q` |

请将示例替换为实际部署值。OTA 指南提供完整命令，包括 `--channel`、`--feed`、`--manifest`、`--bundle`、`--key` 和 `--gateway-config`。阶段 2B 会在停服务前用 `--check-diagnostics` 检查输入或现有配置。已有配置完整时会直接复用。

首次初始化时，脚本将序列号写入 `/etc/clawbox/serial-number`，将令牌写入 `/etc/quantum-diagnostics/token`，并将 `enabled: true` 和接收地址 `endpoint` 写入 `/etc/quantum-diagnostics/config.json`。这些文件由 root 所有，创建权限为 `0600`。初始化脚本随后启动 `quantum-diagnostics.service`。

日常 OTA 更新会从当前版本重启上报服务。设备身份、令牌和队列在更新及回滚时保留。网关和网络服务的事件保留生成时的版本。旧版 OTA 更新器需要先通过阶段 2B 替换，再安装包含上报程序的版本。重新部署后，桌面需要重新配对。

## 验证与故障排查

- 在接收服务按盒子序列号和各桌面的安装 UUID 确认已收到事件。客户端将上报状态和队列统计写入 `status.json`。Windows 的文件在应用数据目录的 `diagnostics/spool/` 下各队列目录中，盒子的文件在 `/var/lib/quantum-diagnostics/spool/` 中。
- 在盒子上运行 `sudo systemctl status quantum-diagnostics.service` 和 `sudo journalctl -u quantum-diagnostics.service -b` 查看服务状态。接收服务不可达时，上报服务可以继续运行，符合条件的事件留在队列中等待重试。
- 如需停用上报并清空待上传事件，在客户端运行时将桌面应用数据目录的 `diagnostics/admin.json` 或盒子的 `/etc/quantum-diagnostics/config.json` 中的 `enabled` 设为 `false`。

## 添加日志事件

第 3 步写入桌面模型提供方设置失败时，会记录 `warning` 级别的 `desktop.model.registration_failed`。`attributes` 包含 `operation: register-provider`、`outcome: failed`、设置错误码 `code` 和固定原因 `reason`。`PROVIDER_NOT_CONFIGURABLE` 表示无法编辑 `llm-pi-ai`，`SETTINGS_REJECTED` 表示设置调用返回了其他失败，`SETTINGS_CALL_FAILED` 表示调用抛出了异常。`pairingId` 标识配对，`operationId` 标识本次注册尝试。事件不包含设置内容、原始异常或凭据。

使用 API 契约中的事件名称和属性。新增事件时，同步更新客户端允许列表和契约。日志中避免包含凭据、Wi-Fi 密码、提示词和原始异常文本。

```ts
// 桌面 OTA 集成
diagnostics.updateFailed()
```

```python
# 盒子模型网关
emit("box.gateway.stream_failed", pairing_id, operation_id)
```
