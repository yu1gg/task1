$ErrorActionPreference = 'Stop'

function Find-Executable($name, $fallbacks) {
    $command = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command) { return $command.Source }
    foreach ($path in $fallbacks) {
        if ($path -and (Test-Path -LiteralPath $path -PathType Leaf)) { return $path }
    }
    throw "$name was not found. Follow the Windows deployment setup first."
}

function Wait-Until($description, [int]$seconds, [scriptblock]$probe) {
    $deadline = [DateTime]::UtcNow.AddSeconds($seconds)
    do {
        if (& $probe) { return }
        Start-Sleep -Seconds 2
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Timed out waiting for $description."
}

function Test-Http($url) {
    $ErrorActionPreference = 'Continue'
    & $curl --noproxy '*' --fail --silent --connect-timeout 3 --max-time 5 -o NUL $url 2>$null | Out-Null
    return ($LASTEXITCODE -eq 0)
}

function Test-Docker {
    $ErrorActionPreference = 'Continue'
    & $docker --context desktop-linux version --format '{{.Server.Version}}' 2>$null | Out-Null
    return ($LASTEXITCODE -eq 0)
}

function Start-ModelTask {
    $taskName = 'Career Platform Models'
    $arguments = '-B -m scripts.start_local_ai --models-only'
    $task = Get-ScheduledTask -TaskName $taskName -TaskPath '\' -ErrorAction SilentlyContinue
    if ($task) {
        if (@($task.Actions).Count -ne 1 -or $task.Actions[0].Execute -ne $python -or
                $task.Actions[0].Arguments -ne $arguments -or $task.Actions[0].WorkingDirectory -ne $repo) {
            throw "Existing task '$taskName' points to a different installation."
        }
        if ($task.Triggers) {
            [xml]$definition = Export-ScheduledTask -TaskName $taskName -TaskPath '\'
            [void]$definition.Task.RemoveChild($definition.Task.Triggers)
            $task = Register-ScheduledTask -TaskName $taskName -TaskPath '\' -Xml $definition.OuterXml -Force
        }
    } else {
        $user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
        $action = New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory $repo
        $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
        $settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) `
            -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew `
            -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
        $task = Register-ScheduledTask -TaskName $taskName -TaskPath '\' -Action $action -Principal $principal -Settings $settings
    }
    if ($task.State -eq 'Disabled') { throw "Enable '$taskName' in Task Scheduler to start the local models." }
    if ($task.State -ne 'Running') { Start-ScheduledTask -TaskName $taskName -TaskPath '\' }
}

function Get-TailscaleState {
    $state = & $tailscale status --json | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0) { throw 'Could not read Tailscale status.' }
    return $state
}

function Start-PublicSite {
    $state = Get-TailscaleState
    if ($state.BackendState -ne 'Running') {
        $tray = Join-Path (Split-Path -Parent $tailscale) 'tailscale-ipn.exe'
        $sessionId = (Get-Process -Id $PID).SessionId
        $activeTray = Get-Process -Name tailscale-ipn -ErrorAction SilentlyContinue | Where-Object SessionId -eq $sessionId
        if (-not $activeTray -and (Test-Path -LiteralPath $tray -PathType Leaf)) {
            Start-Process -FilePath $tray -WindowStyle Hidden
        }
        & $tailscale up --timeout=45s
        if ($LASTEXITCODE -ne 0) { throw 'Could not connect to Tailscale. Complete any sign-in prompt and run the script again.' }
        Wait-Until 'the Tailscale account (sign in from the tray if prompted)' 30 {
            $current = Get-TailscaleState
            $current.BackendState -eq 'Running' -and $current.Self.DNSName
        }
        $state = Get-TailscaleState
    }
    if (-not $state.Self.DNSName) {
        throw 'Sign in to Tailscale and connect this computer, then run the script again.'
    }
    $domain = $state.Self.DNSName.TrimEnd('.')
    $binding = "${domain}:443"
    $local = 'http://127.0.0.1:8080'
    $funnel = & $tailscale funnel status --json | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0) { throw 'Could not check the Tailscale Funnel configuration.' }
    $site = $funnel.Web.$binding
    if ($site -and $site.Handlers.'/'.Proxy -ne $local) { throw "Port 443 already serves another Tailscale site for $domain." }
    if ($funnel.AllowFunnel.$binding -ne $true) {
        if ($site -and @($site.Handlers.PSObject.Properties).Count -ne 1) {
            throw 'This Tailscale site has other routes. Review its configuration before making it public.'
        }
        & $tailscale funnel --bg --https=443 $local
        if ($LASTEXITCODE -ne 0) { throw 'Could not enable Funnel. Check Tailscale for a sign-in or approval prompt.' }
    }
    Wait-Until 'the HTTPS website' 60 { Test-Http "https://$domain/healthz" }
    Write-Host "Website ready: https://$domain/"
}

