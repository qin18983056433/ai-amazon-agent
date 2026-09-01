Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$caddy = 'C:\Cloudflared\bin\caddy.exe'
$caddyfile = 'C:\Cloudflared\ai-amazon-agent\deploy\Caddyfile'
$webRoot = 'C:/Cloudflared/ai-amazon-agent/apps/web/dist'

if (-not (Test-Path -LiteralPath "$webRoot/index.html" -PathType Leaf)) {
    throw 'Frontend production build is missing.'
}

$env:AI_AMAZON_AGENT_WEB_ROOT = $webRoot
& $caddy run --config $caddyfile --adapter caddyfile

