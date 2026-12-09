using System.Net;
using System.Net.Sockets;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace ClawBox.Desktop.Services;

/// <summary>Credentials returned over an authenticated BLE session; never log or expose the token in UI.</summary>
public sealed class QuantumBoxPairingResult(string fingerprint, string hostKey, string[] addresses, string model, string gatewayToken, int? contextWindow, Guid? pairingId = null)
{
    public string Fingerprint { get; } = fingerprint;
    public string HostKey { get; } = hostKey;
    public string[] Addresses { get; } = addresses;
    public string Model { get; } = model;
    public int? ContextWindow { get; } = contextWindow;
    public Guid? PairingId { get; } = pairingId;
    [JsonIgnore] public string GatewayToken { get; } = gatewayToken;
}

public sealed class QuantumWifiRequest(string ssid, string password, string security, string? ssidBytes = null)
{
    public string Ssid { get; } = ssid;
    [JsonIgnore] public string Password { get; } = password;
    public string Security { get; } = security;
    public string? SsidBytes { get; } = ssidBytes;
}

/// <summary>Pair one computer without replacing other computers' authorizations.</summary>
public static class QuantumBoxPairing
{
    public static Task<QuantumBoxPairingResult> PairWireless(
        ulong address, string identityFile, string? expectedIdentity, byte[]? joinSecret, CancellationToken cancellation, QuantumWifiRequest? wifi = null, bool selectedByUser = false)
        => PairWireless(address, identityFile, expectedIdentity, joinSecret, cancellation, wifi, selectedByUser,
            async (target, token) => await BluetoothNetwork.Connect(target, token));

    internal static async Task<QuantumBoxPairingResult> PairWireless(
        ulong address, string identityFile, string? expectedIdentity, byte[]? joinSecret, CancellationToken cancellation,
        QuantumWifiRequest? wifi, bool selectedByUser, Func<ulong, CancellationToken, Task<IWirelessLink>> connect)
    {
        string? verifiedIdentity = null;
        bool wifiWriteStarted = false;
        bool retriedConnection = false;
        bool repairRequested = false;
        bool repairAttempted = false;
        while (true)
        {
            bool repairing = repairRequested;
            repairRequested = false;
            var (link, info) = await RetryDiscovery(async token =>
            {
                IWirelessLink candidate = await connect(address, token);
                try { return (candidate, await candidate.Info(token)); }
                catch { candidate.Dispose(); throw; }
            }, cancellation);
            using (link)
            {
                bool recovering = verifiedIdentity is not null;
                byte[]? secret = recovering ? null : joinSecret;
                string? observed = info.GetProperty("identity").GetString();
                (string selectedIdentity, bool open) = SelectIdentity(observed, verifiedIdentity ?? expectedIdentity, secret is not null,
                    !repairing && !recovering && selectedByUser);
                using WirelessSession session = new(link, new WirelessProtocol(identityFile, selectedIdentity, false, secret, open || repairing));
                WirelessStatus status;
                try
                {
                    try { await session.Authenticate(cancellation, () => verifiedIdentity = session.Identity); }
                    catch (WirelessException error) when (error.Code == "not_owner" && !open && secret is null &&
                        !repairAttempted && selectedIdentity == expectedIdentity)
                    {
                        repairRequested = repairAttempted = true;
                        continue;
                    }
                    catch (WirelessException error) when (repairing && error.Code is not ("identity_mismatch" or "invalid_signature"))
                    {
                        throw new WirelessException("pairing_repair_failed");
                    }
                    status = wifiWriteStarted
                        ? await WaitForWifi(wifi!, session.Status, cancellation, Task.Delay)
                        : await EnsureWifi(wifi, session.Status, session.Scan, async (network, request, token) =>
                        {
                            wifiWriteStarted = true;
                            await session.Send(new { op = "configure", ssid = network.Ssid, ssid_bytes = network.Bytes, password = request.Password, security = request.Security, hidden = false }, token);
                        }, cancellation);
                }
                catch (WirelessException error) when (!retriedConnection && error.Code is "bluetooth_connection" or "response_timeout" or "session_expired")
                {
                    // A Wi-Fi write that may have reached the box is followed only by reads on the verified device.
                    retriedConnection = true;
                    await Task.Delay(TimeSpan.FromSeconds(1), cancellation);
                    continue;
                }
                JsonElement model = await session.Send(new { op = "model_setup" }, cancellation);
                string? name = model.GetProperty("model").GetString();
                string? token = model.GetProperty("token").GetString();
                if (string.IsNullOrWhiteSpace(name) || string.IsNullOrWhiteSpace(token) || name.Length > 256 || token.Length < 32 || token.Length > 128 ||
                    model.GetProperty("port").GetInt32() != 18792) throw new WirelessException("model_setup_failed");
                int? context = model.TryGetProperty("contextWindow", out JsonElement size) ? size.GetInt32() : null;
                if (context is not null && (context < 1 || context > 10485760)) throw new WirelessException("model_setup_failed");
                Guid? pairingId = model.TryGetProperty("pairingId", out JsonElement pairing) && pairing.ValueKind == JsonValueKind.String &&
                    pairing.TryGetGuid(out Guid id) ? id : null;
                return new(session.Identity, session.HostKey, status.Addresses, name, token, context, pairingId);
            }
        }
    }

