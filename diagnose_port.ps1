# =====================================================================
#  ANPR - diagnose why a TCP port cannot be bound (WinError 10013/10048)
# ---------------------------------------------------------------------
#  Writes a report to port-diagnose-<timestamp>.txt next to this script.
#  Send that file back when asking for help.
#
#  Usage:  diagnose-port.bat [port1] [port2] ...
#    (default: 8000 8008)
# =====================================================================
param(
    [string]$Ports = "8000,8008"
)

$ErrorActionPreference = "Continue"
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$report = Join-Path $PSScriptRoot "port-diagnose-$stamp.txt"

# accept both "8000,8008" and "8000 8008"
$PortList = @($Ports -split "[,;\s]+" | Where-Object { $_ -match "^\d+$" } | ForEach-Object { [int]$_ })
if ($PortList.Count -eq 0) { $PortList = @(8000, 8008) }

function Section($title) {
    Write-Host ""
    Write-Host ("===== " + $title + " =====") -ForegroundColor Cyan
    "`r`n===== $title =====" | Out-File -FilePath $report -Append -Encoding utf8
}

function Line($text) {
    Write-Host $text
    $text | Out-File -FilePath $report -Append -Encoding utf8
}

function Run($exe, $argsList) {
    try {
        $out = & $exe @argsList 2>&1 | Out-String
        return $out.TrimEnd()
    } catch {
        return "[failed] " + $_.Exception.Message
    }
}

# Report header
"ANPR port diagnostics - $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')" |
    Out-File -FilePath $report -Encoding utf8

Section "System"
Line ("Computer   : " + $env:COMPUTERNAME)
Line ("User       : " + $env:USERNAME)
Line ("OS         : " + (Get-CimInstance Win32_OperatingSystem).Caption + " " +
      (Get-CimInstance Win32_OperatingSystem).Version)
$isAdmin = ([Security.Principal.WindowsPrincipal] `
    [Security.Principal.WindowsIdentity]::GetCurrent()
).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
Line ("Admin      : " + $isAdmin)
Line ("Targets    : " + ($PortList -join ", "))

Section "Windows reserved (excluded) port ranges - TCP"
$excluded = Run "netsh" @("interface", "ipv4", "show", "excludedportrange", "protocol=tcp")
Line $excluded

Section "Dynamic port range (if start <= target port, ephemeral ports can steal it)"
Line (Run "netsh" @("int", "ipv4", "show", "dynamicport", "tcp"))

Section "Reserved ranges - UDP (for reference)"
Line (Run "netsh" @("interface", "ipv4", "show", "excludedportrange", "protocol=udp"))

# Parse excluded ranges into objects
$ranges = @()
foreach ($ln in ($excluded -split "`r?`n")) {
    if ($ln -match "^\s*(\d+)\s+(\d+)\s*$") {
        $ranges += [pscustomobject]@{ Start = [int]$matches[1]; End = [int]$matches[2] }
    }
}

Section "Listeners on target ports"
$listeners = @()
try {
    $listeners = Get-NetTCPConnection -State Listen -ErrorAction Stop |
        Where-Object { $PortList -contains $_.LocalPort }
} catch { Line ("[warn] Get-NetTCPConnection failed: " + $_.Exception.Message) }

if ($listeners) {
    foreach ($l in $listeners) {
        $pname = "?"
        try { $pname = (Get-Process -Id $l.OwningProcess -ErrorAction Stop).ProcessName } catch {}
        Line ("LISTEN {0}:{1}  pid={2}  {3}" -f $l.LocalAddress, $l.LocalPort, $l.OwningProcess, $pname)
    }
} else {
    Line "(no listener on the target ports)"
}

Section "Any TCP state on target ports (incl. TIME_WAIT)"
Line (Run "netstat" @("-ano", "-p", "tcp") | Select-String -Pattern ($PortList | ForEach-Object { ":" + $_ + "\s" }) | Out-String)

Section "Bind + listen test (same as uvicorn does)"
foreach ($p in $PortList) {
    $inRange = $ranges | Where-Object { $p -ge $_.Start -and $p -le $_.End }
    $listener = $null
    try {
        $listener = New-Object System.Net.Sockets.TcpListener ([System.Net.IPAddress]::Any), $p
        $listener.Start()
        $verdict = "FREE (bind + listen OK)"
    } catch {
        $inner = $_.Exception.InnerException
        if ($inner -is [System.Net.Sockets.SocketException]) {
            $code = [int]$inner.SocketErrorCode
            switch ($code) {
                10013 { $verdict = "BLOCKED (WinError 10013 - reserved or blocked by filter/security software)" }
                10048 { $verdict = "IN USE (WinError 10048 - another process holds this port)" }
                default { $verdict = ("FAIL code={0} - {1}" -f $code, $inner.Message) }
            }
        } else {
            $verdict = "FAIL - " + $_.Exception.Message
        }
    } finally {
        if ($listener) { try { $listener.Stop() } catch {} }
    }
    if ($inRange) {
        $verdict += ("  [port is inside reserved range {0}-{1}]" -f $inRange[0].Start, $inRange[0].End)
    }
    Line ("Port {0,-5} : {1}" -f $p, $verdict)
}

Section "Windows Firewall profiles"
try {
    Get-NetFirewallProfile | ForEach-Object {
        Line ("{0,-8} enabled={1}  inbound={2}" -f $_.Name, $_.Enabled, $_.DefaultInboundAction)
    }
} catch { Line ("[warn] " + $_.Exception.Message) }

Section "Existing ANPR firewall rules"
try {
    $rules = Get-NetFirewallRule -DisplayName "ANPR Server TCP *" -ErrorAction SilentlyContinue
    if ($rules) {
        $rules | ForEach-Object {
            $f = $_ | Get-NetFirewallPortFilter
            Line ("{0}  {1}  localport={2}  profile={3}  enabled={4}" -f `
                $_.DisplayName, $_.Action, ($f.LocalPort -join ","), $_.Profile, $_.Enabled)
        }
    } else {
        Line "(no ANPR rules)"
    }
} catch { Line ("[warn] " + $_.Exception.Message) }

