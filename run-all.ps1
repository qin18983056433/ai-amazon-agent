$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$webDir = Join-Path $root 'apps\web'
$apiDir = Join-Path $root 'apps\api'
$cosDir = Join-Path (Split-Path -Parent $root) '文生图\cos-upload-service'
$webPort = 5173
$apiPort = 8000
$cosPort = 8899
$apiTarget = if ($env:VITE_API_TARGET) { $env:VITE_API_TARGET } else { "http://127.0.0.1:$apiPort" }
$venvPython = Join-Path $apiDir '.venv\Scripts\python.exe'
$apiPython = if (Test-Path -LiteralPath $venvPython) { $venvPython } else { 'python' }

foreach ($servicePort in @($webPort, $apiPort)) {
    $listener = Get-NetTCPConnection -State Listen -LocalPort $servicePort -ErrorAction SilentlyContinue
    if ($listener) {
        $ownerPid = ($listener | Select-Object -First 1).OwningProcess
        throw "Port $servicePort is already in use by PID $ownerPid. Stop the existing service before starting this integrated workspace."
    }
}

$cosProcess = $null
$cosListener = Get-NetTCPConnection -State Listen -LocalPort $cosPort -ErrorAction SilentlyContinue
if ($cosListener) {
    Write-Host "COS artifact service already running on port $cosPort." -ForegroundColor DarkGray
} elseif (Test-Path -LiteralPath (Join-Path $cosDir 'app.py')) {
    $cosLogDir = Join-Path $cosDir 'logs'
    New-Item -ItemType Directory -Path $cosLogDir -Force | Out-Null
    Write-Host "Starting COS artifact service on 0.0.0.0:$cosPort..." -ForegroundColor Cyan
    $cosProcess = Start-Process -FilePath 'python' `
        -ArgumentList @('-m', 'uvicorn', 'app:app', '--host', '0.0.0.0', '--port', "$cosPort") `
        -WorkingDirectory $cosDir `
        -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $cosLogDir 'service.stdout.log') `
        -RedirectStandardError (Join-Path $cosLogDir 'service.stderr.log') `
        -PassThru
} else {
    Write-Warning "COS artifact service directory not found: $cosDir"
}

Write-Host "Starting backend on 0.0.0.0:$apiPort..." -ForegroundColor Cyan
$apiArgs = @('run.py')
$apiProcess = Start-Process -FilePath $apiPython -ArgumentList $apiArgs -WorkingDirectory $apiDir -PassThru -WindowStyle Normal

Start-Sleep -Seconds 2

Write-Host "Starting frontend on 0.0.0.0:$webPort..." -ForegroundColor Cyan
$webArgs = @('run', 'dev', '--', '--host', '0.0.0.0')
$previousApiTarget = $env:VITE_API_TARGET
try {
    $env:VITE_API_TARGET = $apiTarget
    $webProcess = Start-Process -FilePath 'npm.cmd' -ArgumentList $webArgs -WorkingDirectory $webDir -PassThru -WindowStyle Normal
} finally {
    $env:VITE_API_TARGET = $previousApiTarget
}

Write-Host ''
Write-Host 'Services started:' -ForegroundColor Green
Write-Host "- Frontend: http://localhost:$webPort" -ForegroundColor Green
Write-Host "- Backend:  http://localhost:$apiPort" -ForegroundColor Green
Write-Host "- COS API:  http://localhost:$cosPort/docs" -ForegroundColor Green
Write-Host "- LAN frontend: http://<your-ip>:$webPort" -ForegroundColor Green
Write-Host "- LAN backend:  http://<your-ip>:$apiPort" -ForegroundColor Green
Write-Host ''
Write-Host "Frontend PID: $($webProcess.Id)" -ForegroundColor DarkGray
Write-Host "Backend PID:  $($apiProcess.Id)" -ForegroundColor DarkGray
if ($cosProcess) { Write-Host "COS PID:      $($cosProcess.Id)" -ForegroundColor DarkGray }
Write-Host 'Press Ctrl+C to stop your terminal session. The spawned processes will keep running.' -ForegroundColor Yellow
