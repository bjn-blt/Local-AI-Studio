$ErrorActionPreference='Stop'
$mutex=[Threading.Mutex]::new($false,'Local\C_AI_GPU_JOB');$held=$false
try {
    try { $held=$mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $held=$true }
    if (-not $held) { throw 'Another project GPU/speech job is active; wait before stopping speech.' }
    $file='C:\AI\logs\speech-process.json'
    if (-not (Test-Path -LiteralPath $file)) { Write-Output 'No recorded speech service.';return }
    $state=Get-Content $file -Raw | ConvertFrom-Json
    $proc=Get-Process -Id $state.pid -ErrorAction SilentlyContinue
    if (-not $proc) { Write-Output 'Speech service already stopped.';return }
    if ($proc.Path -ne $state.executable -or $proc.StartTime.ToUniversalTime().Ticks -ne ([datetime]$state.started).ToUniversalTime().Ticks) { throw 'Speech process identity changed; refusing to stop.' }
    Stop-Process -Id $proc.Id
    if (-not $proc.WaitForExit(10000)) { throw 'Speech process did not exit within 10 seconds.' }
    Write-Output 'Stopped recorded local speech service.'
} finally { if ($held) { $mutex.ReleaseMutex() };$mutex.Dispose() }
