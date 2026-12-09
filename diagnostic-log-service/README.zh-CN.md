# ClawBox 日志接收服务

[English](README.md)

此独立 FastAPI 服务通过 `POST /api/v1/diagnostics/logs` 接收 Windows 桌面端和盒子的日志，把事件保存到外部 MongoDB，并返回日志采集策略。接口遵循[日志上报 API v1](../docs/api/diagnostics-v1.md)。重试和保留规则见[存储设计记录](docs/adr/0001-mongodb-log-storage.md)。

## 环境要求

- Python 3.11 或更高版本以及 [uv](https://docs.astral.sh/uv/)。
- 可访问的 MongoDB 服务，启用日志持久化（journaling）。为接收服务分配专用数据库账号，授予目标数据库的事件读写和索引创建权限。

## 配置

| 环境变量 | 值 |
| --- | --- |
| `DIAGNOSTICS_MONGODB_URI` | 必填，URI 路径必须包含数据库名称，例如 `mongodb+srv://<host>/clawbox_logs`。托管环境使用服务商提供的 TLS 连接地址。 |
| `DIAGNOSTICS_CREDENTIALS_FILE` | 可选，保存手动配置的盒子凭据及旧版桌面令牌的私有 JSON 文件路径。 |
| `DIAGNOSTICS_ADMIN_PASSWORD` | 设置后开启盒子登记页面。使用独立随机密码，至少包含 24 个可打印 ASCII 字符。用户名为 `admin`。 |
| `DIAGNOSTICS_MINIMUM_SEVERITY` | 可选值为 `trace`、`debug`、`info`、`warning`、`error`、`critical` 或 `off`，默认 `warning`。 |
| `DIAGNOSTICS_POLICY_VALID_FOR_SECONDS` | 策略有效期，默认 `900` 秒，最大 `86400` 秒。 |
| `DIAGNOSTICS_POLICY_POLL_AFTER_SECONDS` | 轮询间隔，默认 `300` 秒。填写不超过有效期的正整数。 |

### 在浏览器中为新盒子签发凭据

1. 在服务端的密钥配置中设置 `DIAGNOSTICS_ADMIN_PASSWORD` 并重启服务。在服务所在主机上打开 `http://127.0.0.1:8080/admin/boxes`，使用 `admin` 登录。远程访问时，通过 HTTPS 反向代理将此路径限制在管理网络内。
2. 按需填写客户或组织、盒子品牌、型号、资产标签和备注。备注支持多行，最多 4,000 字符，其他字段各支持最多 100 个可打印字符。点击 **Generate box credentials**，将页面显示的序列号和令牌分别填入[盒子初始化命令](../docs/diagnostic_logs/README.zh-CN.md)的 `box_serial` 和 `diagnostics_token`。将 HTTPS 上报地址填入 `diagnostics_endpoint`。
3. 返回登记页面可查看已签发的序列号、盒子信息、备注及 UTC 签发时间。通过 `authenticated_box_serial` 查询该盒子及其配对桌面的事件，通过 `desktop_installation_id` 区分桌面。需要留存时，请在签发时保存令牌。MongoDB 仅保存令牌摘要，登记页无法找回原令牌。

### 文件凭据与升级顺序

手动配置的盒子仍可使用文件中的凭据绑定，格式见 [credentials.example.json](credentials.example.json)。先部署此接收服务，再升级盒子和 Windows。保留已有桌面端令牌的绑定，直到旧队列完成上报。Windows 会自动从配对盒子获取日志上报凭据。[设备配置指南](../docs/diagnostic_logs/README.zh-CN.md)

## 启动

在本目录打开 PowerShell，复制 [.env.example](.env.example)。

```powershell
Copy-Item .env.example .env
```

在 `.env` 中填写 MongoDB 连接地址，并在 URI 路径中指定数据库名称，按需取消其他配置的注释。URI 缺少数据库名称时，服务会停止启动。

```powershell
uv sync --locked
uv run --locked --env-file .env uvicorn diagnostic_log_service.app:app --host 127.0.0.1 --port 8080
```

部署时使用 HTTPS 反向代理，保留上报路径并转发 `Authorization` 请求头。代理应允许至少 256 KiB 的请求体，使接收服务能返回接口约定的错误。通过部署环境的密钥配置提供 MongoDB 凭据。代理与服务位于同一台主机时，让服务监听回环地址。修改策略或文件中的令牌绑定后重启服务，客户端在下一次成功上报或轮询时收到新策略。MongoDB 登记记录与访问控制见[登记设计记录](docs/adr/0002-box-provisioning.md)。

## 验证

另开一个 PowerShell 窗口，用盒子令牌及登记的盒子序列号验证本地接口和返回的策略。要验证配对桌面的请求格式，可加入 `desktopInstallationId`，填入该桌面的实际安装 UUID。

```powershell
$token = '<box-token>'
$body = @{ serialNumber = '<box-serial>'; events = @() } | ConvertTo-Json -Compress
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8080/api/v1/diagnostics/logs' -Headers @{ Authorization = "Bearer $token" } -ContentType 'application/json' -Body $body
```

运行 `uv run --locked --extra test python -m unittest discover -s tests -v` 验证请求处理和配置。若要同时运行 MongoDB 集成测试，先将 `DIAGNOSTICS_TEST_MONGODB_URI` 指向专用测试实例。测试会替换 URI 中的数据库路径，新建并删除名为 `clawbox_logs_test_<random-id>` 的隔离数据库。如果身份验证使用指定数据库，请在测试 URI 中通过 `authSource` 指定。
