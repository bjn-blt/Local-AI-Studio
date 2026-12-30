# Restore the verified foundation only. No driver/Toolkit/global PATH changes.
$ErrorActionPreference = 'Stop'
. 'C:\AI\scripts\setup\project-env.ps1'
if ((Get-PSDrive C).Free -lt 85GB) { throw 'Insufficient free space to preserve the project reserve.' }
$uv = 'C:\AI\apps\uv\uv.exe'
if (-not (Test-Path -LiteralPath $uv)) { throw 'Restore checksum-verified uv 0.13.3 first; see docs\installation.md.' }
& $uv python install 3.12.15 --no-bin --no-registry
if ($LASTEXITCODE -ne 0) { throw 'Managed Python installation failed.' }
$python = 'C:\AI\environments\cuda-validation\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    & $uv venv 'C:\AI\environments\cuda-validation' --python 3.12.15 --managed-python
    if ($LASTEXITCODE -ne 0) { throw 'Environment creation failed.' }
}
& $uv pip install --python $python --index-url 'https://download.pytorch.org/whl/cu128' --only-binary ':all:' --require-hashes -r 'C:\AI\configs\cuda-validation-requirements.lock'
if ($LASTEXITCODE -ne 0) { throw 'Locked installation failed.' }
& $uv pip check --python $python
if ($LASTEXITCODE -ne 0) { throw 'Dependency verification failed.' }
Write-Output 'Environment restored. Existing CUDA result is preserved; archive it before intentionally repeating validation.'