    internal static async Task<T> RetryDiscovery<T>(Func<CancellationToken, Task<T>> read, CancellationToken cancellation,
        Func<TimeSpan, CancellationToken, Task>? delay = null)
    {
        delay ??= Task.Delay;
        for (int attempt = 0; ; attempt++)
        {
            cancellation.ThrowIfCancellationRequested();
            using CancellationTokenSource probe = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
            probe.CancelAfter(TimeSpan.FromSeconds(12));
            try { return await read(probe.Token); }
            catch (OperationCanceledException) when (!cancellation.IsCancellationRequested && probe.IsCancellationRequested)
            {
                if (attempt == 2) throw new WirelessException("bluetooth_connection");
            }
            catch (WirelessException error) when (attempt < 2 && error.Code is "bluetooth_connection" or "bluetooth_unavailable") { }
            await delay(TimeSpan.FromSeconds(attempt + 1), cancellation);
        }
    }

    internal static (string Identity, bool Open) SelectIdentity(string? observed, string? expected, bool hasJoinSecret, bool selectedByUser)
    {
        if (string.IsNullOrWhiteSpace(observed)) throw new WirelessException("identity_mismatch");
        bool changed = expected is not null && observed != expected;
        if (changed && !selectedByUser) throw new WirelessException("identity_mismatch");
        return (observed, !hasJoinSecret && (expected is null || changed));
    }

    // A matching live network must not be disconnected merely to add another computer.
    internal static async Task<WirelessStatus> EnsureWifi(QuantumWifiRequest? wifi,
        Func<CancellationToken, Task<WirelessStatus>> readStatus,
        Func<CancellationToken, Task<WirelessNetwork[]>> scan,
        Func<WirelessNetwork, QuantumWifiRequest, CancellationToken, Task> configure,
        CancellationToken cancellation, Func<TimeSpan, CancellationToken, Task>? delay = null)
    {
        delay ??= Task.Delay;
        WirelessStatus current = await readStatus(cancellation);
        if (wifi is null) return current;
        if (current.Connected && wifi.SsidBytes is not null && current.SsidBytes == wifi.SsidBytes)
            return HasIpv4(current) ? current : await WaitForWifi(wifi, readStatus, cancellation, delay);
        WirelessNetwork? match = null;
        for (int attempt = 0; attempt < 3; attempt++)
        {
            if (attempt > 0) await delay(TimeSpan.FromSeconds(attempt), cancellation);
            match = (await scan(cancellation)).FirstOrDefault(network => network.Bytes == wifi.SsidBytes);
            if (match is not null) break;
        }
        if (match is null) throw new CurrentWifiException("盒子未发现电脑当前的 Wi-Fi，请检查信号和频段。");
        await configure(match, wifi, cancellation);
        return await WaitForWifi(wifi, readStatus, cancellation, delay);
    }

    internal static async Task<WirelessStatus> WaitForWifi(QuantumWifiRequest wifi, Func<CancellationToken, Task<WirelessStatus>> read,
        CancellationToken cancellation, Func<TimeSpan, CancellationToken, Task> delay)
    {
        for (int attempt = 0; attempt <= 8; attempt++)
        {
            if (attempt > 0) await delay(TimeSpan.FromSeconds(4), cancellation);
            WirelessStatus current = await read(cancellation);
            if (current.Connected && wifi.SsidBytes is not null && current.SsidBytes == wifi.SsidBytes && HasIpv4(current))
                return current;
        }
        throw new CurrentWifiException("盒子还没有从当前 Wi-Fi 获得可用的 IPv4 地址，请检查路由器后重试。");
    }

    private static bool HasIpv4(WirelessStatus status) => status.Addresses.Any(address =>
        IPAddress.TryParse(address, out IPAddress? ip) && ip.AddressFamily == AddressFamily.InterNetwork && !ip.Equals(IPAddress.Any));
}
