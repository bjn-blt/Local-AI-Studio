param(
    [Parameter(Mandatory=$true)][string]$Prompt,
    [ValidateRange(512,1024)][int]$Width=768,
    [ValidateRange(512,1024)][int]$Height=768,
    [ValidateRange(0,2147483647)][int]$Seed=42,
    [ValidatePattern('^[A-Za-z0-9_-]{1,64}$')][string]$Label='image'
)
$ErrorActionPreference='Stop'
if ($Width % 64 -or $Height % 64) { throw 'Width and height must be multiples of 64.' }
& 'C:\AI\scripts\launch\start-images.ps1' | Out-Null
& 'C:\AI\environments\comfyui\Scripts\python.exe' 'C:\AI\scripts\automation\generate_image.py' --prompt $Prompt --width $Width --height $Height --seed $Seed --label $Label
if ($LASTEXITCODE -ne 0) { throw "Image generation failed with exit code $LASTEXITCODE; inspect benchmarks/raw/images and ComfyUI logs." }
