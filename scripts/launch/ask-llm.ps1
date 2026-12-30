param([Parameter(Mandatory=$true)][string]$Prompt,[ValidateSet('baseline','long-context')][string]$Preset='baseline')
$ErrorActionPreference = 'Stop'
$mutex = [Threading.Mutex]::new($false,'Local\C_AI_GPU_JOB')
$held = $false
try {
    try { $held = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $held = $true }
    if (-not $held) { throw 'Another project GPU job is active; wait for it to complete.' }
    $statePath = 'C:\AI\logs\comfyui-process.json'
    if (Test-Path -LiteralPath $statePath) {
        $state = Get-Content -Raw -LiteralPath $statePath | ConvertFrom-Json
        $proc = Get-Process -Id $state.pid -ErrorAction SilentlyContinue
        if ($proc) {
            if ($proc.Path -ne $state.executable -or $proc.StartTime.ToUniversalTime().Ticks -ne ([datetime]$state.started).ToUniversalTime().Ticks) { throw 'Recorded image service identity changed.' }
            $queue = Invoke-RestMethod 'http://127.0.0.1:8188/queue' -TimeoutSec 5
            if (@($queue.queue_running).Count -or @($queue.queue_pending).Count) { throw 'Image work is active or queued; wait before loading the LLM.' }
            Invoke-RestMethod 'http://127.0.0.1:8188/free' -Method Post -ContentType 'application/json' -Body '{"unload_models":true,"free_memory":true}' -TimeoutSec 15 | Out-Null
            Start-Sleep -Seconds 1
        }
    }
    & 'C:\AI\scripts\launch\start-llm.ps1' | Out-Null
    $configPath = if ($Preset -eq 'long-context') { 'C:\AI\configs\llm-long-context.json' } else { 'C:\AI\configs\llm-baseline.json' }
    $config = Get-Content -Raw -LiteralPath $configPath | ConvertFrom-Json
    $tags = Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 10
    $model = @($tags.models | Where-Object name -eq $config.model)
    if ($model.Count -ne 1 -or $model[0].digest -ne $config.expected_digest) { throw 'Tested model digest is absent or changed; review before updating the baseline config.' }
    if ((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory -lt 2MB) { throw 'GPU model loading still needs at least 2 GiB free system RAM.' }
    $loadBody=@{model=$config.model;options=$config.options;keep_alive='30s'} | ConvertTo-Json -Depth 8
    Invoke-RestMethod 'http://127.0.0.1:11434/api/generate' -Method Post -ContentType 'application/json' -Body $loadBody -TimeoutSec 240 | Out-Null
    $placement=@((Invoke-RestMethod 'http://127.0.0.1:11434/api/ps' -TimeoutSec 10).models | Where-Object name -eq $config.model)
    if($placement.Count -ne 1 -or $placement[0].size_vram -le 0) {
        Invoke-RestMethod 'http://127.0.0.1:11434/api/generate' -Method Post -ContentType application/json -Body (@{model=$config.model;keep_alive=0} | ConvertTo-Json) -TimeoutSec 30 | Out-Null
        throw 'GPU-first policy: CPU-only model placement refused.'
    }
    $body = @{model=$config.model;messages=@(@{role='user';content=$Prompt});stream=$false;think=$config.think;options=$config.options;keep_alive='2m'} | ConvertTo-Json -Depth 8
    $bytes = [Text.Encoding]::UTF8.GetBytes($body)
    $response = Invoke-RestMethod 'http://127.0.0.1:11434/api/chat' -Method Post -ContentType 'application/json; charset=utf-8' -Body $bytes -TimeoutSec 240
    Write-Output $response.message.content
} finally {
    if ($held) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
