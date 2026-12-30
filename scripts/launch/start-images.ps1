param([ValidateSet('image','advanced')][string]$Preset = 'image', [switch]$BF16TextEncoder)
$ErrorActionPreference = 'Stop'
$mutex = [Threading.Mutex]::new($false,'Local\C_AI_GPU_JOB')
$held = $false
try {
try { $held = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $held = $true }
if (-not $held) { throw 'Another project GPU job is active; wait before starting images.' }
. 'C:\AI\scripts\setup\project-env.ps1'
. 'C:\AI\scripts\launch\independent-service.ps1'
$python = 'C:\AI\environments\comfyui\Scripts\python.exe'
$main = 'C:\AI\apps\comfyui\main.py'
if (-not (Test-Path -LiteralPath $python) -or -not (Test-Path -LiteralPath $main)) { throw 'ComfyUI environment/source not installed.' }
$dirs = 'C:\AI\models\image','C:\AI\outputs\images','C:\AI\cache\engine-inputs\images','C:\AI\cache\comfyui','C:\AI\state\comfyui\user','C:\AI\logs'
foreach ($dir in $dirs) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
$listeners = @(Get-NetTCPConnection -LocalPort 8188 -State Listen -ErrorAction SilentlyContinue)
if ($listeners.Count) {
    $stateFile = 'C:\AI\logs\comfyui-process.json'
    if (-not (Test-Path -LiteralPath $stateFile)) { throw 'Port 8188 is already owned by an unrecorded service.' }
    $state = Get-Content -Raw -LiteralPath $stateFile | ConvertFrom-Json
    if($state.memory_recovery_revision -ne 1){throw 'Idle ComfyUI predates the RAM recovery hook; stop the idle project image service once before starting it again.'}
    if (@($state.arguments) -notcontains 'C:\AI\cache\engine-inputs\images') { throw 'ComfyUI uses legacy input staging; stop the idle project image service once before starting it again.' }
    $activePreset = if ($state.preset) { $state.preset } else { 'image' }
    if ($activePreset -ne $Preset) { throw "ComfyUI is running the $activePreset preset; stop the idle project service before switching to $Preset." }
    if ((@($state.arguments) -contains '--bf16-text-enc') -ne [bool]$BF16TextEncoder) { throw 'ComfyUI text-encoder precision differs; stop the idle service before changing it.' }
    $existing = Get-Process -Id $state.pid -ErrorAction Stop
    if ($existing.Path -ne $state.executable -or $existing.StartTime.ToUniversalTime().Ticks -ne ([datetime]$state.started).ToUniversalTime().Ticks) { throw 'Recorded image service identity changed.' }
    foreach ($listener in $listeners) {
        if ($listener.OwningProcess -ne $state.pid -or $listener.LocalAddress -notin @('127.0.0.1','::1')) { throw 'Unexpected service/address on port 8188.' }
    }
    Invoke-RestMethod 'http://127.0.0.1:8188/system_stats' -TimeoutSec 5
    return
}
& $python 'C:\AI\scripts\setup\install-memory-recovery.py' | Out-Null
if($LASTEXITCODE){throw 'Cooperative RAM recovery hook could not be verified.'}
# Release only the recorded project LLM before allowing image workloads.
try {
    $llmState = Get-Content -Raw -LiteralPath 'C:\AI\logs\ollama-process.json' | ConvertFrom-Json
    $llmProc = Get-Process -Id $llmState.pid -ErrorAction Stop
    if ($llmProc.Path -eq $llmState.executable -and $llmProc.StartTime.ToUniversalTime().Ticks -eq ([datetime]$llmState.started).ToUniversalTime().Ticks) {
        $models = (Invoke-RestMethod 'http://127.0.0.1:11434/api/ps' -TimeoutSec 3).models
        foreach ($model in $models) {
            Invoke-RestMethod 'http://127.0.0.1:11434/api/generate' -Method Post -ContentType 'application/json' -Body (@{model=$model.name;keep_alive=0} | ConvertTo-Json) -TimeoutSec 30 | Out-Null
        }
    }
} catch { Write-Verbose 'No responding project Ollama instance to unload.' }
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
$env:HF_HUB_DISABLE_TELEMETRY = '1'
$env:DO_NOT_TRACK = '1'
$argsList = @($main,'--listen','127.0.0.1','--port','8188','--base-directory','C:\AI\state\comfyui','--models-directory','C:\AI\models\image','--output-directory','C:\AI\outputs\images','--input-directory','C:\AI\cache\engine-inputs\images','--temp-directory','C:\AI\cache\comfyui','--user-directory','C:\AI\state\comfyui\user','--offline','--disable-all-custom-nodes','--disable-assets','--disable-auto-launch','--fast-disk','--disable-pinned-memory','--reserve-vram','0.7')
$argsList += @('--cuda-device','0')
if ($Preset -eq 'advanced') {
    # Keep all image defaults intact. Video/audio use BF16 VAE and separately declared model paths.
    $argsList = @($argsList | ForEach-Object { if ($_ -eq 'C:\AI\outputs\images') { 'C:\AI\outputs' } else { $_ } })
    $argsList += @('--cache-none','--bf16-vae','--extra-model-paths-config','C:\AI\configs\advanced-model-paths.yaml')
} else {
    $argsList += @('--cache-ram','3','3','--fp32-vae')
}
if ($BF16TextEncoder) { $argsList += '--bf16-text-enc' }
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$proc = Start-ProjectService -Executable $python -Arguments $argsList -WorkingDirectory 'C:\AI\apps\comfyui' -StdoutPath "C:\AI\logs\comfyui-$stamp.stdout.log" -StderrPath "C:\AI\logs\comfyui-$stamp.stderr.log"
# Windows venv launchers can delegate to a child Python. Resolve the listening PID at readiness.
for ($i=0; $i -lt 90; $i++) {
    Start-Sleep -Seconds 1
    $proc.Refresh()
    if ($proc.HasExited) { throw 'ComfyUI exited; inspect its latest stderr log.' }
    try {
        $stats = Invoke-RestMethod 'http://127.0.0.1:8188/system_stats' -TimeoutSec 2
        $listener = @(Get-NetTCPConnection -LocalPort 8188 -State Listen -ErrorAction Stop)
        if ($listener.Count -ne 1 -or $listener[0].LocalAddress -ne '127.0.0.1') { throw 'Unexpected listener.' }
        $actual = Get-Process -Id $listener[0].OwningProcess
        $info = Get-CimInstance Win32_Process -Filter "ProcessId=$($actual.Id)"
        if ($info.CommandLine -notlike '*C:\AI\apps\comfyui\main.py*') { throw 'Listener is not the expected ComfyUI command.' }
        @{pid=$actual.Id;started=$actual.StartTime.ToUniversalTime().ToString('o');executable=$actual.Path;launcherPid=$proc.Id;main=$main;preset=$Preset;arguments=$argsList;memory_recovery_revision=1;launch_mode='wmi-independent-v1'} | ConvertTo-Json | Set-Content -LiteralPath 'C:\AI\logs\comfyui-process.json' -Encoding UTF8
        Write-Output $stats
        return
    } catch { }
}
throw 'ComfyUI did not become healthy; inspect logs before retrying.'
} finally {
    if ($held) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
