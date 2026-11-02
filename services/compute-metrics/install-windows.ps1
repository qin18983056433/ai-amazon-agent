param(
    [string]$PythonPath = 'D:\AI\Python311\python.exe',
    [string]$BindAddress = '192.168.10.14',
    [string[]]$AllowedClients = @('192.168.10.19', '192.168.10.12', '127.0.0.1')
)
$ErrorActionPreference = 'Stop'
$installDir = 'C:\ProgramData\AmazonAgentComputeMetrics'
$taskName = 'AmazonAgentComputeMetrics'
if ((Test-Path -LiteralPath $installDir) -or (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue)) {
    throw 'Existing installation found; stop and inspect before replacing it.'
}
if (!(Test-Path -LiteralPath $PythonPath)) { throw 'Python executable not found' }
foreach ($address in @($BindAddress) + $AllowedClients) { [void][Net.IPAddress]::Parse($address) }
New-Item -ItemType Directory -Path $installDir | Out-Null
& icacls.exe $installDir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-19:(OI)(CI)RX' | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Failed to secure install directory' }
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'server.py') -Destination (Join-Path $installDir 'server.py')
if (Test-Path -LiteralPath (Join-Path $PSScriptRoot 'models.windows.json')) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'models.windows.json') -Destination (Join-Path $installDir 'models.json')
}
& (Join-Path $PSScriptRoot 'install-runtime.ps1') -PythonPath $PythonPath
$PythonPath = Join-Path $installDir 'runtime\python.exe'
$random = New-Object byte[] 48
$rng = [Security.Cryptography.RandomNumberGenerator]::Create()
$rng.GetBytes($random)
$rng.Dispose()
[IO.File]::WriteAllText((Join-Path $installDir 'token.txt'), [Convert]::ToBase64String($random))
$launcher = @'
$ErrorActionPreference = 'Stop'
$env:COMPUTE_METRICS_TOKEN = [IO.File]::ReadAllText('C:\ProgramData\AmazonAgentComputeMetrics\token.txt').Trim()
$env:COMPUTE_METRICS_ALLOWED_CLIENTS = '__CLIENTS__'
& '__PYTHON__' 'C:\ProgramData\AmazonAgentComputeMetrics\server.py' --bind '__BIND__' --port 9109
exit $LASTEXITCODE
'@
$launcher = $launcher.Replace('__CLIENTS__', ($AllowedClients -join ',')).Replace('__PYTHON__', $PythonPath.Replace("'", "''")).Replace('__BIND__', $BindAddress)
[IO.File]::WriteAllText((Join-Path $installDir 'run.ps1'), $launcher)
New-NetFirewallRule -Name $taskName -DisplayName 'Amazon Agent GPU metrics (restricted LAN)' -Direction Inbound -Action Allow -Protocol TCP -LocalAddress $BindAddress -LocalPort 9109 -RemoteAddress $AllowedClients -Profile Any | Out-Null
$action = New-ScheduledTaskAction -Execute "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -Argument '-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File C:\ProgramData\AmazonAgentComputeMetrics\run.ps1'
$principal = New-ScheduledTaskPrincipal -UserId 'S-1-5-19' -LogonType ServiceAccount -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger (New-ScheduledTaskTrigger -AtStartup) -Principal $principal -Settings $settings -Description 'Read-only NVIDIA GPU metrics; no model control endpoints.' | Out-Null
Start-ScheduledTask -TaskName $taskName
Write-Output 'Installed read-only GPU metrics task (LocalService, startup trigger, port 9109).'
