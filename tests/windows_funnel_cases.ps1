$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\..\scripts\windows_funnel.ps1"

$domain = 'demo.example.ts.net'
$binding = "$($domain):443"
$tailscale = 'Invoke-TestTailscale'
$script:state = 'Stopped'
$script:config = @{}
$script:changes = @()
function Start-TailscaleClient {}
function Assert-ProjectProxy {
    if ($script:wrongOrigin) { throw 'Unrelated service on HTTP port' }
}
function Invoke-TestTailscale {
    $global:LASTEXITCODE = 0
    if ($args[0] -eq 'status') {
        return (@{BackendState=$script:state; Self=@{DNSName="$domain."; Online=$true}} | ConvertTo-Json)
    }
    if ($args[0] -eq 'up') {
        $script:changes += 'up'
        $script:state = 'Running'
        return
    }
    if ($args[1] -eq 'status') { return ($script:config | ConvertTo-Json -Depth 8) }
    if (($args -join ' ') -eq 'funnel --bg --https=443 http://127.0.0.1:8080') {
        $script:changes += 'publish'
        $script:config = @{
            TCP=@{'443'=@{HTTPS=$true}}
            Web=@{$binding=@{Handlers=@{'/'=@{Proxy='http://127.0.0.1:8080'}}}}
            AllowFunnel=@{$binding=$true}
        }
        return
    }
    throw "Unexpected command $args"
}

$actual = Connect-PublicSite -ExpectedDomain $domain
if ($actual -ne $domain -or ($script:changes -join ',') -ne 'up,publish') { throw 'Failed to reconnect' }
$script:changes = @()
Connect-PublicSite -ExpectedDomain $domain | Out-Null
if ($script:changes.Count) { throw 'Healthy site was reconfigured' }

function Assert-Refused($expected) {
    $refused = $false
    try { Connect-PublicSite -ExpectedDomain $expected | Out-Null } catch { $refused = $true }
    if (-not $refused -or $script:changes.Count) { throw 'Unsafe tunnel change' }
}
Assert-Refused 'other.example.ts.net'
$script:config.AllowFunnel[$binding] = $false
$script:config.Web[$binding].Handlers['/admin'] = @{Proxy='http://127.0.0.1:9000'}
Assert-Refused $domain
$script:config.Web[$binding].Handlers = @{'/'=@{Proxy='http://127.0.0.1:9000'}}
Assert-Refused $domain
$script:config = @{TCP=@{'443'=@{TCPForward='127.0.0.1:9000'}}}
Assert-Refused $domain
$script:config = @{}
$script:wrongOrigin = $true
Assert-Refused $domain
$script:wrongOrigin = $false

# Simulate a dropped tray and lost Funnel config, a relay outage, then recovery.
$script:state = 'NoState'
$script:delays = @()
$script:messages = @()
function Test-Http { return $true }
function Write-MonitorLog($message) { $script:messages += $message }
function Get-PublicRelay($name) {
    if ($script:delays.Count -le 3) { throw 'relay unavailable' }
    return '8.8.8.8'
}
$timer = [pscustomobject]@{}
$timer | Add-Member ScriptMethod WaitOne {
    param($ms)
    $script:delays += $ms
    return $script:delays.Count -ge 5
}
Invoke-MonitorLoop $domain $timer
if (($script:changes -join ',') -ne 'up,publish,up' -or
    $script:delays[1] -ge $script:delays[2] -or $script:delays[-1] -ne 60000 -or
    -not ($script:messages -match '8.8.8.8')) { throw 'Recovery or backoff failed' }

# A background approval prompt must time out without blocking future checks.
$WatchDomain = $domain
$script:config = @{}
$script:changes = @()
$script:killed = $false
function Start-Process($FilePath, $ArgumentList, $WindowStyle, [switch]$PassThru) {
    if ($FilePath -ne $tailscale -or ($ArgumentList -join ' ') -ne 'funnel --bg --https=443 http://127.0.0.1:8080') {
        throw 'Unexpected background publish command'
    }
    $cli = [pscustomobject]@{}
    $cli | Add-Member ScriptMethod WaitForExit { param($ms) return $false }
    $cli | Add-Member ScriptMethod Kill { $script:killed = $true }
    $cli | Add-Member ScriptMethod Dispose {}
    return $cli
}
Assert-Refused $domain
if (-not $script:killed) { throw 'Blocked CLI was left running' }
