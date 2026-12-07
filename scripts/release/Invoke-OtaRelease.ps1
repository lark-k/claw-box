[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Pilot', 'Stable')][string]$Channel,
    [string]$Version = $env:OTA_VERSION,
    [long]$Sequence = $env:OTA_SEQUENCE,
    [string]$Expires = $env:OTA_EXPIRES,
    [string]$ResumePilotManifest
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$repo = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
if ($Version -cnotmatch '^(0|[1-9][0-9]{0,7})(\.(0|[1-9][0-9]{0,7})){2}$') { throw 'Invalid release version.' }
if ($ResumePilotManifest) {
    if ($Channel -ne 'Pilot') { throw 'Only pilot publication can resume from a local signed manifest.' }
} elseif ($Sequence -le 0 -or $Expires -cnotmatch '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$') {
    throw 'Invalid publication sequence or UTC expiry.'
}
if (-not $env:QUANTUM_OTA_SIGNING_KEY_PATH -or -not $env:QUANTUM_CNB_RELEASE_TOKEN) {
    throw 'Configure the OTA signing key and CNB release token on the protected runner.'
}
$key = (Resolve-Path -LiteralPath $env:QUANTUM_OTA_SIGNING_KEY_PATH).Path
if ($key.StartsWith($repo + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Store the OTA signing key outside the source checkout.'
}
$download = 'https://cnb.cool/quantum.intelligence/claw-box-releases/-/releases/download'
$pilot = if ($env:QUANTUM_OTA_PILOT_FEED) { $env:QUANTUM_OTA_PILOT_FEED } else { "$download/ota-pilot/manifest.json" }
$stable = if ($env:QUANTUM_OTA_STABLE_FEED) { $env:QUANTUM_OTA_STABLE_FEED } else { "$download/ota-stable/manifest.json" }
$work = Join-Path $repo ('artifacts/releases/ota/' + $Version + '-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $work -Force | Out-Null
$prepare = Join-Path $PSScriptRoot 'prepare-ota-release.py'
$publish = Join-Path $PSScriptRoot 'publish-ota-cnb.py'
$common = @('--release', $Version, '--key', $key, '--pilot-feed', $pilot, '--stable-feed', $stable, '--workspace', $work)

if ($ResumePilotManifest) {
    $existingManifest = (Resolve-Path -LiteralPath $ResumePilotManifest).Path
    python -B $publish @common --pilot-manifest $existingManifest
    return
}
if ($Channel -eq 'Stable') {
    python -B $publish @common --promote --sequence $Sequence --expires $Expires
    return
}

$config = Join-Path $work 'quantum-ota.json'
python -B $prepare desktop-config --key $key --pilot-feed $pilot --stable-feed $stable --output $config
$publishToken = $env:QUANTUM_CNB_RELEASE_TOKEN
$signingKeyPath = $env:QUANTUM_OTA_SIGNING_KEY_PATH
try {
    Remove-Item Env:QUANTUM_CNB_RELEASE_TOKEN, Env:QUANTUM_OTA_SIGNING_KEY_PATH
    git -C $repo submodule update --init src/Quantum.Harness.Upstream
    $upstream = Join-Path $repo 'src/Quantum.Harness.Upstream'
    npx.cmd --yes --package=node@24.9.0 --package=pnpm@11.28.5 -- pnpm --dir $upstream install --frozen-lockfile
    & (Join-Path $PSScriptRoot 'Publish-HarnessNext.ps1') -BuildVersion $Version -OtaConfig $config -OutputDirectory $work
} finally {
    $env:QUANTUM_CNB_RELEASE_TOKEN = $publishToken
    $env:QUANTUM_OTA_SIGNING_KEY_PATH = $signingKeyPath
}
$installer = @(Get-ChildItem -LiteralPath $work -Filter '*.exe' -File)
if ($installer.Count -ne 1) { throw 'Expected exactly one Windows installer.' }
$artifactBase = "$download/v$Version"
$metadata = Join-Path $work 'latest.yml'
$bundle = Join-Path $work "ClawBox-$Version-rk3568.tar.gz"
$manifest = Join-Path $work 'pilot-manifest.json'
python -B $prepare windows-metadata --release $Version --artifact-base $artifactBase --installer $installer[0].FullName --output $metadata
python -B $prepare bundle --output $bundle
python -B $prepare sign --channel pilot --release $Version --sequence $Sequence --expires $Expires --key $key --artifact-base $artifactBase --installer $installer[0].FullName --blockmap ($installer[0].FullName + '.blockmap') --windows-metadata $metadata --box-bundle $bundle --output $manifest
Write-Host "Signed pilot artifacts are in $work"
python -B $publish @common --pilot-manifest $manifest
