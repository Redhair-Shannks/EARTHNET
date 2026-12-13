<#
Start the whole PrithviNet demo on this machine: the document/chatbot service (private,
127.0.0.1:8000) and Express serving both the API and the React app (port 5000).
With -Public it also opens a free tunnel (no account needed) and prints an https:// link
anyone can open while this window stays open: a Cloudflare quick tunnel, or localhost.run
over ssh if Cloudflare's is unreachable (some networks block it). Enter or Ctrl+C stops everything.

  powershell -ExecutionPolicy Bypass -File demo\start.ps1                          # http://localhost:5000
  powershell -ExecutionPolicy Bypass -File demo\start.ps1 -Public                  # plus a public https link
  powershell -ExecutionPolicy Bypass -File demo\start.ps1 -Tunnel localhostrun     # pick the tunnel yourself

Run demo\setup.ps1 once first. Settings come from backend\.env (MONGODB_URI and
GEMINI_API_KEY are passed on to the chatbot service, so they only need to be set there).
#>
param(
    [switch]$Public,
    [ValidateSet('auto', 'cloudflare', 'localhostrun')]
    [string]$Tunnel = 'auto',  # giving it implies -Public
    [int]$Port = 5000,
    [string]$Python = ""   # default: the venv demo\setup.ps1 made
)
$ErrorActionPreference = 'Stop'
if ($PSBoundParameters.ContainsKey('Tunnel')) { $Public = $true }
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root 'backend'
$chatbot = Join-Path $root 'pollution chatbot\backend'
$logs = Join-Path $PSScriptRoot 'logs'
if (-not $Python) {
    $Python = Join-Path $chatbot 'venv\Scripts\python.exe'
    # demo\setup.ps1 puts the venv here when the project folder path is long
    if (-not (Test-Path $Python)) { $Python = Join-Path $HOME '.prithvinet-venv\Scripts\python.exe' }
}
New-Item -ItemType Directory -Force $logs | Out-Null