Section "Security products (registered antivirus / firewall)"
try {
    $av = Get-CimInstance -Namespace "root/SecurityCenter2" -ClassName AntiVirusProduct -ErrorAction Stop
    $av | ForEach-Object { Line ("{0}  state=0x{1:X}" -f $_.displayName, $_.productState) }
} catch {
    try {
        $fw = Get-CimInstance -Namespace "root/SecurityCenter2" -ClassName FirewallProduct -ErrorAction Stop
        $fw | ForEach-Object { Line ("[firewall] " + $_.displayName) }
    } catch { Line "(cannot query root/SecurityCenter2)" }
}

Section "Network filter bindings (VPN / endpoint clients show up here)"
try {
    Get-NetAdapterBinding -ErrorAction Stop |
        Where-Object { $_.Enabled -and $_.ComponentID -ne "ms_tcpip" -and $_.ComponentID -ne "ms_server" } |
        ForEach-Object { Line ("{0,-40} {1}" -f $_.ComponentID, $_.DisplayName) }
} catch { Line ("[warn] " + $_.Exception.Message) }

Section "Adapters / IP addresses"
try {
    Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop |
        Where-Object { $_.IPAddress -ne "127.0.0.1" } |
        ForEach-Object { Line ("{0,-16} {1}" -f $_.IPAddress, $_.InterfaceAlias) }
} catch { Line ("[warn] " + $_.Exception.Message) }

Section "Network profile (firewall applies rules per profile: Public blocks Private-only rules)"
try {
    Get-NetConnectionProfile -ErrorAction Stop | ForEach-Object {
        Line ("{0,-28} {1,-14} {2}" -f $_.Name, $_.InterfaceAlias, $_.NetworkCategory)
    }
} catch { Line ("[warn] cannot read network profile: " + $_.Exception.Message) }

Section "Processes listening on 7900-8100 (who may hold a nearby port)"
try {
    Get-NetTCPConnection -State Listen -ErrorAction Stop |
        Where-Object { $_.LocalPort -ge 7900 -and $_.LocalPort -le 8100 } |
        Sort-Object LocalPort |
        ForEach-Object {
            $n = "?"
            try { $n = (Get-Process -Id $_.OwningProcess -ErrorAction Stop).ProcessName } catch {}
            Line ("{0,5}  pid={1,-6} {2}" -f $_.LocalPort, $_.OwningProcess, $n)
        }
} catch { Line ("[warn] " + $_.Exception.Message) }

Section "How to read this"
Line "FREE                 -> the port is usable; if ANPR still fails, look at firewall/URL."
Line "IN USE (10048)       -> close the process listed above (or use another port)."
Line "BLOCKED (10013)      -> reserved range (see list) or a security/VPN filter blocks it."
Line "                        Try: net stop winnat & net start winnat   (admin)"
Line "                        Or use another port permanently: set ANPR_PORT=8008"
Line "                        (then update the camera push URL + firewall rule)."

Write-Host ""
Write-Host ("Report saved to: " + $report) -ForegroundColor Green
