<#
.SYNOPSIS
Starts the isolated native Windows Neo4j test server (ports 17474/17687)
with process-scoped Java 21 and separate data directory.
#>
param(
    [string]$Java21Home = "D:\tools\java\jdk-21.0.13.1+2",
    [string]$Neo4jTestHome = "D:\tools\neo4j-test\neo4j-community-5.26.34",
    [switch]$Foreground
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path "$Java21Home\bin\java.exe")) {
    throw "Java 21 not found at $Java21Home"
}
if (-not (Test-Path "$Neo4jTestHome\bin\neo4j.bat")) {
    throw "Isolated Neo4j test instance not found at $Neo4jTestHome"
}

$env:JAVA_HOME = $Java21Home
$env:NEO4J_HOME = $Neo4jTestHome
$env:PATH = "$Java21Home\bin;$Neo4jTestHome\bin;$env:PATH"

if ($Foreground) {
    & "$Neo4jTestHome\bin\neo4j.bat" console
} else {
    Start-Process -FilePath "$Neo4jTestHome\bin\neo4j.bat" -ArgumentList "console" -WindowStyle Hidden
    Write-Host "Started isolated Neo4j test console in background ($Neo4jTestHome)."
}
