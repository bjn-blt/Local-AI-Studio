[CmdletBinding()]
param([switch]$Accept, [string]$HomePath, [switch]$Resume)
$ErrorActionPreference = 'Stop'
$source = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))
if (-not $Accept) {
    Write-Host 'Install Local AI Studio into your private application-data folder.'
    Write-Host 'Downloads pinned uv (15.2 MB), Python 3.12.15 and core dependencies; models are separate.'
    Write-Host 'No administrator access, global Python/PATH/policy change or automatic startup.'
    if ((Read-Host 'Read docs/native-installation.md. Type INSTALL to continue') -cne 'INSTALL') { return }
}
if ($env:PROCESSOR_ARCHITEW6432 -and $env:PROCESSOR_ARCHITEW6432 -ne 'AMD64') { throw 'Windows x64 is required.' }
if (-not $env:PROCESSOR_ARCHITEW6432 -and $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') { throw 'Windows x64 is required.' }
$archiveName = 'uv-x86_64-pc-windows-msvc.zip'
$expected = 'bb701bd35b586c45966654ea2703c9bd116a6a4fc0a8ca755bd644c2c41c5ebe'
$work = Join-Path ([IO.Path]::GetTempPath()) ('local-ai-studio-bootstrap-' + [guid]::NewGuid().ToString('N'))
[IO.Directory]::CreateDirectory($work) | Out-Null
try {
    $archive = Join-Path $work $archiveName
    $bundled = Join-Path $source ('native-tools/' + $archiveName)
    if (Test-Path -LiteralPath $bundled -PathType Leaf) { Copy-Item -LiteralPath $bundled -Destination $archive }
    else {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -UseBasicParsing -Uri ('https://github.com/astral-sh/uv/releases/download/0.13.3/' + $archiveName) -OutFile $archive
    }
    if ((Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant() -ne $expected) { throw 'uv SHA-256 mismatch. Installation stopped.' }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::OpenRead($archive)
    try {
        $entries = @($zip.Entries | Where-Object { $_.FullName -ceq 'uv.exe' })
        if ($entries.Count -ne 1 -or $entries[0].Length -gt 100MB) { throw 'Unexpected uv archive layout.' }
        $uv = Join-Path $work 'uv.exe'
        $reader = $entries[0].Open()
        $writer = [IO.File]::Open($uv, [IO.FileMode]::CreateNew)
        try { $reader.CopyTo($writer) } finally { $writer.Dispose(); $reader.Dispose() }
    } finally { $zip.Dispose() }
    $env:UV_NO_CONFIG = '1'; $env:UV_PYTHON_INSTALL_BIN = '0'; $env:PYTHONUTF8 = '1'; $env:PYTHONDONTWRITEBYTECODE = '1'
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $env:LOCALAPPDATA 'Local AI Studio Bootstrap/python'
    $env:UV_CACHE_DIR = Join-Path $env:LOCALAPPDATA 'Local AI Studio Bootstrap/cache'
    $arguments = @('run', '--no-config', '--no-project', '--python', '3.12.15', (Join-Path $source 'scripts/native/bootstrap.py'),
        'install', '--source', $source, '--uv', $uv, '--accept')
    if (-not (Test-Path -LiteralPath (Join-Path $source 'package-manifest.json'))) { $arguments += '--source-checkout' }
    if ($HomePath) { $arguments += @('--home', $HomePath) }
    if ($Resume) { $arguments += '--resume' }
    & $uv @arguments
    if ($LASTEXITCODE -ne 0) { throw ('Installation failed with exit code ' + $LASTEXITCODE + '. A matching incomplete installation can be resumed.') }
} finally {
    # Only this invocation's exact known temporary files; never user folders.
    foreach ($name in @($archiveName, 'uv.exe')) {
        $path = Join-Path $work $name
        if (Test-Path -LiteralPath $path -PathType Leaf) { Remove-Item -LiteralPath $path }
    }
    [IO.Directory]::Delete($work, $false)
}
