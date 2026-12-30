$ErrorActionPreference='Stop'
. 'C:\AI\scripts\launch\independent-service.ps1'
$stateFile='C:\AI\logs\n8n-owned-process.json'
$runtime=Get-Content -LiteralPath 'C:\AI\configs\n8n-runtime.json' -Raw -Encoding UTF8|ConvertFrom-Json
$listeners=@(Get-NetTCPConnection -LocalPort 5680 -State Listen -ErrorAction SilentlyContinue)
if($listeners.Count) {
    if(-not(Test-Path -LiteralPath $stateFile)) { throw 'Port 5680 belongs to an unrecorded service.' }
    $state=Get-Content -LiteralPath $stateFile -Raw -Encoding UTF8|ConvertFrom-Json
    $process=Get-Process -Id $state.pid
    if($process.Path -ne $state.executable -or $process.StartTime.ToUniversalTime().Ticks -ne ([datetime]$state.started).ToUniversalTime().Ticks) { throw 'Owned n8n process identity changed.' }
    foreach($listener in $listeners) { if($listener.LocalAddress -ne '127.0.0.1' -or $listener.OwningProcess -ne $state.pid) { throw 'Unexpected owned n8n listener.' } }
    Invoke-RestMethod 'http://127.0.0.1:5680/healthz' -TimeoutSec 3
    return
}
foreach($port in @(5681,5682)) { if(@(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue).Count) { throw "Owned n8n port $port is already in use." } }
$disk=Get-PSDrive -Name C
if($disk.Free -lt 75GB) { throw 'Keep at least 75 GiB free before starting owned n8n.' }
$os=Get-CimInstance Win32_OperatingSystem
if(([uint64]$os.FreePhysicalMemory*1KB) -lt 2GB) { throw 'Free at least 2 GiB RAM before starting owned n8n.' }
& $runtime.node 'C:\AI\scripts\automation\n8n-owned.cjs' --verify
if($LASTEXITCODE -ne 0) { throw 'Owned n8n runtime verification failed.' }
$stamp=Get-Date -Format 'yyyyMMdd-HHmmss'
$main='C:\AI\scripts\automation\n8n-owned.cjs'
$launcher=Start-ProjectService -Executable $runtime.node -Arguments @($main) -WorkingDirectory 'C:\AI' -StdoutPath "C:\AI\logs\n8n-owned-$stamp.stdout.log" -StderrPath "C:\AI\logs\n8n-owned-$stamp.stderr.log"
$launcher.Refresh()
$record=@{pid=$launcher.Id;started=$launcher.StartTime.ToUniversalTime().ToString('o');executable=$launcher.Path;main=$main;port=5680;brokerPort=5681;controlPort=5682;launch_mode='wmi-independent-v1'}
[IO.File]::WriteAllText($stateFile,($record|ConvertTo-Json),[Text.UTF8Encoding]::new($false))
for($attempt=0;$attempt -lt 60;$attempt++) {
    Start-Sleep -Milliseconds 1000
    $launcher.Refresh()
    if($launcher.HasExited) { throw 'Owned n8n exited; inspect its project stderr log.' }
    try {
        $health=Invoke-RestMethod 'http://127.0.0.1:5680/healthz' -TimeoutSec 2
        $found=@(Get-NetTCPConnection -LocalPort 5680 -State Listen -ErrorAction Stop)
        if($found.Count -ne 1 -or $found[0].LocalAddress -ne '127.0.0.1' -or $found[0].OwningProcess -ne $launcher.Id) { throw 'Unexpected owned n8n binding.' }
        Write-Output 'Owned n8n ready at http://127.0.0.1:5680. Existing n8n remains unchanged.'
        return
    } catch { }
}
throw 'Owned n8n did not become ready; its recorded process was retained for diagnosis.'
