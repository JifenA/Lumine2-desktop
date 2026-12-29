# Start the server-side UI perception service (OCR + icon grounding) for the
# Lumine2 tool-use click path.  The game client reaches it through
# LUMINE_UI_URL (e.g. http://192.168.0.30:8010 in client/.env).
param(
    [string]$HostAddress = '0.0.0.0',
    [int]$Port = 8010
)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = Join-Path $root 'server\.venv-windows\Scripts\python.exe'
if (-not (Test-Path $python)) {
    throw "Server Python venv not found at $python (run server/install.ps1 first)."
}
Push-Location (Join-Path $root 'server')
try {
    & $python -m sash.ui_service --host $HostAddress --port $Port
}
finally {
    Pop-Location
}
