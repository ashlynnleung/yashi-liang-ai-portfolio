# ReproJourney - start the demo (Windows PowerShell 5.1+). Run by double-clicking 2_start_demo.bat.
# Keep this window open while you use the app. Close it (or press Ctrl+C) to stop the server.
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
$root = (Get-Location).Path
$port = if ($env:RJ_PORT) { $env:RJ_PORT } else { '8000' }

function Stop-Here($text) { Write-Host ""; Write-Host "STOP: $text" -ForegroundColor Red; exit 1 }
function Native($exe, [string[]]$arguments) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try { $out = & $exe @arguments 2>&1 | ForEach-Object { "$_" }; return @{ Code = $LASTEXITCODE; Out = ($out -join "`n") } }
    finally { $ErrorActionPreference = $old }
}

$venvPy = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $venvPy) -or -not (Test-Path '.env')) { Stop-Here "Setup has not been run yet. Double-click 1_setup.bat first." }

Write-Host "Checking Docker..."
if ((Native 'docker' @('info')).Code -ne 0) { Stop-Here "Docker Desktop is not running. Open it, wait for 'Engine running', then start again." }
$r = Native 'docker' @('compose', 'up', '-d', 'db')
if ($r.Code -ne 0) { Write-Host $r.Out; Stop-Here "Could not start the database container." }
$healthy = $false
for ($i = 0; $i -lt 60; $i++) {
    $id = (Native 'docker' @('compose', 'ps', '-q', 'db')).Out.Trim()
    if ($id -and (Native 'docker' @('inspect', '-f', '{{.State.Health.Status}}', $id)).Out.Trim() -eq 'healthy') { $healthy = $true; break }
    Start-Sleep 2
}
if (-not $healthy) { Stop-Here "The database is not healthy. Run: docker compose logs db" }

Write-Host "Checking Ollama..."
function Ollama-Up { try { (Invoke-WebRequest 'http://127.0.0.1:11434/api/tags' -UseBasicParsing -TimeoutSec 4).StatusCode -eq 200 } catch { $false } }
if (-not (Ollama-Up)) {
    if (Get-Command ollama -ErrorAction SilentlyContinue) { Start-Process -FilePath 'ollama' -ArgumentList 'serve' -WindowStyle Hidden | Out-Null; for ($i = 0; $i -lt 15 -and -not (Ollama-Up); $i++) { Start-Sleep 2 } }
}
if (-not (Ollama-Up)) { Write-Host "Warning: Ollama is not answering. Questions to Pip will fail until you start the Ollama app." -ForegroundColor Yellow }
else {
    # load the answering model into memory now, so the first question is not slow
    Start-Job -ScriptBlock { try { Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:11434/api/generate' -ContentType 'application/json' -Body '{"model":"llama3.2:3b","prompt":"hi","stream":false,"keep_alive":"60m"}' -TimeoutSec 300 | Out-Null } catch { } } | Out-Null
}

$busy = Get-NetTCPConnection -LocalPort ([int]$port) -State Listen -ErrorAction SilentlyContinue
if ($busy) { Stop-Here "Port $port is already in use (is the app already running in another window?)." }

# open the browser once the server answers
Start-Job -ScriptBlock { param($p) for ($i = 0; $i -lt 60; $i++) { try { if ((Invoke-WebRequest "http://127.0.0.1:$p/health" -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200) { Start-Process "http://localhost:$p/"; return } } catch { } Start-Sleep 2 } } -ArgumentList $port | Out-Null

Write-Host ""
Write-Host "Starting ReproJourney (the patient page opens by itself). The three roles have their own addresses:" -ForegroundColor Green
Write-Host "   Patient    http://localhost:$port/"
Write-Host "   Clinician  http://clinician.localhost:$port/"
Write-Host "   Auditor    http://audit.localhost:$port/"
Write-Host "   (use Chrome or Edge; the clinician and auditor addresses need no setup)"
Write-Host "Leave this window open. Press Ctrl+C to stop." -ForegroundColor Green
Write-Host ""
& $venvPy -m uvicorn main:app --port $port
