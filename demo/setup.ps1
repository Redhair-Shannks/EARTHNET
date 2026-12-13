<#
One-time setup to run the whole of PrithviNet (React app, Express API, document RAG
service) on this Windows machine for a free demo. Safe to run again.

  powershell -ExecutionPolicy Bypass -File demo\setup.ps1          # install everything
  powershell -ExecutionPolicy Bypass -File demo\setup.ps1 -Seed    # also load demo data (WIPES the database)

Then start it with demo\start.ps1. See demo\README.md.
#>
param(
    [switch]$Seed,        # run backend\utils\seed.js: deletes ALL users, industries, reports... and loads demo data
    [string]$Python = ""  # Python 3.10-3.12 to build the venv with (default: the py launcher's 3.12, else python)
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'
$chatbot = Join-Path $root 'pollution chatbot\backend'
# Windows limits paths to 260 characters and pip's files sit deep inside a venv, so a project
# in a long folder gets its venv in a short one (demo\start.ps1 looks in the same places).
$venvDir = Join-Path $chatbot 'venv'
if ($venvDir.Length -gt 110) { $venvDir = Join-Path $HOME '.prithvinet-venv' }
$venvPy = Join-Path $venvDir 'Scripts\python.exe'

function Write-Step($text) { Write-Host "`n== $text" -ForegroundColor Cyan }
function Test-Command($name) { return [bool](Get-Command $name -ErrorAction SilentlyContinue) }
function Invoke-Checked($exe, [string[]]$arguments, $dir) {
    Push-Location $dir
    # Windows PowerShell turns a program's stderr warnings into errors under 'Stop';
    # the exit code is what says whether it worked.
    $ErrorActionPreference = 'Continue'
    try {
        & $exe @arguments
        if ($LASTEXITCODE -ne 0) { throw "'$exe $($arguments -join ' ')' failed (exit $LASTEXITCODE) in $dir" }
    } finally { Pop-Location; $ErrorActionPreference = 'Stop' }
}
function Get-EnvValue($file, $name) {
    if (-not (Test-Path $file)) { return "" }
    $line = Get-Content $file | Where-Object { $_ -match "^\s*$name\s*=" } | Select-Object -First 1
    if (-not $line) { return "" }
    return ($line -replace "^\s*$name\s*=\s*", "").Trim().Trim('"').Trim("'")
}
function New-Secret { $b = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b); return -join ($b | ForEach-Object { $_.ToString('x2') }) }

Write-Step "Checking tools"
foreach ($tool in 'node', 'npm') { if (-not (Test-Command $tool)) { throw "$tool is not installed. Install Node.js 18+ (winget install OpenJS.NodeJS.LTS)." } }
if (-not $Python) {
    if (Test-Command 'py') {
        $ErrorActionPreference = 'Continue'
        $found = & py -3.12 -c "import sys; print(sys.executable)" 2>$null
        $ErrorActionPreference = 'Stop'
        if ($LASTEXITCODE -eq 0 -and $found) { $Python = $found.Trim() }
    }
    if (-not $Python -and (Test-Command 'python')) { $Python = (Get-Command python).Source }
}
if (-not $Python) { throw "Python 3.10-3.12 not found. Install it (winget install Python.Python.3.12)." }
Write-Host "node $(node --version), Python at $Python"
$tesseract = (Get-Command tesseract -ErrorAction SilentlyContinue).Source
if (-not $tesseract -and (Test-Path "$env:ProgramFiles\Tesseract-OCR\tesseract.exe")) { $tesseract = "$env:ProgramFiles\Tesseract-OCR\tesseract.exe" }
if ($tesseract) {
    $ErrorActionPreference = 'Continue'
    $langs = (& $tesseract --list-langs 2>&1 | ForEach-Object { "$_" }) -join ' '
    $ErrorActionPreference = 'Stop'
    if ($langs -notmatch '\bhin\b') { Write-Warning "Tesseract has no Hindi pack (hin); Hindi scans will be read as English. See pollution chatbot\README.md." }
} else {
    Write-Warning "Tesseract is not installed: scans and photos will not be OCR'd (winget install --id UB-Mannheim.TesseractOCR)."
}
if (-not (Test-Command 'cloudflared') -and -not (Test-Path "${env:ProgramFiles(x86)}\cloudflared\cloudflared.exe")) {
    Write-Host "cloudflared not found: needed only for a public link (winget install --id Cloudflare.cloudflared)." -ForegroundColor Yellow
}

