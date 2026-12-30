param(
    [Parameter(Mandatory=$true)][string]$Prompt,
    [Parameter(Mandatory=$true)][string]$InputImage,
    [Parameter(Mandatory=$true)][string]$MaskImage,
    [ValidateSet(512,576,640,704,768,832,896,960,1024)][int]$Width=1024,
    [ValidateSet(512,576,640,704,768,832,896,960,1024)][int]$Height=1024,
    [ValidateRange(0,2147483647)][int]$Seed=42
)
$ErrorActionPreference='Stop'
& 'C:\AI\scripts\launch\start-images.ps1' | Out-Null
try {
    & 'C:\AI\environments\comfyui\Scripts\python.exe' 'C:\AI\scripts\automation\generate_image.py' --prompt $Prompt --input-image $InputImage --mask-image $MaskImage --width $Width --height $Height --seed $Seed --label masked-edit
    if ($LASTEXITCODE -ne 0) { throw 'Masked edit failed; inspect benchmarks/raw/images.' }
} finally { & 'C:\AI\scripts\launch\stop-images.ps1' | Out-Null }
