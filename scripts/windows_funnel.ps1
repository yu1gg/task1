# Shared by the interactive launcher and its per-session background watcher.
$monitorName = 'Local\CareerPlatformFunnelStop'
$monitorLog = Join-Path $env:LOCALAPPDATA 'CareerPlatform\funnel.log'
$domainFile = Join-Path $env:LOCALAPPDATA 'CareerPlatform\funnel-domain.txt'
$domainPattern = '^(?:[a-z0-9][a-z0-9-]{0,62}\.){2,}ts\.net$'

function Start-TailscaleClient {
    if ((Get-Service -Name Tailscale).Status -ne 'Running') { Start-Service -Name Tailscale }
    $sessionId = (Get-Process -Id $PID).SessionId
    $active = Get-Process -Name tailscale-ipn -ErrorAction SilentlyContinue | Where-Object SessionId -eq $sessionId
    if (-not $active) {
        $tray = Join-Path (Split-Path -Parent $tailscale) 'tailscale-ipn.exe'
        if (Test-Path -LiteralPath $tray -PathType Leaf) {
            Start-Process -FilePath $tray -WindowStyle Hidden
        }
    }
}

function Get-TailscaleState {
    $state = & $tailscale status --json | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0 -or -not $state) { throw 'Could not read Tailscale status.' }
    return $state
}

function Assert-ProjectProxy {
    $port = & $docker --context desktop-linux port career-local-caddy-1 8080/tcp
    if ($LASTEXITCODE -ne 0 -or "$port" -ne '127.0.0.1:8080') {
        throw 'Port 8080 is not bound to this project proxy. Refusing to publish.'
    }
}

function Enable-ProjectFunnel($local) {
    Assert-ProjectProxy
    if (-not $WatchDomain) {
        & $tailscale funnel --bg --https=443 $local | Out-Host
        if ($LASTEXITCODE -ne 0) { throw 'Could not enable Funnel. Check Tailscale for an approval prompt.' }
        return
    }
    # Approval can block the CLI indefinitely when there is no interactive console.
    $cli = Start-Process -FilePath $tailscale -WindowStyle Hidden -PassThru -ArgumentList @(
        'funnel', '--bg', '--https=443', $local
    )
    try {
        if (-not $cli.WaitForExit(20000)) {
            $cli.Kill()
            throw 'Funnel timed out. Run the launcher to check for an approval prompt.'
        }
        if ($cli.ExitCode -ne 0) { throw "Funnel failed with exit code $($cli.ExitCode)." }
    } finally {
        $cli.Dispose()
    }
}

function Connect-PublicSite([string]$ExpectedDomain, [switch]$Reconnect) {
    Start-TailscaleClient
    $state = Get-TailscaleState
    if ($ExpectedDomain -and $state.Self.DNSName -and $state.Self.DNSName.TrimEnd('.') -ne $ExpectedDomain) {
        throw 'Tailscale account or hostname changed. Check the account and run the launcher again.'
    }
    if ($ExpectedDomain -and $state.BackendState -in 'NeedsLogin','NeedsMachineAuth') {
        throw 'Tailscale requires sign-in or machine approval.'
    }
    if ($Reconnect -or $state.BackendState -ne 'Running' -or -not $state.Self.Online) {
        & $tailscale up --timeout=20s | Out-Host
        if ($LASTEXITCODE -ne 0) { throw 'Could not connect to Tailscale. Check the network and sign-in.' }
        $state = Get-TailscaleState
    }
    if ($state.BackendState -ne 'Running' -or -not $state.Self.DNSName -or -not $state.Self.Online) {
        throw 'Tailscale is not online yet. Check the tray icon and sign-in.'
    }
    $domain = $state.Self.DNSName.TrimEnd('.').ToLowerInvariant()
    if ($domain -notmatch $domainPattern -or
        ($ExpectedDomain -and $domain -ne $ExpectedDomain)) { throw 'Unexpected Tailscale domain.' }

    $binding = "$($domain):443"
    $local = 'http://127.0.0.1:8080'
    $funnel = & $tailscale funnel status --json | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0 -or -not $funnel) { throw 'Could not check Tailscale Funnel.' }
    $site = $funnel.Web.$binding
    $port = $funnel.TCP.'443'
    if (($port -and (-not $port.HTTPS -or -not $site)) -or
        ($site -and ($site.Handlers.'/'.Proxy -ne $local -or @($site.Handlers.PSObject.Properties).Count -ne 1))) {
        throw 'Port 443 has a different Tailscale route. Leaving it unchanged.'
    }
    if (-not $site -or $funnel.AllowFunnel.$binding -ne $true) {
        Enable-ProjectFunnel $local
    }
    return $domain
}

