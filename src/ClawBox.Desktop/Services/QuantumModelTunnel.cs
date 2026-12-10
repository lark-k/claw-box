using System.Net.Sockets;
using System.Net.Http;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Renci.SshNet;
using Renci.SshNet.Common;

namespace ClawBox.Desktop.Services;

/// <summary>One computer's local-only forwarding connection to the box model gateway.</summary>
public sealed class QuantumModelTunnel : IDisposable
{
    private readonly PrivateKeyFile key;
    private readonly SshClient client;
    private readonly ForwardedPortLocal forward;
    private readonly ForwardedPortLocal otaForward;
    private readonly string endpoint;
    private readonly string boxIdentity;
    private bool identityMismatch;
    private int disposed;
    private string? sessionError;

    public bool Alive => disposed == 0 && client.IsConnected && forward.IsStarted;
    internal string LossReason => Volatile.Read(ref sessionError)
        ?? (client.IsConnected ? "FORWARD_STOPPED" : "SSH_STATE_LOST");
    public uint LocalPort => Alive ? forward.BoundPort : throw new InvalidOperationException("Tunnel is not connected.");

    public QuantumModelTunnel(string host, int port, string fingerprint, string identityFile)
    {
        new SetupRequest(host, port, fingerprint).Validate();
        endpoint = $"{host}:{port}";
        boxIdentity = fingerprint;
        if (!Path.IsPathFullyQualified(identityFile) || !File.Exists(identityFile)) throw new ArgumentException("Identity file is unavailable.", nameof(identityFile));
        key = new(identityFile);
        ConnectionInfo info = new(host, port, "root", new PrivateKeyAuthenticationMethod("root", key))
        { Timeout = TimeSpan.FromSeconds(10), ChannelCloseTimeout = TimeSpan.FromSeconds(2) };
        foreach (string algorithm in info.HostKeyAlgorithms.Keys.Where(name => name != "ssh-ed25519").ToArray()) info.HostKeyAlgorithms.Remove(algorithm);
        client = new(info) { KeepAliveInterval = TimeSpan.FromSeconds(15) };
        client.ErrorOccurred += (_, args) => Interlocked.CompareExchange(ref sessionError, FailureReason(args.Exception), null);
        client.HostKeyReceived += (_, args) =>
        {
            args.CanTrust = args.HostKeyName == "ssh-ed25519" && "SHA256:" + Convert.ToBase64String(SHA256.HashData(args.HostKey)).TrimEnd('=') == fingerprint;
            identityMismatch = !args.CanTrust;
        };
        // Each process receives an independent ephemeral loopback port; no fixed port contention.
        forward = new("127.0.0.1", 0, "127.0.0.1", 18792);
        otaForward = new("127.0.0.1", 0, "127.0.0.1", 18793);
    }

    internal static string FailureReason(Exception error) => error switch
    {
        SshOperationTimeoutException or SocketException { SocketErrorCode: SocketError.TimedOut } => "TIMEOUT",
        SocketException { SocketErrorCode: SocketError.ConnectionRefused } => "CONNECTION_REFUSED",
        SocketException { SocketErrorCode: SocketError.ConnectionReset or SocketError.ConnectionAborted } => "SOCKET_RESET",
        SocketException { SocketErrorCode: SocketError.NetworkDown or SocketError.NetworkUnreachable or SocketError.HostUnreachable } => "NETWORK_UNREACHABLE",
        SshConnectionException { DisconnectReason: Renci.SshNet.Messages.Transport.DisconnectReason.ByApplication } => "SSH_PEER_CLOSED",
        SshConnectionException { DisconnectReason: Renci.SshNet.Messages.Transport.DisconnectReason.ProtocolError } => "SSH_PROTOCOL_ERROR",
        SshConnectionException { InnerException: SocketException socket } => FailureReason(socket),
        SshConnectionException => "SSH_SESSION_ERROR",
        _ => "SSH_ERROR",
    };

    public async Task Connect(CancellationToken cancellation)
    {
        ObjectDisposedException.ThrowIf(disposed != 0, this);
        using CancellationTokenRegistration registration = cancellation.Register(Dispose);
        try
        {
            await client.ConnectAsync(cancellation);
            client.AddForwardedPort(forward);
            forward.Start();
            client.AddForwardedPort(otaForward);
            otaForward.Start();
        }
        catch (Exception error)
        {
            Dispose();
            if (cancellation.IsCancellationRequested) throw new OperationCanceledException(cancellation);
            if (error is SshAuthenticationException) throw new RuntimeStartupException(StartupFailureKind.Authentication, "盒子未授权当前电脑，请重新配对。");
            if (error is SshConnectionException && identityMismatch) throw new RuntimeStartupException(StartupFailureKind.HostKey, "盒子身份与原配对不一致，连接已停止。");
            if (error is SshException or SocketException)
            {
                string reason = error is SocketException socket ? socket.SocketErrorCode.ToString() : error.GetType().Name;
                throw new RuntimeStartupException(StartupFailureKind.Network, $"无法建立盒子 SSH 连接（{endpoint}，{reason}）。请确认电脑和盒子连接同一 Wi-Fi，且网络允许设备互访；如果使用代理，请检查局域网直连设置。", error);
            }
            throw;
        }
    }

