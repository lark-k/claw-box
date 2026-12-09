# 盒子日志凭据接口 v1

`GET /v1/diagnostics/credentials` 由盒子的回环模型网关提供。Windows 桌面端通过已认证的 SSH 隧道访问。使用版本前缀时，请求路径为 `/app/<release>/v1/diagnostics/credentials`。

请求使用 `Authorization: Bearer <paired-gateway-token>`，其中令牌为该桌面的独立配对网关凭据。

成功时返回 `200 OK`、`Content-Type: application/json` 和 `Cache-Control: no-store`。

```json
{
  "serialNumber": "BOX-EXAMPLE-001",
  "endpoint": "https://logs.example.com/api/v1/diagnostics/logs",
  "token": "<box-log-upload-token>"
}
```

| 状态码 | 含义 |
| --- | --- |
| 401 | 缺少有效的独立配对凭据。 |
| 409 | 启用了版本前缀，且请求的版本与盒子的版本不匹配。 |
| 503 | 盒子尚未配置日志上报、配置无效或服务已停用。 |

桌面端缓存返回的上报地址、令牌和序列号。凭据暂不可用时，待上报事件保留在本地队列中。独立日志接收服务的接口约定以独立项目 `diagnostic-log-service` 中的《AI盒子日志服务API文档_v1》为准。
