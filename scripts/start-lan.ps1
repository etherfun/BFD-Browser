# SPDX-License-Identifier: AGPL-3.0-or-later
# Start BFD Browser for LAN access on Windows using Waitress.
#
# Usage (from anywhere):
#   .\scripts\start-lan.ps1
#   .\scripts\start-lan.ps1 -Port 8080 -BindHost 0.0.0.0
#   .\scripts\start-lan.ps1 -Python R:\bsb-venv\Scripts\python.exe
#
# Configuration is read from .env.lan in the repository root. See
# .env.lan.example. The script collects static files into STATIC_ROOT (default
# <repo>\staticfiles), then runs scripts\serve_lan.py in the foreground so the
# output is visible in the terminal / can be redirected by a supervisor.
param(
    [string]$Python = '',
    [string]$BindHost = '',
    [int]$Port = 0,
    [switch]$SkipCollectStatic
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $repoRoot

$envFile = Join-Path $repoRoot '.env.lan'
if (-not (Test-Path -LiteralPath $envFile)) {
    throw "Missing .env.lan. Copy .env.lan.example to .env.lan and set SECRET_KEY."
}

# Load simple KEY=VALUE lines into the current process.
Get-Content -LiteralPath $envFile -Encoding UTF8 | ForEach-Object {
    $line = $_.Trim()
    if (-not $line -or $line.StartsWith('#')) { return }
    $index = $line.IndexOf('=')
    if ($index -lt 1) { return }
    $name = $line.Substring(0, $index).Trim()
    $value = $line.Substring($index + 1).Trim()
    if ($value.Length -ge 2) {
        $first = $value.Substring(0, 1)
        $last = $value.Substring($value.Length - 1, 1)
        if (($first -eq '"' -and $last -eq '"') -or ($first -eq "'" -and $last -eq "'")) {
            $value = $value.Substring(1, $value.Length - 2)
        }
    }
    [Environment]::SetEnvironmentVariable($name, $value, 'Process')
}

if (-not $env:DJANGO_SETTINGS_MODULE) { $env:DJANGO_SETTINGS_MODULE = 'SBtools.settings.docker' }
if (-not $env:SECRET_KEY) { throw 'SECRET_KEY is empty in .env.lan.' }
if (-not $env:STATIC_ROOT) { $env:STATIC_ROOT = Join-Path $repoRoot 'staticfiles' }
if ($BindHost) { $env:BSB_LAN_HOST = $BindHost }
if ($Port -gt 0) { $env:BSB_LAN_PORT = [string]$Port }
if (-not $env:BSB_LAN_HOST) { $env:BSB_LAN_HOST = '0.0.0.0' }
if (-not $env:BSB_LAN_PORT) { $env:BSB_LAN_PORT = '8001' }

if (-not $Python) {
    $candidates = @(
        (Join-Path $repoRoot '.venv\Scripts\python.exe'),
        (Join-Path $repoRoot 'venv\Scripts\python.exe')
    )
    $Python = $candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if (-not $Python) {
        throw 'No virtualenv found at .venv or venv. Create one with "python -m venv .venv", install requirements, or pass -Python <path>.'
    }
}
if (-not (Test-Path -LiteralPath $Python)) { throw "Python not found: $Python" }

$logDir = Join-Path $repoRoot 'logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir 'lan.log'

if (-not $SkipCollectStatic) {
    & $Python (Join-Path $repoRoot 'manage.py') collectstatic --noinput *>> $logFile
    if ($LASTEXITCODE -ne 0) { throw "collectstatic failed; see $logFile" }
}

Write-Host "BFD Browser LAN starting on http://$($env:BSB_LAN_HOST):$($env:BSB_LAN_PORT)/"
Write-Host "Log file: $logFile"
& $Python (Join-Path $repoRoot 'scripts\serve_lan.py') 2>&1 | Tee-Object -FilePath $logFile -Append
exit $LASTEXITCODE
