param(
    [Parameter(Mandatory=$true)][string]$Prompt,
    [ValidateRange(256,640)][int]$Width=384,
    [ValidateRange(256,512)][int]$Height=256,
    [ValidateSet(17,25,33,49)][int]$Frames=17,
    [ValidateRange(0,2147483647)][int]$Seed=42,
    [string]$Image,
    [switch]$KeepServer
)
$ErrorActionPreference='Stop'
if ($Width % 32 -or $Height % 32) { throw 'Video dimensions must be multiples of 32.' }
& 'C:\AI\scripts\launch\start-video.ps1' | Out-Null
$jobArgs=@('C:\AI\scripts\automation\generate_advanced.py','video','--prompt',$Prompt,'--width',$Width,'--height',$Height,'--frames',$Frames,'--seed',$Seed)
if ($Image) { $jobArgs+=@('--image',$Image) }
try {
    & 'C:\AI\environments\comfyui\Scripts\python.exe' @jobArgs
    if ($LASTEXITCODE -ne 0) { throw 'Video job failed; inspect benchmarks/raw/video and ComfyUI logs.' }
} finally {
    if (-not $KeepServer) { & 'C:\AI\scripts\launch\stop-images.ps1' | Out-Null }
}
