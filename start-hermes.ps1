param([switch]$CheckOnly)

$ErrorActionPreference = 'Stop'

$projectRoot = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$skillsRoot = Join-Path $projectRoot 'skills'
$requiredSkills = @('review-intelligence', 'amazon-alexa-qa')

foreach ($name in $requiredSkills) {
    $entry = Join-Path (Join-Path $skillsRoot $name) 'SKILL.md'
    if (-not (Test-Path -LiteralPath $entry -PathType Leaf)) {
        throw "Required project Skill is missing: $entry"
    }
}

$configPath = if ($env:HERMES_CONFIG_PATH) {
    $env:HERMES_CONFIG_PATH
} else {
    Join-Path $env:LOCALAPPDATA 'hermes\config.yaml'
}
if (-not (Test-Path -LiteralPath $configPath -PathType Leaf)) {
    throw "Hermes config was not found: $configPath"
}

$configText = Get-Content -LiteralPath $configPath -Raw
if ($configText -notmatch [regex]::Escape('${LEPING_ROOT}/skills')) {
    throw @"
Hermes config does not load the project Skills. Add this under the top-level skills block:
skills:
  creation_nudge_interval: 0
  external_dirs:
    - '${LEPING_ROOT}/skills'
"@
}

$env:LEPING_ROOT = $projectRoot
Write-Host "Hermes project Skills: $skillsRoot" -ForegroundColor Cyan
if ($CheckOnly) {
    Write-Host 'Hermes Skill configuration check passed.' -ForegroundColor Green
    exit 0
}
Write-Host 'Starting Hermes Gateway with project-owned Skills...' -ForegroundColor Cyan
& hermes gateway
