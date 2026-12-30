$ErrorActionPreference = 'Continue'
$os = Get-CimInstance Win32_OperatingSystem
[pscustomobject]@{FreeRamGiB=[math]::Round($os.FreePhysicalMemory/1MB,2);FreeDiskGiB=[math]::Round((Get-PSDrive C).Free/1GB,2)} | Format-List
nvidia-smi --query-gpu=name,memory.used,memory.free,utilization.gpu,temperature.gpu --format=csv
try {
    Invoke-RestMethod 'http://127.0.0.1:11434/api/version' -TimeoutSec 3 | Format-List
    (Invoke-RestMethod 'http://127.0.0.1:11434/api/tags' -TimeoutSec 3).models | Select-Object name,size,digest | Format-Table
    (Invoke-RestMethod 'http://127.0.0.1:11434/api/ps' -TimeoutSec 3).models | Select-Object name,size_vram,context_length,expires_at | Format-Table
} catch { Write-Output 'Project Ollama API is not responding on 127.0.0.1:11434.' }
try {
    $images = Invoke-RestMethod 'http://127.0.0.1:8188/system_stats' -TimeoutSec 3
    $queue = Invoke-RestMethod 'http://127.0.0.1:8188/queue' -TimeoutSec 3
    [pscustomobject]@{ComfyUI=$images.system.comfyui_version;Endpoint='http://127.0.0.1:8188';Running=@($queue.queue_running).Count;Pending=@($queue.queue_pending).Count} | Format-List
} catch { Write-Output 'ComfyUI API is not responding on 127.0.0.1:8188.' }
try { Invoke-RestMethod 'http://127.0.0.1:8001/health' -TimeoutSec 3 | Format-List } catch { Write-Output 'Speech API is not responding on 127.0.0.1:8001.' }
try {
    Invoke-RestMethod 'http://127.0.0.1:8002/health' -TimeoutSec 3 | Format-List
    (Invoke-RestMethod 'http://127.0.0.1:8002/jobs' -TimeoutSec 3).jobs | Select-Object -First 8 id,kind,status | Format-Table
} catch { Write-Output 'Local AI Studio queue is not responding on 127.0.0.1:8002.' }
foreach ($name in @('speech','embedding','video','music','3d','upscaler')) {
    $path = "C:\AI\reports\$name-model-install.json"
    if ($name -eq 'embedding') { $path='C:\AI\reports\embedding-install.json' }
    if ($name -in @('3d','upscaler')) { $path="C:\AI\reports\$name-install.json" }
    if (Test-Path -LiteralPath $path) {
        $receipt=Get-Content -Raw -LiteralPath $path | ConvertFrom-Json
        [pscustomobject]@{Component=$name;FilesVerified=$receipt.verified;InferenceTested=$receipt.inferenceTested;UsableOutputVerified=$receipt.usableOutputVerified;Receipt=$path} | Format-List
    }
}
Write-Output 'Studio: http://127.0.0.1:8002. Outputs: C:\AI\outputs (jobs, images, speech, transcriptions, embeddings, video, music, 3d). Measurements: C:\AI\benchmarks\results. Use the Studio queue for FIFO scheduling; native API/GUI calls bypass it.'
if ($os.FreePhysicalMemory -lt 2MB) { Write-Warning 'Less than 2 GiB system RAM available; heavy jobs may refuse to start.' }
