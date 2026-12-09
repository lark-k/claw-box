[CmdletBinding()]
param(
    [string]$UserDataDirectory = (Join-Path $env:APPDATA 'Quantum Harness'),
    [Uri]$Endpoint,
    [string]$TokenFile
)

$ErrorActionPreference = 'Stop'
$directory = Join-Path $UserDataDirectory 'diagnostics'
[IO.Directory]::CreateDirectory($directory) | Out-Null
$identity = Join-Path $directory 'source-id'
if (-not (Test-Path -LiteralPath $identity)) {
    try {
        $file = [IO.File]::Open($identity, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write)
        try {
            $bytes = [Text.Encoding]::ASCII.GetBytes([Guid]::NewGuid().ToString())
            $file.Write($bytes, 0, $bytes.Length)
            $file.Flush($true)
        } finally { $file.Dispose() }
    } catch [IO.IOException] {
        if (-not (Test-Path -LiteralPath $identity)) { throw }
    }
}
$sourceId = ([Guid]::Parse([IO.File]::ReadAllText($identity))).ToString()
if ($Endpoint -or $TokenFile) {
    if (-not $Endpoint -or -not $TokenFile -or -not $Endpoint.IsAbsoluteUri -or
        $Endpoint.Scheme -notin @('http', 'https') -or -not $Endpoint.Host -or $Endpoint.Port -eq 0 -or
        $Endpoint.AbsolutePath -ne '/api/v1/diagnostics/logs' -or $Endpoint.UserInfo -or
        $Endpoint.Query -or $Endpoint.Fragment) { throw 'Supply an HTTP or HTTPS diagnostics endpoint and private token file.' }
    $token = [IO.File]::ReadAllText($TokenFile).Trim()
    if ($token -cnotmatch '^[A-Za-z0-9._~+/-]{16,512}={0,2}$') { throw 'Invalid diagnostics token format.' }
    $staging = Join-Path $directory 'provision.tmp'
    $provision = Join-Path $directory 'provision.json'
    $payload = @{ sourceId = $sourceId; endpoint = $Endpoint.AbsoluteUri; token = $token } | ConvertTo-Json -Compress
    [IO.File]::WriteAllText($staging, $payload)
    Move-Item -LiteralPath $staging -Destination $provision -Force
}
$sourceId
