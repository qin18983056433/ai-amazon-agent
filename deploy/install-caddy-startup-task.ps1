[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$sourceCaddy = 'C:\Users\Mayn\AppData\Local\Microsoft\WinGet\Packages\CaddyServer.Caddy_Microsoft.Winget.Source_8wekyb3d8bbwe\caddy.exe'
$sourceRunner = 'C:\Cloudflared\ai-amazon-agent\deploy\run-caddy-startup.ps1'
$targetCaddy = 'C:\Cloudflared\bin\caddy.exe'
$targetRunner = 'C:\Cloudflared\run-caddy-startup.ps1'
$caddyfile = 'C:\Cloudflared\ai-amazon-agent\deploy\Caddyfile'
$taskName = 'AI Amazon Agent Gateway'

$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principalCheck = [Security.Principal.WindowsPrincipal]::new($identity)
if (-not $principalCheck.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Administrator privileges are required.'
}

foreach ($requiredPath in @($sourceCaddy, $sourceRunner, $caddyfile)) {
    if (-not (Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
        throw "Required file not found: $requiredPath"
    }
}

Copy-Item -LiteralPath $sourceCaddy -Destination $targetCaddy -Force
Copy-Item -LiteralPath $sourceRunner -Destination $targetRunner -Force

$env:AI_AMAZON_AGENT_WEB_ROOT = 'C:/Cloudflared/ai-amazon-agent/apps/web/dist'
& $targetCaddy validate --config $caddyfile --adapter caddyfile
if ($LASTEXITCODE -ne 0) {
    throw 'Caddy configuration validation failed.'
}

$taskAction = New-ScheduledTaskAction `
    -Execute 'powershell.exe' `
    -Argument '-NoProfile -ExecutionPolicy Bypass -File C:\Cloudflared\run-caddy-startup.ps1'
$taskTrigger = New-ScheduledTaskTrigger -AtStartup
$taskPrincipal = New-ScheduledTaskPrincipal `
    -UserId 'SYSTEM' `
    -LogonType ServiceAccount `
    -RunLevel Highest
$taskSettings = New-ScheduledTaskSettingsSet `
    -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries

Register-ScheduledTask `
    -TaskName $taskName `
    -Action $taskAction `
    -Trigger $taskTrigger `
    -Principal $taskPrincipal `
    -Settings $taskSettings `
    -Description 'Runs the loopback-only Caddy gateway for AI Amazon Agent.' `
    -Force | Out-Null

Start-ScheduledTask -TaskName $taskName
Write-Output "Scheduled task registered and started: $taskName"
