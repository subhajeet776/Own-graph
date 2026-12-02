<#
.SYNOPSIS
Stops the native Windows Neo4j development console process cleanly.
#>
param(
    [string]$Neo4jHome = "D:\tools\neo4j\neo4j-community-5.26.34"
)

$ErrorActionPreference = "Stop"
$escaped = [regex]::Escape($Neo4jHome)
$procs = Get-CimInstance Win32_Process | Where-Object {
    $_.Name -match 'java|cmd' -and $_.CommandLine -match $escaped
}
if (-not $procs) {
    Write-Host "No running Neo4j dev process found for $Neo4jHome."
    exit 0
}
foreach ($p in $procs) {
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    Write-Host "Stopped PID $($p.ProcessId)"
}
