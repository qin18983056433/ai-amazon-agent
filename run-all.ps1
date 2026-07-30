$ErrorActionPreference = 'Stop'

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$webDir = Join-Path $root 'apps\web'
$apiDir = Join-Path $root 'apps\api'
$webPort = 5173
$apiPort = 8000
$apiTarget = if ($env:VITE_API_TARGET) { $env:VITE_API_TARGET } else { "http://127.0.0.1:$apiPort" }

Write-Host "Starting backend on 0.0.0.0:$apiPort..." -ForegroundColor Cyan
$apiArgs = @('run.py')
$apiProcess = Start-Process -FilePath 'python' -ArgumentList $apiArgs -WorkingDirectory $apiDir -PassThru -WindowStyle Normal

Start-Sleep -Seconds 2

Write-Host "Starting frontend on 0.0.0.0:$webPort..." -ForegroundColor Cyan
$webArgs = @('run', 'dev', '--', '--host', '0.0.0.0')
$webEnv = @{ VITE_API_TARGET = $apiTarget }
$webProcess = Start-Process -FilePath 'npm' -ArgumentList $webArgs -WorkingDirectory $webDir -PassThru -WindowStyle Normal -Environment $webEnv

Write-Host ''
Write-Host 'Services started:' -ForegroundColor Green
Write-Host "- Frontend: http://localhost:$webPort" -ForegroundColor Green
Write-Host "- Backend:  http://localhost:$apiPort" -ForegroundColor Green
Write-Host "- LAN frontend: http://<your-ip>:$webPort" -ForegroundColor Green
Write-Host "- LAN backend:  http://<your-ip>:$apiPort" -ForegroundColor Green
Write-Host ''
Write-Host "Frontend PID: $($webProcess.Id)" -ForegroundColor DarkGray
Write-Host "Backend PID:  $($apiProcess.Id)" -ForegroundColor DarkGray
Write-Host 'Press Ctrl+C to stop your terminal session. The spawned processes will keep running.' -ForegroundColor Yellow
