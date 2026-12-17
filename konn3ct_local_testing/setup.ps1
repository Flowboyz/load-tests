$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

Write-Host "=== Setting up konn3ct_local_testing ===" -ForegroundColor Cyan

$hasUv = Get-Command uv -ErrorAction SilentlyContinue
if ($hasUv) {
    Write-Host "Using uv (fast, disk-cached virtualenv)..." -ForegroundColor Green
    if (-not (Test-Path ".venv\Scripts\python.exe")) {
        uv venv .venv
    }
    uv pip install --python .venv\Scripts\python.exe -r requirements.txt
} else {
    if (-not (Test-Path ".venv\Scripts\python.exe")) {
        Write-Host "Creating Python virtual environment (.venv)..."
        if (Get-Command py -ErrorAction SilentlyContinue) {
            py -3.12 -m venv .venv
        } else {
            python -m venv .venv
        }
    }
    .\.venv\Scripts\python.exe -m pip install --upgrade pip
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
}

Write-Host "Installing Playwright Chromium (or skip if system Chrome/Edge already present)..."
try {
    .\.venv\Scripts\python.exe -m playwright install chromium
} catch {
    Write-Warning "Playwright Chromium download failed; BrowserHarness will fall back to system Chrome/Edge."
}

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env from .env.example (edit URLs or use Dashboard UI)."
}

Write-Host ""
Write-Host "Setup complete! Quick start:" -ForegroundColor Green
Write-Host "  1. Start Local Web Dashboard: .\.venv\Scripts\python.exe cli.py dashboard"
Write-Host "  2. List scenarios:            .\.venv\Scripts\python.exe cli.py list"
Write-Host "  3. Run HF001.1 audio suite:   .\.venv\Scripts\python.exe cli.py run hf001_two_party_audio --env local --quick"
