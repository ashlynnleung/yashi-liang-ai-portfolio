# ReproJourney - one-time setup for a team member (Windows PowerShell 5.1+).
# Run by double-clicking 1_setup.bat in the project folder. Safe to run again: it only does what is still missing.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
$root = (Get-Location).Path

function Step($text) { Write-Host ""; Write-Host "=== $text ===" -ForegroundColor Cyan }
function Ok($text)   { Write-Host "  OK  $text" -ForegroundColor Green }
function Stop-Here($text) { Write-Host ""; Write-Host "STOP: $text" -ForegroundColor Red; exit 1 }
function Native($exe, [string[]]$arguments) {   # run a program, return its output, never throw on stderr noise
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & $exe @arguments 2>&1 | ForEach-Object { "$_" }; return @{ Code = $LASTEXITCODE; Out = ($out -join "`n") } }
    finally { $ErrorActionPreference = $old }
}

if ($root -match '\s') { Write-Host "Warning: the folder path contains spaces ($root). If anything fails, move the folder to something like C:\ReproJourney." -ForegroundColor Yellow }

# ---- 1. Python 3.11 - 3.12 (3.11 recommended; 3.10 and 3.13 are not supported) ----
Step "1/8  Python"
$python = $null
foreach ($candidate in @(@('py', '-3.11'), @('py', '-3.12'), @('python'), @('python3'))) {
    if (-not (Get-Command $candidate[0] -ErrorAction SilentlyContinue)) { continue }
    $args2 = @(); if ($candidate.Count -gt 1) { $args2 += $candidate[1] }; $args2 += '--version'
    $r = Native $candidate[0] $args2
    if ($r.Code -eq 0 -and $r.Out -match 'Python (3)\.(\d+)\.(\d+)') {
        $minor = [int]$Matches[2]
        if ($minor -ge 11 -and $minor -le 12) { $python = $candidate; Ok ("{0} ({1})" -f $r.Out.Trim(), ($candidate -join ' ')); break }
    }
}
if (-not $python) { Stop-Here "Python 3.11 or 3.12 was not found (3.11 is recommended; 3.10 and 3.13 are not supported). Install Python 3.11.9 from python.org and tick 'Add python.exe to PATH', then run this again." }

# ---- 2. Docker ----
Step "2/8  Docker Desktop"
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { Stop-Here "Docker is not installed. Install Docker Desktop, restart the computer, open Docker Desktop once, then run this again." }
$r = Native 'docker' @('info')
if ($r.Code -ne 0) { Stop-Here "Docker is installed but not running. Open Docker Desktop and wait until it says 'Engine running' (bottom left), then run this again." }
Ok "Docker engine is running"

# ---- 3. Ollama ----
Step "3/8  Ollama"
if (-not (Get-Command ollama -ErrorAction SilentlyContinue)) { Stop-Here "Ollama is not installed. Install it from ollama.com/download, then run this again." }
function Ollama-Up { try { (Invoke-WebRequest 'http://127.0.0.1:11434/api/tags' -UseBasicParsing -TimeoutSec 4).StatusCode -eq 200 } catch { $false } }
if (-not (Ollama-Up)) {
    Write-Host "  Ollama is not answering; starting it..."
    Start-Process -FilePath 'ollama' -ArgumentList 'serve' -WindowStyle Hidden | Out-Null
    for ($i = 0; $i -lt 20 -and -not (Ollama-Up); $i++) { Start-Sleep 2 }
}
if (-not (Ollama-Up)) { Stop-Here "Ollama does not answer on port 11434. Start the Ollama app (system tray) and run this again." }
Ok "Ollama is answering"

# ---- 4. Python packages ----
Step "4/8  Python packages (first time: 5 to 15 minutes)"
$venvPy = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $venvPy)) {
    $a = @(); if ($python.Count -gt 1) { $a += $python[1] }; $a += @('-m', 'venv', '.venv')
    $r = Native $python[0] $a
    if ($r.Code -ne 0) { Stop-Here "Could not create the Python environment: $($r.Out)" }
}
$r = Native $venvPy @('-m', 'pip', 'install', '--upgrade', 'pip', '--disable-pip-version-check', '-q')
$r = Native $venvPy @('-m', 'pip', 'install', '-r', 'requirements-team.txt', '--disable-pip-version-check')
if ($r.Code -ne 0) { Write-Host $r.Out; Stop-Here "Installing the Python packages failed (see the message above). Check the internet connection and run this again." }
Ok "Python packages installed"