$repo = Split-Path -Parent $PSScriptRoot
$lock = [System.Threading.Mutex]::new($false, 'Local\CareerPlatformWindowsStartup')
$locked = $false
try {
    try { $locked = $lock.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked) { Write-Host 'The project is already starting in another window.'; return }

    Push-Location -LiteralPath $repo
    try {
        $python = Join-Path $repo '.venv\Scripts\python.exe'
        foreach ($file in @($python, '.env', '.env.docker.windows')) {
            if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing $file. Follow the Windows deployment setup first." }
        }

        $desktopRoots = @((Join-Path $env:LOCALAPPDATA 'Programs\DockerDesktop'), (Join-Path $env:ProgramFiles 'Docker\Docker'))
        $docker = Find-Executable 'docker.exe' ($desktopRoots | ForEach-Object { Join-Path $_ 'resources\bin\docker.exe' })
        $desktop = Find-Executable 'Docker Desktop.exe' ($desktopRoots | ForEach-Object { Join-Path $_ 'Docker Desktop.exe' })
        $curl = Find-Executable 'curl.exe'
        $tailscaleService = Get-CimInstance Win32_Service -Filter "Name = 'Tailscale'"
        $tailscalePath = $null
        if ($tailscaleService.PathName -match '^"?(.+?\.exe)') {
            $tailscalePath = Join-Path (Split-Path -Parent $Matches[1]) 'tailscale.exe'
        }
        $tailscale = Find-Executable 'tailscale.exe' @($tailscalePath)

        Write-Host 'Starting the local text and speech models...'
        Start-ModelTask
        Write-Host 'Checking Docker Desktop...'
        if (-not (Test-Docker)) {
            if (-not (Get-Process -Name 'Docker Desktop' -ErrorAction SilentlyContinue)) {
                Start-Process -FilePath $desktop -WindowStyle Hidden
            }
            Wait-Until 'Docker Desktop' 120 { Test-Docker }
        }
        & $docker --context desktop-linux volume inspect career-local_windows_data --format '{{.Name}}' | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'The project data volume is missing. Complete the existing data import before starting.' }
        Wait-Until 'Ollama and speech models' 120 {
            (Test-Http 'http://127.0.0.1:11434/api/tags') -and (Test-Http 'http://127.0.0.1:8766/healthz')
        }

        Write-Host 'Starting the website and proxy...'
        $compose = @('--context', 'desktop-linux', 'compose', '--project-name', 'career-local', '--env-file', '.env.docker.windows', '-f', 'compose.yaml', '-f', 'compose.windows.yaml')
        & $docker @compose config --quiet
        if ($LASTEXITCODE -ne 0) { throw 'Docker Compose configuration is invalid.' }
        $running = @(& $docker @compose ps --services --status running)
        if ($LASTEXITCODE -ne 0) { throw 'Could not check the website containers.' }
        if ($running -notcontains 'app' -or $running -notcontains 'caddy') {
            & $docker @compose up -d --wait --wait-timeout 120
            if ($LASTEXITCODE -ne 0) { throw 'The website and proxy did not start.' }
        }
        $containers = @(& $docker @compose ps -q app caddy)
        if ($LASTEXITCODE -ne 0 -or $containers.Count -ne 2) { throw 'Could not identify the website and proxy containers.' }
        & $docker --context desktop-linux update --restart=no @containers | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Could not disable automatic restart for the project containers.' }
        Wait-Until 'the local website' 60 { Test-Http 'http://127.0.0.1:8080/healthz' }
        @'
import json
from urllib.request import urlopen

from app.config import settings

with urlopen(settings.deepseek_base_url.removesuffix('/v1') + '/api/tags', timeout=8) as response:
    models = json.load(response)['models']
if not any(
    model['name'] == settings.llm_model and model['size'] > 0
    and not (model.get('remote_model') or model.get('remote_host'))
    for model in models
):
    raise SystemExit('Ollama does not have the configured local model.')

with urlopen(settings.speech_base_url.removesuffix('/v1') + '/healthz', timeout=8) as response:
    if json.load(response) != {'status': 'ok', 'service': 'task1-local-speech'}:
        raise SystemExit('The configured speech endpoint did not identify as the local speech service.')
'@ | & $docker @compose exec -T app python -
        if ($LASTEXITCODE -ne 0) { throw 'The model checks from the website container failed.' }

        Write-Host 'Checking Tailscale and the public HTTPS address...'
        if ($tailscaleService.State -ne 'Running') { Start-Service -Name Tailscale }
        Start-PublicSite
    } finally {
        Pop-Location
    }
} catch {
    [Console]::Error.WriteLine("Startup failed: $($_.Exception.Message)")
    exit 1
} finally {
    if ($locked) { $lock.ReleaseMutex() }
    $lock.Dispose()
}
