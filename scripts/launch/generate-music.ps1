param(
    [string]$Prompt='Instrumental, gentle acoustic guitar, warm electric piano, steady soft drums, relaxed melodic loop, no vocals',
    [ValidateRange(10,30)][int]$Seconds=10,
    [ValidateRange(0,2147483647)][int]$Seed=42,
    [switch]$Planner=$true,
    [switch]$KeepServer
)
$ErrorActionPreference='Stop'
& 'C:\AI\scripts\launch\start-music.ps1' | Out-Null
try {
    $jobArgs=@('C:\AI\scripts\automation\generate_advanced.py','music','--prompt',$Prompt,'--seconds',$Seconds,'--seed',$Seed)
    if ($Planner) { $jobArgs+='--planner' }
    & 'C:\AI\environments\comfyui\Scripts\python.exe' @jobArgs
    if ($LASTEXITCODE -ne 0) { throw 'Music job failed; inspect benchmarks/raw/music and ComfyUI logs.' }
} finally {
    if (-not $KeepServer) { & 'C:\AI\scripts\launch\stop-images.ps1' | Out-Null }
}
