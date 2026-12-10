using System.IO;
using System.Net.Http;
using System.Net.Sockets;
using System.Text.Json;
using ClawBox.Desktop.Services;
using Renci.SshNet.Common;

// The parent application owns stdin and stdout. This process never listens on a socket.
using QuantumBoxConnection box = new();
bool wasConnected = false;
while (await Console.In.ReadLineAsync() is string line)
{
    if (line.Length > 32768) break;
    string? id = null;
    string? operation = null;
    Guid? operationId = null;
    try
    {
        using JsonDocument message = JsonDocument.Parse(line);
        JsonElement request = message.RootElement;
        id = request.GetProperty("id").GetString();
        if (id is null || id.Length is < 1 or > 64) throw new ArgumentException();
        string op = request.GetProperty("op").GetString() ?? "";
        operation = op;
        var before = box.GetStatus();
        ObserveLoss(before);
        if (op is "models" or "verify-model") operationId = Guid.NewGuid();
        using CancellationTokenSource timeout = new(TimeSpan.FromMinutes(3));
        object result = op switch
        {
            "status" => Describe(box.GetStatus()),
            "ota-release" => await box.UpdateRequest("release", "", timeout.Token),
            "ota-status" => await box.UpdateRequest("status", "", timeout.Token, Text(request, "boxIdentity")),
            "ota-start" => await box.UpdateRequest("start", Text(request, "target"), timeout.Token, Text(request, "boxIdentity")),
            "models" => await box.ListModels(timeout.Token, operationId),
            "verify-model" => await box.VerifyModel(Text(request, "model"), timeout.Token, operationId),
            "reconnect" => Describe(await box.Reconnect(timeout.Token)),
            "disconnect" => Disconnect(box),
            "discover" => (await BluetoothNetwork.Discover(timeout.Token)).Select(d => new { address = d.Address.ToString(), name = d.Name, signal = d.Signal }).ToArray(),
            "current-wifi" => Wifi(),
            "pair-wired" => Describe(await box.PairWired(Text(request, "host"), Port(request), Text(request, "password"), timeout.Token)),
            "pair-wireless" => Describe(await PairWireless(box, request, timeout.Token)),
            _ => throw new ArgumentException("不支持该连接操作。"),
        };
        await Console.Out.WriteLineAsync(JsonSerializer.Serialize(new { id, ok = true, result }));
        var status = box.GetStatus();
        if (operation == "disconnect" && before.Connected)
        {
            Diagnostic("ssh-tunnel", "ok", before.PairingId, reason: "USER_DISCONNECT");
            wasConnected = false;
        }
        else ObserveLoss(status);
        if (operation != "models" || result is string[] { Length: 0 })
            Diagnostic(operation, operation == "models" ? "failed" : "ok", status.PairingId, operationId,
                code: operation == "models" ? "EMPTY_CATALOG" : null);
    }
    catch (Exception error) when (error is not OutOfMemoryException)
    {
        string message = error switch
        {
            WirelessException { Code: "bluetooth_off" } => "BLUETOOTH_OFF",
            WirelessException { Code: "identity_mismatch" or "invalid_signature" } => "盒子身份验证未通过。请在“连接盒子”中核对并重新选择盒子。",
            WirelessException wireless => wireless.Message,
            SetupException setup => setup.Message,
            RuntimeStartupException startup => startup.Message,
            ArgumentException => "连接信息无效，请检查后重试。",
            // Electron IPC retains the error message; pass a code the UI can localize.
            CurrentWifiException { LocationAccessDenied: true } => "WIFI_LOCATION_ACCESS_DENIED",
            CurrentWifiException wifi => wifi.Message,
            OperationCanceledException => "连接超时，请检查盒子和网络。",
            _ => "连接未完成，请检查盒子、密码和网络后重试。",
        };
        await Console.Out.WriteLineAsync(JsonSerializer.Serialize(new { id, ok = false, error = message }));
        Exception cause = error is RuntimeStartupException { InnerException: Exception inner } ? inner : error;
        var http = cause as HttpRequestException;
        string? code = cause switch
        {
            OperationCanceledException or SshOperationTimeoutException or SocketException { SocketErrorCode: SocketError.TimedOut } => "TIMEOUT",
            SocketException { SocketErrorCode: SocketError.ConnectionRefused } => "CONNECTION_REFUSED",
            HttpRequestException { StatusCode: not null } => "HTTP_STATUS",
            HttpRequestException { InnerException: SocketException { SocketErrorCode: SocketError.ConnectionRefused } } => "CONNECTION_REFUSED",
            HttpRequestException { InnerException: SocketException { SocketErrorCode: SocketError.ConnectionReset or SocketError.ConnectionAborted } } => "CONNECTION_DROPPED",
            HttpRequestException { HttpRequestError: HttpRequestError.ResponseEnded } => "STREAM_CLOSED",
            HttpRequestException => "TRANSPORT",
            EndOfStreamException => "STREAM_CLOSED",
            JsonException => "INVALID_RESPONSE",
            RuntimeStartupException { Kind: StartupFailureKind.Authentication } => "AUTHENTICATION",
            RuntimeStartupException { Kind: StartupFailureKind.HostKey } => "HOST_KEY",
            RuntimeStartupException { Kind: StartupFailureKind.Network } => "TRANSPORT",
            _ => error is RuntimeStartupException { Kind: StartupFailureKind.Network } ? "TRANSPORT" : null,
        };
        var status = box.GetStatus();
        ObserveLoss(status);
        Diagnostic(operation, code == "TIMEOUT" ? "timeout" : "failed", status.PairingId,
            operationId, code, http?.StatusCode is { } statusCode ? (int)statusCode : null);
    }
}

