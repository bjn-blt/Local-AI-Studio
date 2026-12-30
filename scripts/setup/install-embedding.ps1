$ErrorActionPreference='Stop'
$mutex=[Threading.Mutex]::new($false,'Local\C_AI_GPU_JOB');$held=$false
try {
try { $held=$mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $held=$true }
if (-not $held) { throw 'Another project job is active; wait before model installation.' }
$receipt='C:\AI\reports\embedding-install.json'
if (Test-Path -LiteralPath $receipt) { throw 'Embedding receipt exists; inspect it before repeating.' }
$selection=Get-Content C:\AI\reports\embedding-selection.json -Raw | ConvertFrom-Json
if ($selection.model -ne 'qwen3-embedding:0.6b' -or $selection.manifest.layers[0].digest -ne 'sha256:06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439') { throw 'Unexpected model selection.' }
if ((Get-PSDrive C).Free - $selection.layerTotalBytes -lt 75GB) { throw 'Disk reserve would be violated.' }
& C:\AI\scripts\launch\start-llm.ps1 | Out-Null
$pull=Invoke-RestMethod http://127.0.0.1:11434/api/pull -Method Post -ContentType application/json -Body '{"model":"qwen3-embedding:0.6b","stream":false}' -TimeoutSec 600
if ($pull.status -ne 'success') { throw 'Pull did not report success.' }
$manifestPath='C:\AI\models\llm\manifests\registry.ollama.ai\library\qwen3-embedding\0.6b'
$after=Get-Content $manifestPath -Raw | ConvertFrom-Json
$before=$selection.manifest
if ($after.config.digest -ne $before.config.digest) { throw 'Embedding config changed.' }
foreach ($expected in $before.layers) {
    $found=@($after.layers | Where-Object { $_.digest -eq $expected.digest -and $_.size -eq $expected.size -and $_.mediaType -eq $expected.mediaType })
    if ($found.Count -ne 1) { throw 'Reviewed embedding layer absent/changed.' }
}
foreach ($extra in @($after.layers | Where-Object digest -NotIn $before.layers.digest)) {
    if ($extra.mediaType -notin @('application/vnd.ollama.manifest.list.v2+json','application/vnd.docker.distribution.manifest.v2+json')) { throw 'Unreviewed embedding payload.' }
}
$checks=foreach ($item in @($after.config)+@($after.layers)) {
    $path=Join-Path C:\AI\models\llm\blobs ($item.digest -replace ':','-')
    if ((Get-Item $path).Length -ne $item.size -or ('sha256:'+(Get-FileHash $path -Algorithm SHA256).Hash.ToLowerInvariant()) -ne $item.digest) { throw 'Embedding blob integrity mismatch.' }
    @{digest=$item.digest;bytes=$item.size;passed=$true}
}
$tag=@((Invoke-RestMethod http://127.0.0.1:11434/api/tags).models | Where-Object name -eq $selection.model)[0]
$metadata=Invoke-RestMethod http://127.0.0.1:11434/api/show -Method Post -ContentType application/json -Body '{"model":"qwen3-embedding:0.6b"}'
@{verified=$true;checkedAt=(Get-Date).ToString('o');licenseApproval='User explicitly approved Qwen3-Embedding 0.6B and Apache 2.0 license';model=$tag;details=$metadata.details;modelInfo=$metadata.model_info;capabilities=$metadata.capabilities;blobChecks=@($checks);inferenceTested=$false} | ConvertTo-Json -Depth 12 | Set-Content $receipt -Encoding UTF8
Get-Content $receipt -Raw
} finally { if ($held) { $mutex.ReleaseMutex() };$mutex.Dispose() }
