<#
.SYNOPSIS
Starts the OwnGraph read-only FastAPI service via uvicorn.
#>
param(
    [string]$BindHost = "127.0.0.1",
    [int]$Port = 8000
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = Join-Path $repoRoot "src"
$pythonExe = Join-Path $repoRoot ".venv\Scripts\python.exe"

& $pythonExe -m uvicorn owngraph.api.app:app --host $BindHost --port $Port