function Get-EnvValue($file, $name) {
    if (-not (Test-Path $file)) { return "" }
    $line = Get-Content $file | Where-Object { $_ -match "^\s*$name\s*=" } | Select-Object -First 1
    if (-not $line) { return "" }
    return ($line -replace "^\s*$name\s*=\s*", "").Trim().Trim('"').Trim("'")
}
function Test-PortFree($p) {
    $listener = $null
    try { $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, $p); $listener.Start(); return $true }
    catch { return $false }
    finally { if ($listener) { $listener.Stop() } }
}
function Stop-Tree($id) {
    # .NET calls only: once Ctrl+C or a closed window is stopping the script, Windows
    # PowerShell abandons cleanup at the first pipeline or cmdlet, but still runs these.
    try {
        $psi = [Diagnostics.ProcessStartInfo]::new("$env:SystemRoot\System32\taskkill.exe", "/PID $id /T /F")
        $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
        $psi.RedirectStandardOutput = $true; $psi.RedirectStandardError = $true
        [void][Diagnostics.Process]::Start($psi).WaitForExit(10000)
    } catch { }
}
# What this script started, so a run whose window was closed can be cleaned up next time.
$pidFile = Join-Path $logs 'running.txt'
function Add-Started($proc) {
    $script:started += $proc
    Add-Content -Encoding ascii $pidFile "$($proc.Id)|$($proc.ProcessName)|$($proc.StartTime.Ticks)"
}
function Stop-Leftovers {
    if (-not (Test-Path $pidFile)) { return 0 }
    $stopped = 0
    foreach ($line in Get-Content $pidFile) {
        $id, $name, $ticks = $line -split '\|'
        $proc = Get-Process -Id ([int]$id) -ErrorAction SilentlyContinue
        # Same id, name and start time: really ours, not a new process that reused the id.
        try { $ours = $proc -and $proc.ProcessName -eq $name -and $proc.StartTime.Ticks -eq [long]$ticks } catch { $ours = $false }
        if ($ours) { Write-Host "Stopping $name (PID $id), left running by an earlier demo window"; Stop-Tree $proc.Id; $stopped++ }
    }
    Remove-Item $pidFile -ErrorAction SilentlyContinue
    return $stopped
}
function Wait-Http($url, $seconds, $proc, $log) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        if ($proc.HasExited) { throw "It stopped while starting. Last lines of ${log}:`n$((Get-Content $log -Tail 15) -join "`n")" }
        try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 $url | Out-Null; return } catch { Start-Sleep -Milliseconds 700 }
    }
    throw "Not ready after $seconds s ($url). See $log"
}

# ── Checks ──
$backendEnv = Join-Path $backend '.env'
$chatbotEnv = Join-Path $chatbot '.env'
if (-not (Test-Path $Python)) { throw "Python service not set up. Run demo\setup.ps1 first." }
if (-not (Test-Path (Join-Path $root 'frontend\build\index.html'))) { throw "React app not built. Run demo\setup.ps1 first." }
# An environment variable that is already set wins over the .env files (handy on a server).
$mongo = $env:MONGODB_URI
if (-not $mongo) { $mongo = Get-EnvValue $backendEnv 'MONGODB_URI' }
if (-not $mongo) { throw "MONGODB_URI is empty in backend\.env. See demo\README.md (step 2)." }
$gemini = $env:GEMINI_API_KEY
if (-not $gemini) { $gemini = Get-EnvValue $backendEnv 'GEMINI_API_KEY' }
if (-not $gemini) { $gemini = Get-EnvValue $chatbotEnv 'GEMINI_API_KEY' }
if (-not $gemini) { Write-Warning "GEMINI_API_KEY is not set: uploads will fail at the embedding step and the assistant cannot answer." }
if ((Get-EnvValue $backendEnv 'RAG_SERVICE_TOKEN') -ne (Get-EnvValue $chatbotEnv 'RAG_SERVICE_TOKEN')) {
    throw "RAG_SERVICE_TOKEN must be the same in backend\.env and pollution chatbot\backend\.env (demo\setup.ps1 creates both)."
}
if ((Stop-Leftovers) -gt 0) { Start-Sleep -Seconds 1 }
foreach ($p in 8000, $Port) { if (-not (Test-PortFree $p)) { throw "Port $p is already in use by another program. Stop it and try again." } }

# ── Public link ──
function Find-Cloudflared {
    # A terminal opened before cloudflared was installed does not have it on PATH yet.
    $exe = (Get-Command cloudflared -ErrorAction SilentlyContinue).Source
    if (-not $exe) {
        $exe = @("${env:ProgramFiles(x86)}\cloudflared\cloudflared.exe", "$env:ProgramFiles\cloudflared\cloudflared.exe") |
            Where-Object { Test-Path $_ } | Select-Object -First 1
    }
    return $exe
}
function Read-TunnelOutput($t) {
    return (@($t.Files | ForEach-Object { if (Test-Path $_) { Get-Content $_ -Raw } }) -join "`n")
}
function Get-TunnelUrl($t) {
    $found = [regex]::Matches((Read-TunnelOutput $t), $t.Pattern)
    if ($found.Count -eq 0) { return $null }
    $url = $found[$found.Count - 1].Value  # the latest, in case the address was renewed
    if ($url -notmatch '^https://') { $url = "https://$url" }
    return $url
}
function Open-Tunnel($provider) {
    $out = Join-Path $logs "tunnel-$provider.log"
    $err = Join-Path $logs "tunnel-$provider.err.log"
    foreach ($f in $out, $err) { if (Test-Path $f) { Remove-Item $f } }
    if ($provider -eq 'cloudflare') {
        $exe = Find-Cloudflared
        if (-not $exe) { Write-Warning "cloudflared is not installed (winget install --id Cloudflare.cloudflared)."; return $null }
        Write-Host "Opening a free Cloudflare quick tunnel ..."
        $arguments = @('tunnel', '--no-autoupdate', '--url', "http://127.0.0.1:$Port")
        $pattern = 'https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com'   # api.trycloudflare.com shows up in errors
        $failure = 'failed to request quick Tunnel[^\r\n]*'   # other 'failed to' lines are retries it recovers from
    } else {
        $exe = (Get-Command ssh -ErrorAction SilentlyContinue).Source
        if (-not $exe) { Write-Warning "ssh is missing (Settings > System > Optional features > OpenSSH Client)."; return $null }
        Write-Host "Opening a free localhost.run tunnel (over ssh) ..."
        $knownHosts = Join-Path $logs 'known_hosts'
        # Keep localhost.run's host key in demo\logs rather than your own ~\.ssh (ssh splits this
        # option at spaces, so a folder path with a space falls back to the default file).
        $keyFile = if ($knownHosts -notmatch '\s') { @('-o', "UserKnownHostsFile=$knownHosts") } else { @() }
        $arguments = @('-T', '-o', 'StrictHostKeyChecking=accept-new') + $keyFile + @(
            '-o', 'BatchMode=yes', '-o', 'ServerAliveInterval=30', '-o', 'ExitOnForwardFailure=yes', '-o', 'ConnectTimeout=20',
            '-R', "80:127.0.0.1:$Port", 'nokey@localhost.run', '--', '--output', 'json')
        $pattern = '[a-z0-9-]+(\.[a-z0-9-]+)*\.lhr\.life'
        # ssh's own errors, matched with case: the welcome banner mentions "permission denied" in passing.
        $failure = 'Permission denied \([^\r\n]*|Connection (refused|timed out|closed by)[^\r\n]*|Could not resolve[^\r\n]*'
    }
    # Empty input: left on this console, ssh waits on the keyboard and never prints the link.
    $noInput = Join-Path $logs 'empty-input.txt'
    [IO.File]::WriteAllText($noInput, '')
    $proc = Start-Process -FilePath $exe -ArgumentList $arguments -WindowStyle Hidden -PassThru `
        -RedirectStandardInput $noInput -RedirectStandardOutput $out -RedirectStandardError $err
    Add-Started $proc
    $t = @{ Name = $provider; Process = $proc; Files = @($out, $err); Pattern = $pattern; Url = $null }
    $deadline = (Get-Date).AddSeconds(45)
    while ((Get-Date) -lt $deadline -and -not $proc.HasExited) {
        Start-Sleep -Milliseconds 700
        $t.Url = Get-TunnelUrl $t
        if ($t.Url) { return $t }
        if ([regex]::IsMatch((Read-TunnelOutput $t), $failure)) { break }   # case-sensitive, unlike -match
    }
    $why = [regex]::Match((Read-TunnelOutput $t), $failure).Value
    if (-not $why) { $why = if ($proc.HasExited) { "it stopped (exit code $($proc.ExitCode))" } else { 'no link after 45 seconds' } }
    Write-Warning "The $provider tunnel did not open: $why (log: $err)"
    if (-not $proc.HasExited) { Stop-Tree $proc.Id }
    return $null
}

# ── Start ──
# Child processes inherit these; dotenv never overrides a variable that is already set.
$env:MONGODB_URI = $mongo
$env:MONGO_URI = $mongo   # the Python service's name for it
if ($gemini) { $env:GEMINI_API_KEY = $gemini }
$env:RAG_SERVICE_URL = 'http://127.0.0.1:8000'   # not "localhost": Node may try IPv6 (::1) first
$env:AI_SERVICE_URL = 'http://127.0.0.1:8000'    # the chatbot, same service
$env:PORT = "$Port"
$env:BIND_HOST = '127.0.0.1'   # only this computer (and the tunnel) can connect, not the Wi-Fi
$env:NODE_ENV = 'production'   # no stack traces or file paths in error replies
$env:PYTHONIOENCODING = 'utf-8'
$env:RERANK_PRELOAD = '1'   # load the reranker in the background now, not on the first question

$started = @()
try {
    Write-Host "Starting the document/chatbot service on 127.0.0.1:8000 (private) ..."
    $rag = Start-Process -FilePath $Python -WorkingDirectory $chatbot -WindowStyle Hidden -PassThru `
        -ArgumentList '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000' `
        -RedirectStandardOutput (Join-Path $logs 'rag.out.log') -RedirectStandardError (Join-Path $logs 'rag.log')
    Add-Started $rag
    Wait-Http 'http://127.0.0.1:8000/' 120 $rag (Join-Path $logs 'rag.log')

    Write-Host "Starting the app and API on port $Port ..."
    $node = (Get-Command node).Source
    $api = Start-Process -FilePath $node -WorkingDirectory $backend -WindowStyle Hidden -PassThru `
        -ArgumentList 'server.js' `
        -RedirectStandardOutput (Join-Path $logs 'api.log') -RedirectStandardError (Join-Path $logs 'api.err.log')
    Add-Started $api
    Wait-Http "http://127.0.0.1:$Port/health" 60 $api (Join-Path $logs 'api.err.log')

    $link = $null
    if ($Public) {
        $providers = if ($Tunnel -eq 'auto') { @('cloudflare', 'localhostrun') } else { @($Tunnel) }
        foreach ($provider in $providers) {
            $link = Open-Tunnel $provider
            if ($link) { break }
        }
        if (-not $link) { Write-Warning "No public link this time. The app still works on this computer; try again later." }
    }

    Write-Host ""
    Write-Host "PrithviNet is running." -ForegroundColor Green
    Write-Host "  On this computer: http://localhost:$Port"
    if ($link) {
        Write-Host "  Public link:      $($link.Url)" -ForegroundColor Green
        Write-Host "  (Anyone with this link can open the app while this window is open. It changes every start.)"
    }
    Write-Host "  Logs: $logs"
    Write-Host ""
    Write-Host "Press Enter or Ctrl+C to stop everything."

    # Read Ctrl+C as a key rather than a signal, so stopping always runs the cleanup below.
    $interactive = $true
    try { [void][Console]::KeyAvailable; [Console]::TreatControlCAsInput = $true } catch { $interactive = $false }
    if ($interactive) {
        $tick = 0
        while ($true) {
            $dead = @($rag, $api) | Where-Object { $_.HasExited } | Select-Object -First 1
            if ($dead) { Write-Warning "$($dead.ProcessName) (PID $($dead.Id)) stopped by itself; see the logs in $logs. Shutting down."; break }
            if ($link -and ($tick++ % 20) -eq 0) {   # every ~5 s
                if ($link.Process.HasExited) {
                    Write-Warning "The public link stopped working (see $($link.Files[1])). The app still runs on this computer; restart to get a new link."
                    $link = $null
                } else {
                    $latest = Get-TunnelUrl $link
                    if ($latest -and $latest -ne $link.Url) {
                        $link.Url = $latest
                        Write-Host "The public link changed: $latest" -ForegroundColor Yellow
                    }
                }
            }
            if ([Console]::KeyAvailable) {
                $key = [Console]::ReadKey($true)
                if ($key.Key -eq 'Enter' -or ($key.Key -eq 'C' -and ($key.Modifiers -band [ConsoleModifiers]::Control))) { break }
            }
            Start-Sleep -Milliseconds 250
        }
    } else {
        Read-Host "Press Enter to stop everything" | Out-Null
    }
}
finally {
    try { [Console]::TreatControlCAsInput = $false } catch { }
    foreach ($p in $started) { if (-not $p.HasExited) { Stop-Tree $p.Id } }
    try { [IO.File]::Delete($pidFile) } catch { }
    [Console]::WriteLine("Stopped.")
}
