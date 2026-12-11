# =====================================================================
#  ANPR - open inbound TCP ports in Windows Defender Firewall
# ---------------------------------------------------------------------
#  Cameras push events INTO this server. Outbound (snapshot/live view)
#  works without any rule, so "live view OK but no plates" is very often
#  this missing inbound rule.
#
#  Must be run as Administrator (open-firewall.bat elevates for you).
#
#  Usage:
#     .\open_firewall.ps1                 # allow 8000 and 8008 (LAN only)
#     .\open_firewall.ps1 -Ports 8010      # allow a specific port
#     .\open_firewall.ps1 -Remove          # remove the rules
#     .\open_firewall.ps1 -AnyRemote       # allow from any address (less safe)
# =====================================================================
param(
    [int[]]$Ports = @(8000, 8008),
    [switch]$Remove,
    [switch]$AnyRemote
)

$ErrorActionPreference = "Stop"

$isAdmin = ([Security.Principal.WindowsPrincipal] `
    [Security.Principal.WindowsIdentity]::GetCurrent()
).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)

if (-not $isAdmin) {
    Write-Host "[ERROR] Administrator rights required." -ForegroundColor Red
    Write-Host "        Right-click open-firewall.bat -> Run as administrator"
    exit 1
}

Write-Host "=============================================================="
Write-Host " ANPR firewall rules"
Write-Host "=============================================================="

foreach ($p in $Ports) {
    $name = "ANPR Server TCP $p"
    Remove-NetFirewallRule -DisplayName $name -ErrorAction SilentlyContinue | Out-Null

    if ($Remove) {
        Write-Host ("  - removed rule : {0}" -f $name) -ForegroundColor Yellow
        continue
    }

    $params = @{
        DisplayName   = $name
        Direction     = "Inbound"
        Protocol      = "TCP"
        LocalPort     = $p
        Action        = "Allow"
        Profile       = @("Domain", "Private")
        Description   = "ANPR camera push (webhook) inbound"
    }
    if (-not $AnyRemote) { $params["RemoteAddress"] = "LocalSubnet" }

    try {
        New-NetFirewallRule @params | Out-Null
        $scope = if ($AnyRemote) { "any address" } else { "LAN only (LocalSubnet)" }
        Write-Host ("  + allowed TCP {0,-5} ({1})" -f $p, $scope) -ForegroundColor Green
    } catch {
        Write-Host ("  ! failed for TCP {0}: {1}" -f $p, $_.Exception.Message) -ForegroundColor Red
    }
}

Write-Host ""
Write-Host "Current ANPR rules:"
Get-NetFirewallRule -DisplayName "ANPR Server TCP *" -ErrorAction SilentlyContinue |
    ForEach-Object {
        $filter = $_ | Get-NetFirewallPortFilter
        Write-Host ("  {0}  [{1}]  {2}" -f $_.DisplayName, $_.Action, ($filter.LocalPort -join ","))
    }

Write-Host ""
Write-Host "Verify from ANOTHER PC on the same LAN:"
Write-Host "  Test-NetConnection <server-ip> -Port <port>"
Write-Host "  or open http://<server-ip>:<port>/healthz in a browser"
Write-Host ""
Write-Host "Note: if Microsoft network profile is 'Public', switch that network"
Write-Host "      to 'Private' (Settings > Network) or add the Public profile,"
Write-Host "      and check any third-party antivirus firewall separately."
