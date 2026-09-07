[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$diagnosticLog = 'C:\Cloudflared\cloudflared-service-install.error.log'
trap {
    $message = "$(Get-Date -Format o)`r`n$($_ | Out-String)"
    Set-Content -LiteralPath $diagnosticLog -Value $message -Encoding UTF8
    exit 1
}

$tunnelId = 'b8f964e9-f6a9-43da-a297-05b4685dc49a'
$sourceExe = 'C:\Program Files (x86)\cloudflared\cloudflared.exe'
$sourceCredential = "C:\Users\Mayn\.cloudflared\$tunnelId.json"
$sourceConfig = 'C:\Cloudflared\cloudflared-service-config.yml'
$binDir = 'C:\Cloudflared\bin'
$targetExe = Join-Path $binDir 'cloudflared.exe'
$serviceDir = 'C:\Windows\System32\config\systemprofile\.cloudflared'
$targetCredential = Join-Path $serviceDir "$tunnelId.json"
$targetConfig = Join-Path $serviceDir 'config.yml'

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Administrator privileges are required.'
}

foreach ($requiredPath in @($sourceExe, $sourceCredential, $sourceConfig)) {
    if (-not (Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
        throw "Required file not found: $requiredPath"
    }
}

New-Item -ItemType Directory -Path $binDir -Force | Out-Null
New-Item -ItemType Directory -Path $serviceDir -Force | Out-Null
Copy-Item -LiteralPath $sourceExe -Destination $targetExe -Force
Copy-Item -LiteralPath $sourceCredential -Destination $targetCredential -Force
Copy-Item -LiteralPath $sourceConfig -Destination $targetConfig -Force

& $targetExe tunnel --config $targetConfig ingress validate
if ($LASTEXITCODE -ne 0) {
    throw 'cloudflared ingress validation failed.'
}

$existingService = Get-Service -Name 'cloudflared' -ErrorAction SilentlyContinue
if ($null -eq $existingService) {
    & $targetExe service install
    if ($LASTEXITCODE -ne 0) {
        throw 'cloudflared service installation failed.'
    }
} elseif ($existingService.Status -ne 'Stopped') {
    Stop-Service -Name 'cloudflared' -Force
}

$imagePath = '"C:\Cloudflared\bin\cloudflared.exe" --config="C:\Windows\System32\config\systemprofile\.cloudflared\config.yml" tunnel run'
Set-ItemProperty -LiteralPath 'HKLM:\SYSTEM\CurrentControlSet\Services\cloudflared' -Name 'ImagePath' -Value $imagePath
Set-Service -Name 'cloudflared' -StartupType Automatic
Start-Service -Name 'cloudflared'

$service = Get-Service -Name 'cloudflared'
Write-Output "cloudflared service status: $($service.Status); startup: Automatic"
