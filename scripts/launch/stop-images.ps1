$ErrorActionPreference = 'Stop'
$mutex = [Threading.Mutex]::new($false,'Local\C_AI_GPU_JOB')
$held = $false
try {
try { $held = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $held = $true }
if (-not $held) { throw 'Another project GPU job is active; wait before stopping images.' }
$stateFile = 'C:\AI\logs\comfyui-process.json'
if (-not (Test-Path -LiteralPath $stateFile)) { Write-Output 'No recorded ComfyUI instance.'; return }
$state = Get-Content -Raw -LiteralPath $stateFile | ConvertFrom-Json
$proc = Get-Process -Id $state.pid -ErrorAction SilentlyContinue
if (-not $proc) { Write-Output 'ComfyUI is already stopped.'; return }
if ($proc.Path -ne $state.executable -or $proc.StartTime.ToUniversalTime().Ticks -ne ([datetime]$state.started).ToUniversalTime().Ticks) { throw 'Process identity changed; refusing to stop it.' }
$queue = Invoke-RestMethod 'http://127.0.0.1:8188/queue' -TimeoutSec 5
if (@($queue.queue_running).Count -gt 0 -or @($queue.queue_pending).Count -gt 0) { throw 'Image work is active or queued; cancel the project job explicitly before stopping.' }
Invoke-RestMethod 'http://127.0.0.1:8188/free' -Method Post -ContentType 'application/json' -Body '{"unload_models":true,"free_memory":true}' -TimeoutSec 15 | Out-Null
Stop-Process -Id $proc.Id
if (-not $proc.WaitForExit(10000)) { throw 'ComfyUI process did not exit within 10 seconds.' }
Write-Output 'Stopped the recorded ComfyUI instance.'
} finally {
    if ($held) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
