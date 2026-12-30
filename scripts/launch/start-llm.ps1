$ErrorActionPreference = 'Stop'
. 'C:\AI\scripts\setup\project-env.ps1'
. 'C:\AI\scripts\launch\independent-service.ps1'
$exe = 'C:\AI\apps\ollama\ollama.exe'
if (-not (Test-Path -LiteralPath $exe)) { throw 'Portable Ollama is not installed.' }
$listener = @(Get-NetTCPConnection -LocalPort 11434 -State Listen -ErrorAction SilentlyContinue)
if ($listener.Count) {
    foreach ($item in $listener) {
        $owner = Get-Process -Id $item.OwningProcess
        if ($owner.Path -ne $exe -or $item.LocalAddress -notin @('127.0.0.1','::1')) {
            throw 'Port 11434 is already owned by another service or is not loopback-only.'
        }
    }
    Invoke-RestMethod 'http://127.0.0.1:11434/api/version'
    return
}
New-Item -ItemType Directory -Force -Path 'C:\AI\logs','C:\AI\models\llm' | Out-Null
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$proc = Start-ProjectService -Executable $exe -Arguments 'serve' -WorkingDirectory 'C:\AI' -StdoutPath "C:\AI\logs\ollama-$stamp.stdout.log" -StderrPath "C:\AI\logs\ollama-$stamp.stderr.log"
@{pid=$proc.Id;started=$proc.StartTime.ToUniversalTime().ToString('o');executable=$exe;launch_mode='wmi-independent-v1'} | ConvertTo-Json | Set-Content -LiteralPath 'C:\AI\logs\ollama-process.json' -Encoding UTF8
for ($i=0; $i -lt 30; $i++) {
    Start-Sleep -Milliseconds 500
    $proc.Refresh()
    if ($proc.HasExited) { throw 'Ollama exited; inspect the latest stderr log.' }
    try {
        $version = Invoke-RestMethod 'http://127.0.0.1:11434/api/version' -TimeoutSec 2
        Write-Output $version
        return
    } catch { }
}
throw 'Ollama did not become healthy in time; inspect logs before retrying.'
