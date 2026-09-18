$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$webRoot = Join-Path $repoRoot 'apps\web\dist'
$caddyfile = Join-Path $PSScriptRoot 'Caddyfile'

if (-not (Test-Path (Join-Path $webRoot 'index.html'))) {
    throw 'Frontend production build is missing. Run npm.cmd run build in apps/web first.'
}

$caddy = Get-Command caddy -ErrorAction SilentlyContinue
if (-not $caddy) {
    $wingetCaddy = Get-ChildItem -Path (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages\CaddyServer.Caddy_*') -Filter 'caddy.exe' -File -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($wingetCaddy) {
        $caddy = $wingetCaddy
    } else {
        throw 'Caddy is not installed or is not available in PATH.'
    }
}

$env:AI_AMAZON_AGENT_WEB_ROOT = (Resolve-Path $webRoot).Path.Replace('\', '/')
Write-Host 'Production gateway: http://127.0.0.1:8080' -ForegroundColor Green
Write-Host 'Cloudflare hostname: https://agent.csleping.com' -ForegroundColor Green
Write-Host 'Press Ctrl+C to stop the local gateway.' -ForegroundColor Yellow

& $caddy.Source run --config $caddyfile --adapter caddyfile
