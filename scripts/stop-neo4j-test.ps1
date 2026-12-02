<#
.SYNOPSIS
Stops the isolated native Windows Neo4j test console process.
#>
param(
    [string]$Neo4jTestHome = "D:\tools\neo4j-test\neo4j-community-5.26.34"
)

$ErrorActionPreference = "Stop"
$escaped = [regex]::Escape($Neo4jTestHome)
$procs = Get-CimInstance Win32_Process | Where-Object {
    $_.Name -match 'java|cmd' -and $_.CommandLine -match $escaped
}
if (-not $procs) {
    Write-Host "No running Neo4j test process found for $Neo4jTestHome."
    exit 0
}
foreach ($p in $procs) {
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    Write-Host "Stopped test PID $($p.ProcessId)"
}