void ObserveLoss(QuantumBoxConnection.Status status)
{
    if (wasConnected && !status.Connected)
        Diagnostic("ssh-tunnel", "failed", status.PairingId, code: "CONNECTION_DROPPED", reason: box.TunnelLossReason ?? "SSH_STATE_LOST");
    wasConnected = status.Connected;
}

static void Diagnostic(string? operation, string outcome, Guid? pairingId,
    Guid? operationId = null, string? code = null, int? httpStatus = null, string? reason = null)
{
    if (operation is not ("discover" or "pair-wired" or "pair-wireless" or "reconnect" or "disconnect"
        or "ota-start" or "ota-status" or "models" or "verify-model" or "ssh-tunnel")) return;
    try { Console.Error.WriteLine(JsonSerializer.Serialize(new { operation, outcome, pairingId, operationId, code, httpStatus, reason })); }
    catch (IOException) { }
}

static object Describe(QuantumBoxConnection.Status status) => new
{
    connected = status.Connected,
    host = status.Host,
    model = status.Model,
    localPort = status.LocalPort,
    contextWindow = status.ContextWindow,
    connectionMode = status.ConnectionMode,
    pairingId = status.PairingId,
    boxIdentity = status.BoxIdentity,
    // This token is for the current computer only and travels solely over the parent pipe.
    token = status.Token,
};

static object Disconnect(QuantumBoxConnection box) { box.Disconnect(); return Describe(box.GetStatus()); }
static object Wifi() { var wifi = CurrentWifi.Read(); return new { name = wifi.Name }; }
static string Text(JsonElement request, string name) => request.GetProperty(name).GetString() ?? "";
static int Port(JsonElement request) => request.TryGetProperty("port", out JsonElement value) ? value.GetInt32() : 22;
static async Task<QuantumBoxConnection.Status> PairWireless(QuantumBoxConnection box, JsonElement request, CancellationToken cancellation)
{
    if (!ulong.TryParse(Text(request, "address"), out ulong address) || address > 0xffffffffffff) throw new ArgumentException();
    string code = request.TryGetProperty("pairingCode", out JsonElement item) ? item.GetString()?.Trim() ?? "" : "";
    byte[]? secret = code.Length == 0 ? null : Convert.FromHexString(code);
    if (secret is not null && secret.Length != 32) throw new ArgumentException();
    string? host = request.TryGetProperty("host", out JsonElement addressValue) ? addressValue.GetString() : null;
    QuantumWifiRequest? wifi = null;
    if (request.TryGetProperty("wifi", out JsonElement network) && network.ValueKind == JsonValueKind.Object)
    {
        var current = CurrentWifi.Read();
        string password = Text(network, "password");
        wifi = new(current.Name, password, password.Length == 0 ? "open" : "wpa-psk", current.Bytes);
    }
    try { return await box.PairWireless(address, host, Port(request), secret, wifi, cancellation); }
    finally { if (secret is not null) System.Security.Cryptography.CryptographicOperations.ZeroMemory(secret); }
}
