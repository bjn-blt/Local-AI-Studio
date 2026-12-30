# Optional reproducible CUDA provider target. Does not modify the CPU TTS venv.
$ErrorActionPreference='Stop'
. 'C:\AI\scripts\setup\project-env.ps1'
$plan=Get-Content -Raw 'C:\AI\reports\tts-cuda-download-plan.json' | ConvertFrom-Json
Write-Output "Pinned CUDA TTS runtime: $($plan.total_bytes) bytes across $($plan.files.Count) packages (cached files may be reused)."
if((Get-PSDrive C).Free -lt (75GB + 3*$plan.total_bytes)){throw 'The 75 GiB disk reserve would be violated.'}
if(@($plan.files | Where-Object bytes -gt 10000000000).Count){throw 'An individual download exceeds the separate approval boundary.'}
& 'C:\AI\apps\uv\uv.exe' pip install --python 'C:\AI\environments\tts\Scripts\python.exe' --target 'C:\AI\environments\tts-cuda-runtime' --require-hashes -r 'C:\AI\configs\tts-cuda-runtime.lock'
if($LASTEXITCODE){throw 'CUDA runtime target installation failed.'}
Write-Output 'Installed isolated package target. Actual CUDA session/kernel verification is required before claiming inference success.'