Write-Step "Settings files (.env)"
$backendEnv = Join-Path $backend '.env'
$chatbotEnv = Join-Path $chatbot '.env'
$token = Get-EnvValue $backendEnv 'RAG_SERVICE_TOKEN'
if (-not $token) { $token = Get-EnvValue $chatbotEnv 'RAG_SERVICE_TOKEN' }
if (-not $token) { $token = New-Secret }
if (-not (Test-Path $backendEnv)) {
    @"
# Express backend. Fill in MONGODB_URI and GEMINI_API_KEY; demo\start.ps1 passes both to the chatbot service too.
MONGODB_URI=
GEMINI_API_KEY=
JWT_SECRET=$(New-Secret)
JWT_EXPIRES_IN=7d
PORT=5000
NODE_ENV=production
RAG_SERVICE_URL=http://127.0.0.1:8000
RAG_SERVICE_TOKEN=$token
MAX_UPLOAD_MB=25
"@ | Set-Content -Encoding utf8 $backendEnv
    Write-Host "Created backend\.env"
}
if (-not (Test-Path $chatbotEnv)) {
    @"
# Chatbot + document RAG service. MONGO_URI and GEMINI_API_KEY come from backend\.env when started with demo\start.ps1.
RAG_SERVICE_TOKEN=$token
OCR_LANGUAGES=eng+hin
"@ | Set-Content -Encoding utf8 $chatbotEnv
    Write-Host "Created pollution chatbot\backend\.env"
}
if ((Get-EnvValue $backendEnv 'RAG_SERVICE_TOKEN') -ne (Get-EnvValue $chatbotEnv 'RAG_SERVICE_TOKEN')) {
    Write-Warning "RAG_SERVICE_TOKEN differs between backend\.env and pollution chatbot\backend\.env; documents will not work until they match."
}
if (-not (Get-EnvValue $backendEnv 'MONGODB_URI')) { Write-Warning "Set MONGODB_URI in backend\.env before starting (see demo\README.md)." }
if (-not (Get-EnvValue $backendEnv 'GEMINI_API_KEY') -and -not (Get-EnvValue $chatbotEnv 'GEMINI_API_KEY')) {
    Write-Warning "Set GEMINI_API_KEY in backend\.env (free key: https://aistudio.google.com/apikey)."
}

Write-Step "Python service (venv, packages: a few minutes the first time)"
if ($venvDir -ne (Join-Path $chatbot 'venv')) { Write-Host "Project path is long, so the venv goes in $venvDir" }
if (-not (Test-Path $venvPy)) { Invoke-Checked $Python @('-m', 'venv', $venvDir) $chatbot }
Invoke-Checked $venvPy @('-m', 'pip', 'install', '--quiet', '--upgrade', 'pip') $chatbot
# CPU-only torch is far smaller than the default CUDA build; it is only used by the reranker.
Invoke-Checked $venvPy @('-m', 'pip', 'install', '--quiet', 'torch', '--index-url', 'https://download.pytorch.org/whl/cpu') $chatbot
Invoke-Checked $venvPy @('-m', 'pip', 'install', '--quiet', '-r', 'requirements.txt') $chatbot
Write-Host "Downloading the reranker model now, so the first question is not slow..."
# No double quotes in -c code: Windows PowerShell 5.1 strips them on the way to the program.
Invoke-Checked $venvPy @('-c', 'from app.rag.reranker import CrossEncoderReranker as R; r = R(); print(''reranker ready:'', r.name, ''on'', r.device)') $chatbot

Write-Step "Express backend and React app"
foreach ($dir in $backend, $frontend) {
    # npm ci installs exactly what package-lock.json says and never rewrites it.
    try { Invoke-Checked 'npm' @('ci', '--no-audit', '--no-fund') $dir }
    catch {
        Write-Warning "npm ci failed in $dir ($_); falling back to npm install"
        Invoke-Checked 'npm' @('install', '--no-audit', '--no-fund') $dir
    }
}
$env:CI = 'false'  # CRA treats warnings as errors when CI=true
Invoke-Checked 'npm' @('run', 'build') $frontend

if ($Seed) {
    Write-Step "Loading demo data (this deletes existing data in the database)"
    if (-not (Get-EnvValue $backendEnv 'MONGODB_URI')) { throw "Set MONGODB_URI in backend\.env first." }
    Invoke-Checked 'npm' @('run', 'seed') $backend
}

Write-Host "`nSetup done. Start the demo with:  powershell -ExecutionPolicy Bypass -File demo\start.ps1" -ForegroundColor Green
