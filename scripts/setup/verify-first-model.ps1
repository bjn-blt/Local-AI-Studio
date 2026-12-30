$ErrorActionPreference = 'Stop'
$before = Get-Content -Raw -LiteralPath 'C:\AI\reports\qwen3.5-4b-manifest-before.json' | ConvertFrom-Json
$manifestPath = 'C:\AI\models\llm\manifests\registry.ollama.ai\library\qwen3.5\4b'
$after = Get-Content -Raw -LiteralPath $manifestPath | ConvertFrom-Json
if ($before.config.digest -ne $after.config.digest) { throw 'Model config changed.' }
foreach ($expected in $before.layers) {
    $actual = @($after.layers | Where-Object { $_.digest -eq $expected.digest -and $_.mediaType -eq $expected.mediaType -and $_.size -eq $expected.size })
    if ($actual.Count -ne 1) { throw ('Reviewed layer missing or altered: ' + $expected.digest) }
}
$extra = @($after.layers | Where-Object digest -NotIn $before.layers.digest)
foreach ($layer in $extra) {
    if ($layer.mediaType -notin @('application/vnd.ollama.manifest.list.v2+json','application/vnd.docker.distribution.manifest.v2+json')) { throw 'Unreviewed non-manifest layer.' }
}
$checks = foreach ($layer in @($after.layers) + @($after.config)) {
    $path = Join-Path 'C:\AI\models\llm\blobs' ($layer.digest -replace ':','-')
    $hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $path).Hash.ToLowerInvariant()
    if ('sha256:' + $hash -ne $layer.digest -or (Get-Item -LiteralPath $path).Length -ne $layer.size) { throw ('Blob verification failed: ' + $path) }
    [ordered]@{digest=$layer.digest;bytes=$layer.size;passed=$true}
}
Copy-Item -LiteralPath $manifestPath -Destination 'C:\AI\reports\qwen3.5-4b-manifest-installed.json'
$show = Invoke-RestMethod 'http://127.0.0.1:11434/api/show' -Method Post -ContentType 'application/json' -Body '{"model":"qwen3.5:4b"}' -TimeoutSec 30
$show | ConvertTo-Json -Depth 15 | Set-Content -LiteralPath 'C:\AI\reports\qwen3.5-4b-installed-metadata.json' -Encoding UTF8
$tags = Invoke-RestMethod 'http://127.0.0.1:11434/api/tags'
[ordered]@{checkedAt=[DateTimeOffset]::Now.ToString('o');passed=$true;blobChecks=@($checks);metadataOnlyExtraLayers=$extra;model=($tags.models | Where-Object name -eq 'qwen3.5:4b');details=$show.details;capabilities=$show.capabilities} | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath 'C:\AI\reports\qwen3.5-4b-integrity.json' -Encoding UTF8
$show.details | ConvertTo-Json
$show.capabilities | ConvertTo-Json
