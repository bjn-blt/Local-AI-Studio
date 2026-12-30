# Restore only the approved, isolated Laya/NCM trial runtime.
$ErrorActionPreference='Stop'
. 'C:\AI\scripts\setup\project-env.ps1'
$researchPlan=Get-Content -LiteralPath 'C:\AI\reports\research-models-download-plan.json' -Raw -Encoding utf8 | ConvertFrom-Json
Write-Output "Research artifacts: $($researchPlan.artifact_total_bytes) bytes; dependency archives: $($researchPlan.package_archive_total_bytes) bytes, cache reuse possible."
if((Get-PSDrive C).Free -lt (75GB+4*$researchPlan.total_archive_upper_bound_bytes)){throw 'The 75 GiB disk reserve would be violated.'}
if(@($researchPlan.files+$researchPlan.packages | Where-Object bytes -gt 10000000000).Count){throw 'An individual download exceeds the separate approval boundary.'}
if(-not (Test-Path -LiteralPath 'C:\AI\environments\research-models\Scripts\python.exe')){
    & 'C:\AI\apps\uv\uv.exe' venv 'C:\AI\environments\research-models' --python 'C:\AI\environments\comfyui\Scripts\python.exe'
    if($LASTEXITCODE){throw 'Could not create the isolated research environment.'}
}
& 'C:\AI\apps\uv\uv.exe' pip install --python 'C:\AI\environments\research-models\Scripts\python.exe' --require-hashes -r 'C:\AI\configs\research-models-requirements.lock' --index-strategy unsafe-best-match
if($LASTEXITCODE){throw 'Research runtime installation failed.'}
& 'C:\AI\environments\whisper\Scripts\python.exe' 'C:\AI\scripts\setup\prepare-research-models.py' --download
if($LASTEXITCODE){throw 'Research artifact verification failed.'}
& 'C:\AI\apps\uv\uv.exe' pip check --python 'C:\AI\environments\research-models\Scripts\python.exe'
if($LASTEXITCODE){throw 'Research dependency verification failed.'}
