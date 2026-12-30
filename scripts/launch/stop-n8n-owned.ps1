$ErrorActionPreference='Stop'
$stateFile='C:\AI\logs\n8n-owned-process.json'
if(-not(Test-Path -LiteralPath $stateFile)) { Write-Output 'No recorded owned n8n.';return }
$state=Get-Content -LiteralPath $stateFile -Raw -Encoding UTF8|ConvertFrom-Json
$process=Get-Process -Id $state.pid -ErrorAction SilentlyContinue
if(-not $process) { Write-Output 'Owned n8n is already stopped.';return }
if($process.Path -ne $state.executable -or $process.StartTime.ToUniversalTime().Ticks -ne ([datetime]$state.started).ToUniversalTime().Ticks) { throw 'Owned n8n identity changed; refusing stop.' }
$control=Get-Content -LiteralPath 'C:\AI\state\n8n-owned\control.json' -Raw -Encoding UTF8|ConvertFrom-Json
if($control.pid -ne $state.pid -or $control.port -ne 5682) { throw 'Owned n8n control identity changed.' }
$listeners=@(Get-NetTCPConnection -LocalPort 5682 -State Listen -ErrorAction Stop)
if($listeners.Count -ne 1 -or $listeners[0].LocalAddress -ne '127.0.0.1' -or $listeners[0].OwningProcess -ne $state.pid) { throw 'Unexpected owned n8n control listener.' }
$headers=@{Authorization='Bearer '+$control.token}
Invoke-RestMethod 'http://127.0.0.1:5682/shutdown' -Method Post -Headers $headers -ContentType application/json -Body '{}' -TimeoutSec 10|Out-Null
if(-not $process.WaitForExit(40000)) { throw 'Owned n8n has not stopped; it was not forcibly terminated.' }
Write-Output 'Owned n8n stopped gracefully. Existing n8n was not touched.'
