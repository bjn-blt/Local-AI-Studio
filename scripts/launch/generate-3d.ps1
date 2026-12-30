param([Parameter(Mandatory=$true)][string]$Image,[ValidateSet(64,128,192,256)][int]$Octree=128,[ValidateRange(0,2147483647)][int]$Seed=42,[ValidateSet('surface net','basic')][string]$Algorithm='surface net')
$ErrorActionPreference='Stop'
& 'C:\AI\scripts\launch\start-images.ps1' -Preset advanced | Out-Null
try {
    & 'C:\AI\environments\comfyui\Scripts\python.exe' 'C:\AI\scripts\automation\generate-extra.py' 3d --image $Image --octree $Octree --seed $Seed --algorithm $Algorithm
    if ($LASTEXITCODE -ne 0) { throw '3D job failed; inspect benchmarks/raw/3d.' }
} finally { & 'C:\AI\scripts\launch\stop-images.ps1' | Out-Null }
