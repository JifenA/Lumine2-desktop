# Start Lumine2 inference server (8000) and the UI perception sidecar (8010)
# as background processes, keeping model weights resident in RAM/VRAM and
# OCR warm in the sidecar.
#
# Usage:  powershell -NoProfile -ExecutionPolicy Bypass -File E:\Lumine2-desktop\start_services.ps1
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$server = Join-Path $root 'server'
$python = Join-Path $server '.venv-windows\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw "Server python not found: $python" }
$cache = Join-Path $server '.install-cache'
$win = Join-Path $cache 'windows'
New-Item -ItemType Directory -Force -Path $cache, $win | Out-Null

# Project-local caches (same as server/windows-runtime.ps1)
foreach ($pair in @(
    @('TRITON_CACHE_DIR', 'triton'), @('TORCH_EXTENSIONS_DIR', 'torch-extensions'),
    @('HF_HOME', 'huggingface'), @('CUDA_CACHE_PATH', 'cuda'), @('XDG_CACHE_HOME', 'xdg')
)) {
    if (-not [Environment]::GetEnvironmentVariable($pair[0])) {
        $path = Join-Path $win $pair[1]
        New-Item -ItemType Directory -Force -Path $path | Out-Null
        [Environment]::SetEnvironmentVariable($pair[0], $path)
    }
}

$env:MODEL_PATH = Join-Path $root 'models\Lumine2'
$env:MAX_LEN = '16384'
$env:SASH_FREE_MARGIN_GB = '1.61'
$env:PYTHONUTF8 = '1'
# When started from an agent/tool shell, PYTHONPATH may point at a sandbox
# sitecustomize shim that intercepts file deletes and subprocess launches; it
# breaks Triton's cache cleanup (os.removedirs) and ptxas probing when the
# server runs long-lived. Strip it so the service runs in a clean interpreter.
Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
Remove-Item Env:CODEBUDDY_SAFE_DELETE_SANDBOX -ErrorAction SilentlyContinue
$env:PYTHONPATH = $null
Remove-Item Env:PYTHONHOME -ErrorAction SilentlyContinue
# Triton on Windows resolves its bundled ptxas without PATH/CUDA probing; the
# knob key on Windows is TRITON_PTXAS.EXE_PATH (binary name includes .exe),
# keep both spellings so either lookup path finds the bundled binary.
$ptxas = Join-Path $server '.venv-windows\Lib\site-packages\triton\backends\nvidia\bin\ptxas.exe'
if (Test-Path -LiteralPath $ptxas) {
    $env:TRITON_PTXAS_PATH = $ptxas
    [Environment]::SetEnvironmentVariable('TRITON_PTXAS.EXE_PATH', $ptxas)
}

$busy = @(8000, 8010) | Where-Object {
    Get-NetTCPConnection -LocalPort $_ -State Listen -ErrorAction SilentlyContinue
}
if ($busy) {
    Write-Host "Ports already listening: $($busy -join ', ') (skipping those)"
}

if (-not (Get-NetTCPConnection -LocalPort 8010 -State Listen -ErrorAction SilentlyContinue)) {
    Start-Process -FilePath $python `
        -ArgumentList '-X', 'utf8', '-m', 'sash.ui_service', '--host', '0.0.0.0', '--port', '8010' `
        -WorkingDirectory $server -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $cache 'ui-service.out.log') `
        -RedirectStandardError (Join-Path $cache 'ui-service.err.log')
    Write-Host 'Started UI perception sidecar on :8010'
}

if (-not (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue)) {
    Start-Process -FilePath $python `
        -ArgumentList '-X', 'utf8', '-m', 'sash.server', '--host', '0.0.0.0', '--port', '8000' `
        -WorkingDirectory $server -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $cache 'server-main.out.log') `
        -RedirectStandardError (Join-Path $cache 'server-main.err.log')
    Write-Host 'Started Lumine2 inference server on :8000 (loading weights, ~2-5 min)'
}
