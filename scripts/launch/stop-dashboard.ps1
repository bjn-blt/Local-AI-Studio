$ErrorActionPreference='Stop'
$stateFile='C:\AI\logs\queue-process.json'
if(-not(Test-Path -LiteralPath $stateFile)) { Write-Output 'No recorded queue.';return }
$state=Get-Content -Raw -LiteralPath $stateFile | ConvertFrom-Json
$process=Get-Process -Id $state.pid -ErrorAction SilentlyContinue
if(-not $process) { Write-Output 'Queue already stopped.';return }
if($process.Path -ne $state.executable -or $process.StartTime.ToUniversalTime().Ticks -ne ([datetime]$state.started).ToUniversalTime().Ticks) { throw 'Queue identity changed.' }
Invoke-RestMethod 'http://127.0.0.1:8002/shutdown' -Method Post -ContentType application/json -Body '{}' -TimeoutSec 10 | Out-Null
if(-not $process.WaitForExit(10000)) { throw 'Queue did not shut down in ten seconds.' }
Write-Output 'Queue/dashboard stopped.'
