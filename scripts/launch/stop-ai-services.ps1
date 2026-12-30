# Stops only recorded project services; an active helper job prevents shutdown.
$ErrorActionPreference = 'Stop'
if(Test-Path -LiteralPath 'C:\AI\logs\queue-process.json') {
    & 'C:\AI\scripts\launch\stop-dashboard.ps1'
}
$mutex = [Threading.Mutex]::new($false,'Local\C_AI_GPU_JOB')
$held = $false
try {
try { $held = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $held = $true }
if (-not $held) { throw 'Another project GPU job is active; wait before stopping services.' }
& 'C:\AI\scripts\launch\stop-speech.ps1'
& 'C:\AI\scripts\launch\stop-images.ps1'
$statePath = 'C:\AI\logs\ollama-process.json'
if (-not (Test-Path -LiteralPath $statePath)) { Write-Output 'No recorded project Ollama instance.'; return }
$state = Get-Content -Raw -LiteralPath $statePath | ConvertFrom-Json
$proc = Get-Process -Id $state.pid -ErrorAction SilentlyContinue
if (-not $proc) { Write-Output 'Recorded process is no longer running.'; return }
if ($proc.Path -ne $state.executable -or $proc.StartTime.ToUniversalTime().Ticks -ne ([datetime]$state.started).ToUniversalTime().Ticks) { throw 'Process identity changed; refusing to stop it.' }
$models = Invoke-RestMethod 'http://127.0.0.1:11434/api/ps' -TimeoutSec 5
foreach ($model in $models.models) {
    $body = @{model=$model.name;keep_alive=0} | ConvertTo-Json
    Invoke-RestMethod 'http://127.0.0.1:11434/api/generate' -Method Post -ContentType 'application/json' -Body $body -TimeoutSec 30 | Out-Null
}
Stop-Process -Id $proc.Id
if (-not $proc.WaitForExit(10000)) { throw 'Ollama process did not exit within 10 seconds.' }
Write-Output 'Stopped the recorded project Ollama instance.'
} finally {
    if ($held) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