    public async Task<JsonElement> UpdateRequest(string operation, string target, CancellationToken cancellation, bool probeGateway = true)
    {
        if (operation is not ("release" or "status" or "start") || !Alive || !otaForward.IsStarted)
            throw new InvalidOperationException("The box update connection is unavailable.");
        if (operation == "start"
            ? !System.Text.RegularExpressions.Regex.IsMatch(target, @"\A(0|[1-9][0-9]{0,7})(\.(0|[1-9][0-9]{0,7})){2}\z")
            : target.Length != 0)
            throw new ArgumentException("Invalid update target.", nameof(target));
        using HttpClient http = new(new SocketsHttpHandler
        {
            UseProxy = false,
            AllowAutoRedirect = false,
            // Older OTA controllers close each response without advertising it to the client.
            PooledConnectionLifetime = TimeSpan.Zero,
        })
        {
            BaseAddress = new Uri($"http://127.0.0.1:{otaForward.BoundPort}/"),
            Timeout = TimeSpan.FromSeconds(8),
            MaxResponseContentBufferSize = 4096,
        };
        using JsonDocument challenge = JsonDocument.Parse(await http.GetByteArrayAsync("challenge", cancellation));
        string nonce = challenge.RootElement.GetProperty("nonce").GetString() ?? "";
        if (nonce.Length != 64 || !nonce.All(Uri.IsHexDigit))
            throw new InvalidOperationException("The box returned an invalid update challenge.");

        var algorithm = key.HostKeyAlgorithms.Single(item => item.Name == "ssh-ed25519");
        byte[] signature = algorithm.Sign(Encoding.ASCII.GetBytes($"clawbox-ota-request-v1\0{nonce}\0{operation}\0{target}"));
        int offset = 0;
        string algorithmName = Encoding.ASCII.GetString(WirelessProtocol.ReadBlob(signature, ref offset));
        byte[] proof = WirelessProtocol.ReadBlob(signature, ref offset);
        if (algorithmName != "ssh-ed25519" || proof.Length != 64 || offset != signature.Length)
            throw new InvalidOperationException("The pairing key could not sign the update request.");

        using StringContent request = new(JsonSerializer.Serialize(new
        {
            nonce,
            key = "ssh-ed25519 " + Convert.ToBase64String(algorithm.Data),
            proof = Convert.ToBase64String(proof),
            target,
        }), Encoding.UTF8, "application/json");
        using HttpResponseMessage response = await http.PostAsync(operation, request, cancellation);
        if (response.StatusCode != System.Net.HttpStatusCode.Conflict) response.EnsureSuccessStatusCode();
        using JsonDocument result = JsonDocument.Parse(await response.Content.ReadAsByteArrayAsync(cancellation));
        if (operation == "release" && probeGateway)
        {
            bool healthy = false;
            try
            {
                using HttpResponseMessage probe = await http.GetAsync($"http://127.0.0.1:{LocalPort}/health", cancellation);
                healthy = probe.IsSuccessStatusCode;
            }
            catch (HttpRequestException) { }
            catch (OperationCanceledException) when (!cancellation.IsCancellationRequested) { }
            return JsonSerializer.SerializeToElement(new
            {
                release = result.RootElement.GetProperty("release").GetString(),
                channel = result.RootElement.GetProperty("channel").GetString(),
                phase = result.RootElement.GetProperty("phase").GetString(),
                boxIdentity,
                healthy,
            });
        }
        return result.RootElement.Clone();
    }

    public void Dispose()
    {
        if (Interlocked.Exchange(ref disposed, 1) != 0) return;
        try { if (forward.IsStarted) forward.Stop(); } catch (Exception error) when (error is SshException or SocketException or ObjectDisposedException) { }
        try { if (otaForward.IsStarted) otaForward.Stop(); } catch (Exception error) when (error is SshException or SocketException or ObjectDisposedException) { }
        try { if (client.IsConnected) client.Disconnect(); }
        catch (Exception error) when (error is SshException or SocketException or ObjectDisposedException) { }
        finally { client.Dispose(); forward.Dispose(); otaForward.Dispose(); key.Dispose(); }
    }
}
