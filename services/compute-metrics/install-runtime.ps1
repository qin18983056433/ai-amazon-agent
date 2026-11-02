param([string]$PythonPath = 'D:\AI\Python311\python.exe')
$ErrorActionPreference = 'Stop'
$installDir = 'C:\ProgramData\AmazonAgentComputeMetrics'
$runtimeDir = Join-Path $installDir 'runtime'
if (Test-Path -LiteralPath $runtimeDir) { throw 'Runtime already exists; inspect before replacing' }
$sourceDir = Split-Path -Parent $PythonPath
New-Item -ItemType Directory -Path $runtimeDir | Out-Null
Copy-Item -LiteralPath $PythonPath -Destination (Join-Path $runtimeDir 'python.exe')
Get-ChildItem -LiteralPath $sourceDir -Filter '*.dll' -File | Copy-Item -Destination $runtimeDir
# Copy the standard library only: never copy installed AI packages or models.
& robocopy.exe (Join-Path $sourceDir 'Lib') (Join-Path $runtimeDir 'Lib') /E /XD site-packages __pycache__ /XF '*.pyc' /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw 'Standard-library copy failed' }
& robocopy.exe (Join-Path $sourceDir 'DLLs') (Join-Path $runtimeDir 'DLLs') /E /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw 'Runtime extensions copy failed' }
& (Join-Path $runtimeDir 'python.exe') -c 'import http.server,subprocess,csv,hmac'
if ($LASTEXITCODE -ne 0) { throw 'Runtime verification failed' }
Write-Output 'Isolated standard-library runtime OK'
