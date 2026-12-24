param(
    # Frame sampling interval and step duration in ms (100-1000); 0 follows the
    # server's /health step_ms. Example: .\run_client.ps1 -StepMs 500
    [int]$StepMs = 500
)

$ErrorActionPreference = 'Stop'

if ($StepMs -ne 0 -and ($StepMs -lt 100 -or $StepMs -gt 1000)) {
    throw 'StepMs must be 0 (use the server setting) or an integer between 100 and 1000.'
}

$principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    Write-Host 'Requesting administrator privileges (the game is running elevated)...'
    $shell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    Start-Process -FilePath $shell -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"", '-StepMs', "$StepMs") -Verb RunAs
    exit
}

if ($StepMs -gt 0) {
    $env:LUMINE_STEP_MS = "$StepMs"
} else {
    Remove-Item Env:\LUMINE_STEP_MS -ErrorAction SilentlyContinue
}

Set-Location 'D:\Lumine2\client'
.\.venv\Scripts\python.exe run.py --game genshin_impact_cn --process-name YuanShen.exe --instruction "Advance the main storyline of the game"