# ---- 5. .env ----
Step "5/8  Settings (.env)"
if (-not (Test-Path '.env')) {
    function New-Token { $b = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); -join ($b | ForEach-Object { $_.ToString('x2') }) }
    $text = Get-Content '.env.example' -Raw
    $text = $text -replace '(?m)^CLINICIAN_TOKEN=.*$', ("CLINICIAN_TOKEN=" + (New-Token))
    $text = $text -replace '(?m)^AUDITOR_TOKEN=.*$', ("AUDITOR_TOKEN=" + (New-Token))
    $text = $text -replace '(?m)^SESSION_SECRET=.*$', ('SESSION_SECRET=' + (New-Token))
    $text = $text -replace '(?m)^DEMO_AUTOLOGIN=.*$', 'DEMO_AUTOLOGIN=1'
    [IO.File]::WriteAllText((Join-Path $root '.env'), $text, (New-Object Text.UTF8Encoding($false)))
    Ok ".env created (random role tokens, quick access ON for this computer)"
} else { Ok ".env already exists (left as it is)" }

# ---- 6. Database ----
Step "6/8  Database (Docker)"
$r = Native 'docker' @('compose', 'up', '-d', 'db')
if ($r.Code -ne 0) { Write-Host $r.Out; Stop-Here "Could not start the database container. Is port 5432 used by another program (for example a local PostgreSQL)?" }
$healthy = $false
for ($i = 0; $i -lt 60; $i++) {
    $id = (Native 'docker' @('compose', 'ps', '-q', 'db')).Out.Trim()
    if ($id) { $h = Native 'docker' @('inspect', '-f', '{{.State.Health.Status}}', $id); if ($h.Out.Trim() -eq 'healthy') { $healthy = $true; break } }
    Start-Sleep 2
}
if (-not $healthy) { Stop-Here "The database did not become healthy in 2 minutes. Run: docker compose logs db" }
Ok "Database container is healthy"
foreach ($m in @('002_clinician_handoffs.sql', '003_handoff_trigger.sql', '004_records_withdrawn.sql', '005_password_login.sql')) {   # idempotent; a no-op on a new database
    $r = Native $venvPy @('scripts\apply_migration.py', "db\migrations\$m")
    if ($r.Code -ne 0) { Write-Host $r.Out; Stop-Here "Could not apply $m" }
}
Ok "Database structure is up to date"

# ---- 7. Knowledge base ----
Step "7/8  Knowledge base for the guideline answers"
$count = Native $venvPy @('-c', "import psycopg; from config import settings; print(psycopg.connect(settings.database_url).execute('select count(*) from knowledge_chunks').fetchone()[0])")
if ($count.Code -ne 0) { Write-Host $count.Out; Stop-Here "Could not read the database. Check that DATABASE_URL in .env matches the Docker settings." }
if ([int]($count.Out.Trim().Split("`n")[-1]) -eq 0) {
    if (-not (Test-Path 'knowledge\backups\knowledge_chunks.csv.gz')) { Stop-Here "knowledge\backups\knowledge_chunks.csv.gz is missing from the package." }
    Write-Host "  Importing the guideline chunks (about 13,000, takes 2 to 6 minutes)..."
    $r = Native $venvPy @('db\seeds\knowledge_chunks_transfer.py', 'import')
    if ($r.Code -ne 0) { Write-Host $r.Out; Stop-Here "The knowledge import failed (see above)." }
    Ok "Knowledge chunks imported"
} else { Ok ("{0} knowledge chunks already in the database" -f $count.Out.Trim().Split("`n")[-1]) }

# ---- 8. Language models ----
Step "8/8  Language models (first time: about 2.5 GB download)"
$have = (Native 'ollama' @('list')).Out
foreach ($model in @('llama3.2:3b', 'nomic-embed-text')) {
    if ($have -match [regex]::Escape($model.Split(':')[0] + $(if ($model.Contains(':')) { ':' + $model.Split(':')[1] } else { '' }))) { Ok "$model already downloaded"; continue }
    Write-Host "  Downloading $model ..."
    & ollama pull $model
    if ($LASTEXITCODE -ne 0) { Stop-Here "Could not download $model. Check the internet connection and run this again." }
    Ok "$model downloaded"
}

Write-Host ""
Write-Host "Setup finished. Next: double-click 2_start_demo.bat" -ForegroundColor Green