function Get-PublicRelay($domain) {
    $ErrorActionPreference = 'Continue'
    $result = & $python -B -m scripts.public_health $domain $curl 2>&1
    if ($LASTEXITCODE -ne 0 -or -not $result) { throw "Public check failed: $result" }
    return $result
}

function Write-MonitorLog($message) {
    $folder = Split-Path -Parent $monitorLog
    [void][IO.Directory]::CreateDirectory($folder)
    if ((Get-Item -LiteralPath $monitorLog -ErrorAction SilentlyContinue).Length -gt 256KB) {
        [IO.File]::WriteAllText($monitorLog, '')
    }
    [IO.File]::AppendAllText($monitorLog, "$(Get-Date -Format s) $message" + [Environment]::NewLine)
}

function Watch-PublicSite($domain) {
    $created = $false
    $stop = [Threading.EventWaitHandle]::new($false, 'ManualReset', $monitorName, [ref]$created)
    try {
        if (-not $created) { return }
        Write-MonitorLog "Monitoring https://$domain/ (PID $PID)"
        Invoke-MonitorLoop $domain $stop
        Write-MonitorLog 'Monitoring stopped.'
    } finally {
        $stop.Dispose()
    }
}

function Invoke-MonitorLoop($domain, $stop) {
    $failures = 0
    $delay = 30
    while (-not $stop.WaitOne($delay * 1000)) {
        try {
            if (-not (Test-Http 'http://127.0.0.1:8080/healthz')) {
                throw 'Local website unavailable. Check Docker and run the launcher again.'
            }
            $current = Connect-PublicSite -ExpectedDomain $domain -Reconnect:($failures -eq 3)
            $relay = Get-PublicRelay $current
            if ($failures -or $delay -eq 30) { Write-MonitorLog "Public HTTPS verified via $relay" }
            $failures = 0
            $delay = 60
        } catch {
            $failures++
            $delay = [Math]::Min(120, 15 * $failures)
            Write-MonitorLog "Check failed ($failures), retry in $delay seconds. $($_.Exception.Message)"
        }
    }
}

function Get-MonitorEvent {
    $event = $null
    if ([Threading.EventWaitHandle]::TryOpenExisting($monitorName, [ref]$event)) { return $event }
}

function Stop-FunnelMonitor {
    $event = Get-MonitorEvent
    if (-not $event) { return }
    [void]$event.Set()
    $event.Dispose()
    Wait-Until 'the background monitor to stop' 100 {
        $running = Get-MonitorEvent
        if (-not $running) { return $true }
        $running.Dispose()
        return $false
    }
}

function Start-FunnelMonitor($domain) {
    if ($domain -notmatch $domainPattern) { throw 'Invalid monitor domain.' }
    $event = Get-MonitorEvent
    if ($event) {
        $event.Dispose()
        if ((Get-Content -LiteralPath $domainFile -Raw -ErrorAction SilentlyContinue) -eq $domain) { return }
        Stop-FunnelMonitor
    }
    [void][IO.Directory]::CreateDirectory((Split-Path -Parent $domainFile))
    [IO.File]::WriteAllText($domainFile, $domain)
    $launcher = Join-Path $repo 'scripts\start_windows_deployment.ps1'
    $child = Start-Process -FilePath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe" -WindowStyle Hidden -PassThru -WorkingDirectory $repo -ArgumentList @(
        '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', ('"' + $launcher + '"'), '-WatchDomain', $domain
    )
    Wait-Until 'the background monitor' 15 {
        $running = Get-MonitorEvent
        if ($running) { $running.Dispose(); return $true }
        if ($child.HasExited) { throw "Background monitor exited. Check $monitorLog" }
        return $false
    }
}

function Open-CareerBrowser($domain) {
    $edge = Find-Executable 'msedge.exe' (@(${env:ProgramFiles(x86)}, $env:ProgramFiles, $env:LOCALAPPDATA) |
        ForEach-Object { Join-Path $_ 'Microsoft\Edge\Application\msedge.exe' })
    # Use a separate app window so the user's normal Edge sessions keep their proxy settings.
    $profile = Join-Path $env:LOCALAPPDATA 'CareerPlatform\Edge'
    Start-Process -FilePath $edge -ArgumentList @(
        ('--user-data-dir="' + $profile + '"'), '--no-first-run', '--no-proxy-server', "--app=https://$domain/"
    )
}
