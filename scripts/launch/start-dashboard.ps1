$ErrorActionPreference='Stop'
. 'C:\AI\scripts\setup\project-env.ps1'
. 'C:\AI\scripts\launch\independent-service.ps1'
$stateFile='C:\AI\logs\queue-process.json'
$listeners=@(Get-NetTCPConnection -LocalPort 8002 -State Listen -ErrorAction SilentlyContinue)
if($listeners.Count) {
    if(-not(Test-Path -LiteralPath $stateFile)) { throw 'Port 8002 belongs to an unrecorded service.' }
    $state=Get-Content -Raw -LiteralPath $stateFile | ConvertFrom-Json
    $process=Get-Process -Id $state.pid
    if($process.Path -ne $state.executable -or $process.StartTime.ToUniversalTime().Ticks -ne ([datetime]$state.started).ToUniversalTime().Ticks) { throw 'Queue process identity changed.' }
    foreach($listener in $listeners) { if($listener.LocalAddress -ne '127.0.0.1' -or $listener.OwningProcess -ne $state.pid) { throw 'Unexpected queue listener.' } }
    Invoke-RestMethod 'http://127.0.0.1:8002/health' -TimeoutSec 3
    return
}
$stamp=Get-Date -Format 'yyyyMMdd-HHmmss'
$main='C:\AI\scripts\automation\queue_server.py'
$launcher=Start-ProjectService -Executable 'C:\AI\environments\whisper\Scripts\python.exe' -Arguments $main -WorkingDirectory 'C:\AI' -StdoutPath "C:\AI\logs\queue-$stamp.stdout.log" -StderrPath "C:\AI\logs\queue-$stamp.stderr.log"
for($attempt=0;$attempt -lt 30;$attempt++) {
    Start-Sleep -Milliseconds 500
    $launcher.Refresh()
    if($launcher.HasExited) { throw 'Queue exited; inspect queue stderr log.' }
    try {
        $health=Invoke-RestMethod 'http://127.0.0.1:8002/health' -TimeoutSec 2
        $listener=@(Get-NetTCPConnection -LocalPort 8002 -State Listen -ErrorAction Stop)
        if($listener.Count -ne 1 -or $listener[0].LocalAddress -ne '127.0.0.1') { throw 'Unexpected queue binding.' }
        $actual=Get-Process -Id $listener[0].OwningProcess
        $info=Get-CimInstance Win32_Process -Filter "ProcessId=$($actual.Id)"
        if($info.CommandLine -notlike '*C:\AI\scripts\automation\queue_server.py*') { throw 'Unexpected queue command.' }
        @{pid=$actual.Id;started=$actual.StartTime.ToUniversalTime().ToString('o');executable=$actual.Path;launcherPid=$launcher.Id;main=$main;launch_mode='wmi-independent-v1'} | ConvertTo-Json | Set-Content -LiteralPath $stateFile -Encoding utf8
        Write-Output $health
        return
    } catch { }
}
throw 'Queue did not become ready.'
