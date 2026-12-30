param([Parameter(Mandatory=$true)][string]$Image)
$ErrorActionPreference='Stop'
& 'C:\AI\scripts\launch\start-images.ps1' -Preset advanced | Out-Null
try {
    & 'C:\AI\environments\comfyui\Scripts\python.exe' 'C:\AI\scripts\automation\generate-extra.py' upscaler --image $Image
    if ($LASTEXITCODE -ne 0) { throw 'Upscale job failed; inspect benchmarks/raw/upscaler.' }
} finally { & 'C:\AI\scripts\launch\stop-images.ps1' | Out-Null }
