$ErrorActionPreference='Stop'
. 'C:\AI\scripts\setup\project-env.ps1'
. 'C:\AI\scripts\launch\independent-service.ps1'
$stateFile='C:\AI\logs\speech-process.json'
$listeners=@(Get-NetTCPConnection -LocalPort 8001 -State Listen -ErrorAction SilentlyContinue)
if ($listeners.Count) {
    if (-not (Test-Path -LiteralPath $stateFile)) { throw 'Port 8001 is already occupied by an unrecorded service.' }
    $state=Get-Content $stateFile -Raw | ConvertFrom-Json
    $proc=Get-Process -Id $state.pid
    if ($proc.Path -ne $state.executable -or $proc.StartTime.ToUniversalTime().Ticks -ne ([datetime]$state.started).ToUniversalTime().Ticks) { throw 'Speech service identity changed.' }
    foreach ($listener in $listeners) { if ($listener.OwningProcess -ne $proc.Id -or $listener.LocalAddress -ne '127.0.0.1') { throw 'Unexpected speech listener.' } }
    Invoke-RestMethod http://127.0.0.1:8001/health -TimeoutSec 3
    return
}
$stamp=Get-Date -Format 'yyyyMMdd-HHmmss'
$main='C:\AI\scripts\automation\speech_server.py'
$proc=Start-ProjectService -Executable 'C:\AI\environments\tts\Scripts\python.exe' -Arguments $main -WorkingDirectory C:\AI -StdoutPath "C:\AI\logs\speech-$stamp.stdout.log" -StderrPath "C:\AI\logs\speech-$stamp.stderr.log"
for ($attempt=0;$attempt -lt 30;$attempt++) {
    Start-Sleep -Milliseconds 500
    $proc.Refresh()
    if ($proc.HasExited) { throw 'Speech server exited; inspect latest speech stderr log.' }
    try {
        $health=Invoke-RestMethod http://127.0.0.1:8001/health -TimeoutSec 2
        $listener=@(Get-NetTCPConnection -LocalPort 8001 -State Listen -ErrorAction Stop)
        if ($listener.Count -ne 1 -or $listener[0].LocalAddress -ne '127.0.0.1') { throw 'Unexpected speech listener' }
        $actual=Get-Process -Id $listener[0].OwningProcess
        $info=Get-CimInstance Win32_Process -Filter "ProcessId=$($actual.Id)"
        if ($info.CommandLine -notlike '*C:\AI\scripts\automation\speech_server.py*') { throw 'Unexpected speech command.' }
        @{pid=$actual.Id;started=$actual.StartTime.ToUniversalTime().ToString('o');executable=$actual.Path;main=$main;launcherPid=$proc.Id;launch_mode='wmi-independent-v1'} | ConvertTo-Json | Set-Content $stateFile -Encoding UTF8
        Write-Output $health
        return
    } catch { }
}
throw 'Speech service did not become ready; inspect logs before retrying.'
