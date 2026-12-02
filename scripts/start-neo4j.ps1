<#
.SYNOPSIS
Starts the native Windows Neo4j 5.26.34 Community Edition development server
with process-scoped Java 21 (preserving global Java 8 for Hadoop/HBase/Hive/Cassandra).
#>
param(
    [string]$Java21Home = "D:\tools\java\jdk-21.0.13.1+2",
    [string]$Neo4jHome = "D:\tools\neo4j\neo4j-community-5.26.34",
    [switch]$Foreground
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path "$Java21Home\bin\java.exe")) {
    throw "Java 21 not found at $Java21Home"
}
if (-not (Test-Path "$Neo4jHome\bin\neo4j.bat")) {
    throw "Neo4j not found at $Neo4jHome"
}

$env:JAVA_HOME = $Java21Home
$env:NEO4J_HOME = $Neo4jHome
$env:PATH = "$Java21Home\bin;$Neo4jHome\bin;$env:PATH"

Write-Host "Using process-scoped JAVA_HOME=$env:JAVA_HOME"
& "$Java21Home\bin\java.exe" -version

if ($Foreground) {
    & "$Neo4jHome\bin\neo4j.bat" console
} else {
    Start-Process -FilePath "$Neo4jHome\bin\neo4j.bat" -ArgumentList "console" -WindowStyle Hidden
    Write-Host "Started Neo4j dev console in background ($Neo4jHome)."
}
