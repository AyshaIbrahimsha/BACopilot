<#
.SYNOPSIS
    One-click local run of BA Copilot: prepares backend + frontend and starts both.

.DESCRIPTION
    - Finds Python 3.12, creates backend\.venv and installs dependencies if missing.
    - Creates backend\.env and frontend\.env.local from the examples if missing (never overwrites them).
    - Database: SQLite file (default, no server needed) or PostgreSQL from backend\.env (-Postgres).
    - Disables the Azure OpenAI fallback automatically when it is not configured.
    - Opens the API (http://localhost:8000) and web app (http://localhost:3000) in two windows.

.PARAMETER Postgres
    Use BAC_DATABASE_URL from backend\.env and run Alembic migrations instead of SQLite.

.PARAMETER ResetDb
    Delete the local SQLite database first (all local projects/documents are lost).

.PARAMETER NoLaunch
    Prepare everything but do not start the servers.

.EXAMPLE
    .\dev.ps1
    .\dev.ps1 -Postgres
    .\dev.ps1 -ResetDb
#>
[CmdletBinding()]
param(
    [switch]$Postgres,
    [switch]$ResetDb,
    [switch]$NoLaunch
)

$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot
$Backend = Join-Path $Root 'backend'
$Frontend = Join-Path $Root 'frontend'
$Venv = Join-Path $Backend '.venv'
$VenvPython = Join-Path $Venv 'Scripts\python.exe'
$SqliteRel = '.data/bacopilot.db'
$SqliteUrl = 'sqlite+aiosqlite:///./.data/bacopilot.db'

function Step($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
function Ok($msg) { Write-Host "    $msg" -ForegroundColor Green }
function Warn($msg) { Write-Host "    $msg" -ForegroundColor Yellow }
function Fail($msg) { Write-Host "ERROR: $msg" -ForegroundColor Red; exit 1 }

function Invoke-Checked([string]$exe, [string[]]$arguments, [string]$what) {
    & $exe @arguments
    if ($LASTEXITCODE -ne 0) { Fail "$what failed (exit code $LASTEXITCODE)" }
}

function Read-DotEnv([string]$path) {
    $values = @{}
    if (Test-Path $path) {
        foreach ($line in Get-Content $path) {
            $t = $line.Trim()
            if ($t -eq '' -or $t.StartsWith('#') -or -not $t.Contains('=')) { continue }
            $k, $v = $t.Split('=', 2)
            $values[$k.Trim()] = $v.Trim().Trim('"').Trim("'")
        }
    }
    return $values
}

function Test-Placeholder([string]$value) {
    return [string]::IsNullOrWhiteSpace($value) -or $value.Contains('<')
}

function Test-PortInUse([int]$port) {
    return $null -ne (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
}

function Find-Python {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
        (Join-Path $env:ProgramFiles 'Python312\python.exe')
    )
    foreach ($c in $candidates) { if (Test-Path $c) { return $c } }
    foreach ($name in 'py', 'python') {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        # Skip the Microsoft Store alias stub in WindowsApps.
        if ($cmd -and $cmd.Source -notlike '*WindowsApps*') { return $cmd.Source }
    }
    return $null
}

function Start-Window([string]$title, [string]$workdir, [string]$command) {
    # -EncodedCommand avoids every quoting problem with paths that contain spaces.
    $script = "`$Host.UI.RawUI.WindowTitle = '$title'; Set-Location -LiteralPath '$workdir'; $command"
    $encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($script))
    Start-Process powershell.exe -ArgumentList '-NoExit', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', $encoded | Out-Null
}

# ------------------------------------------------------------------ prerequisites
Step 'Checking prerequisites'
if (-not (Get-Command node -ErrorAction SilentlyContinue)) { Fail 'Node.js is not installed (https://nodejs.org, v20+).' }
Ok "Node $(node --version)"

if (-not (Test-Path $VenvPython)) {
    $python = Find-Python
    if (-not $python) {
        Fail 'Python 3.12 not found. Install it with:  winget install --id Python.Python.3.12 --scope user'
    }
    Step "Creating backend virtual environment with $python"
    if ((Split-Path $python -Leaf) -eq 'py.exe') {
        Invoke-Checked $python @('-3.12', '-m', 'venv', $Venv) 'Creating venv'
    } else {
        Invoke-Checked $python @('-m', 'venv', $Venv) 'Creating venv'
    }
    Invoke-Checked $VenvPython @('-m', 'pip', 'install', '--quiet', '--upgrade', 'pip') 'Upgrading pip'
    Step 'Installing backend dependencies (first run only, a few minutes)'
    Push-Location $Backend
    try { Invoke-Checked $VenvPython @('-m', 'pip', 'install', '--quiet', '-e', '.[dev]') 'pip install' }
    finally { Pop-Location }
}
Ok "Python $(& $VenvPython --version)"

if (-not (Test-Path (Join-Path $Frontend 'node_modules'))) {
    Step 'Installing frontend dependencies (first run only)'
    Push-Location $Frontend
    try { Invoke-Checked 'npm.cmd' @('install', '--no-audit', '--no-fund') 'npm install' }
    finally { Pop-Location }
}

# ------------------------------------------------------------------ configuration
Step 'Checking configuration'
$backendEnv = Join-Path $Backend '.env'
if (-not (Test-Path $backendEnv)) {
    Copy-Item (Join-Path $Backend '.env.example') $backendEnv
    Ok 'Created backend\.env from .env.example'
}
$frontendEnv = Join-Path $Frontend '.env.local'
if (-not (Test-Path $frontendEnv)) {
    Copy-Item (Join-Path $Frontend '.env.example') $frontendEnv
    Ok 'Created frontend\.env.local from .env.example'
}

$cfg = Read-DotEnv $backendEnv
$overrides = [ordered]@{}   # applied to the API process only; backend\.env is never modified

function Get-Setting([string[]]$names) {
    foreach ($n in $names) {
        $v = $cfg[$n]
        if (-not (Test-Placeholder $v)) { return $v }
        $v = [Environment]::GetEnvironmentVariable($n)
        if (-not (Test-Placeholder $v)) { return $v }
    }
    return $null
}

function Test-ProviderConfigured([string]$provider) {
    switch ($provider) {
        'gemini' { return $null -ne (Get-Setting @('GEMINI_API_KEY', 'GOOGLE_API_KEY', 'BAC_GEMINI_API_KEY')) }
        'claude' { return $null -ne (Get-Setting @('ANTHROPIC_API_KEY', 'BAC_ANTHROPIC_API_KEY')) }
        'azure_openai' { return $null -ne (Get-Setting @('BAC_AZURE_OPENAI_ENDPOINT')) }
        default { return $false }
    }
}

$keyHint = @{ gemini = 'GEMINI_API_KEY (free: https://aistudio.google.com/apikey)'; claude = 'ANTHROPIC_API_KEY'; azure_openai = 'BAC_AZURE_OPENAI_ENDPOINT' }
$primary = $cfg['BAC_LLM_PRIMARY']
if (Test-Placeholder $primary) { $primary = 'gemini' }
if (Test-ProviderConfigured $primary) {
    Ok "AI provider: $primary (configured)"
} else {
    Warn "AI provider '$primary' has no credentials: set $($keyHint[$primary]) in backend\.env."
    Warn 'Upload and parsing will work; extraction, stories, tests, gaps and review will fail until you add it.'
}
if ($primary -eq 'gemini') {
    Warn 'Gemini free tier: Google may use submitted content to improve its products - avoid confidential documents.'
}

$fallback = $cfg['BAC_LLM_FALLBACK']
if (-not (Test-Placeholder $fallback) -and $fallback -ne 'none' -and -not (Test-ProviderConfigured $fallback)) {
    $overrides['BAC_LLM_FALLBACK'] = 'none'
    Ok "Fallback '$fallback' not configured: disabled for this run"
}

$authDisabled = (Read-DotEnv $frontendEnv)['NEXT_PUBLIC_AUTH_DISABLED']
if ($cfg['BAC_AUTH_DISABLED'] -ne 'true' -or $authDisabled -ne 'true') {
    Warn 'Entra sign-in is enabled in backend\.env or frontend\.env.local; make sure the app registrations are configured.'
}

# ------------------------------------------------------------------ database
Push-Location $Backend
try {
    if ($Postgres) {
        Step 'Applying PostgreSQL migrations (Alembic)'
        if ($cfg['BAC_DATABASE_URL'] -notlike 'postgresql*') { Fail 'BAC_DATABASE_URL in backend\.env is not a PostgreSQL URL.' }
        Invoke-Checked (Join-Path $Venv 'Scripts\alembic.exe') @('upgrade', 'head') 'Alembic migration'
    } else {
        Step 'Preparing local SQLite database'
        if ($ResetDb -and (Test-Path $SqliteRel)) {
            Remove-Item $SqliteRel -Force
            Ok 'Deleted previous local database'
        }
        Invoke-Checked $VenvPython @('scripts/init_dev_db.py', $SqliteRel) 'SQLite initialisation'
        $overrides['BAC_DATABASE_URL'] = $SqliteUrl
    }
} finally { Pop-Location }

if ($NoLaunch) {
    Step 'Setup complete (-NoLaunch): servers not started'
    exit 0
}

# ------------------------------------------------------------------ launch
foreach ($port in 8000, 3000) {
    if (Test-PortInUse $port) { Fail "Port $port is already in use. Close the other server (or its window) and retry." }
}

Step 'Starting API on http://localhost:8000'
$envLines = ($overrides.GetEnumerator() | ForEach-Object { "`$env:$($_.Key) = '$($_.Value)'" }) -join '; '
if ($envLines) { $envLines += '; ' }
Start-Window 'BA Copilot API' $Backend "$envLines& '.\.venv\Scripts\uvicorn.exe' app.main:app --reload --port 8000"

Step 'Starting web app on http://localhost:3000'
Start-Window 'BA Copilot Web' $Frontend 'npm.cmd run dev'

Step 'Waiting for the API to become healthy'
$healthy = $false
for ($i = 0; $i -lt 60; $i++) {
    try {
        $r = Invoke-WebRequest -Uri 'http://localhost:8000/health' -UseBasicParsing -TimeoutSec 2
        if ($r.StatusCode -eq 200) { $healthy = $true; break }
    } catch { Start-Sleep -Seconds 1 }
}
if ($healthy) { Ok 'API is up (docs: http://localhost:8000/docs)' }
else { Warn 'API did not answer within 60s - check the "BA Copilot API" window for errors.' }

Step 'Waiting for the web app'
for ($i = 0; $i -lt 90; $i++) {
    if (Test-PortInUse 3000) { break }
    Start-Sleep -Seconds 1
}
Start-Process 'http://localhost:3000'
Ok 'Opened http://localhost:3000 - close the two server windows to stop.'
