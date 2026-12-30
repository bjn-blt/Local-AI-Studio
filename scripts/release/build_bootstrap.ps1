[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$OutputDirectory)
$ErrorActionPreference='Stop'
$compiler=Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if(-not (Test-Path -LiteralPath $compiler)) { throw 'The existing .NET Framework compiler is unavailable; no compiler is downloaded or installed.' }
$output=[IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Force -Path $output | Out-Null
$binary=Join-Path $output 'Local-AI-Studio-Setup.exe'
if(Test-Path -LiteralPath $binary) { throw 'Refusing to overwrite an existing setup executable.' }
$source=Join-Path $PSScriptRoot 'SetupBootstrap.cs'
$icon=Join-Path $PSScriptRoot '..\control-panel\favicon.ico'
$references=@('System.IO.Compression.dll','System.IO.Compression.FileSystem.dll','System.Web.Extensions.dll')
$outputArgument='/out:'+$binary
$iconArgument='/win32icon:'+$icon
$arguments=@('/nologo','/target:exe','/platform:x64','/optimize+',$outputArgument,$iconArgument)
foreach($reference in $references) { $arguments += '/reference:'+(Join-Path ([IO.Path]::GetDirectoryName($compiler)) $reference) }
& $compiler @arguments $source
if($LASTEXITCODE) { throw 'Setup compilation failed.' }
Get-FileHash -LiteralPath $binary -Algorithm SHA256 | Select-Object Path,Hash
