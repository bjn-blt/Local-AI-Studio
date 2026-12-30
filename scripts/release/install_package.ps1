[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string]$PackagePath,
    [string]$Target='C:\AI',
    [switch]$AcceptLicenses,
    [switch]$Interactive,
    [switch]$ShowLicenses,
    [switch]$VerifyOnly,
    [switch]$ExtractOnly
)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem

function Assert-RelativePackagePath([string]$Name) {
    if(-not $Name -or $Name.Contains('\') -or $Name.Contains(':') -or $Name.StartsWith('/')) { throw "Unsafe package path: $Name" }
    foreach($part in $Name.Split('/')) {
        if(-not $part -or $part -in @('.','..') -or $part.EndsWith('.') -or $part.EndsWith(' ') -or $part -match '[<>"|?*\x00-\x1f]') { throw "Unsafe package path: $Name" }
        if(($part.Split('.')[0]) -match '^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])$') { throw "Reserved Windows package path: $Name" }
    }
}
function Assert-NoReparseAncestors([string]$Path) {
    $current=[IO.Path]::GetFullPath($Path)
    while($current) {
        if(Test-Path -LiteralPath $current) {
            if((Get-Item -LiteralPath $current -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Reparse point in destination: $current" }
        }
        $parent=[IO.Directory]::GetParent($current)
        if($null -eq $parent) { break }
        $current=$parent.FullName
    }
}
function Read-EntryText($Entry,[long]$Limit) {
    if($Entry.Length -gt $Limit) { throw 'Package text metadata is too large.' }
    $stream=$Entry.Open();$reader=[IO.StreamReader]::new($stream,[Text.UTF8Encoding]::new($false,$true))
    try { return $reader.ReadToEnd() } finally { $reader.Dispose();$stream.Dispose() }
}
function Copy-VerifiedEntry($Entry,$Spec,[string]$Destination) {
    $inputStream=$Entry.Open();$hash=[Security.Cryptography.SHA256]::Create();$outputStream=$null;$crypto=$null
    try {
        if($Destination) {
            [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($Destination)) | Out-Null
            $outputStream=[IO.File]::Open($Destination,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None)
            $crypto=[Security.Cryptography.CryptoStream]::new($outputStream,$hash,[Security.Cryptography.CryptoStreamMode]::Write)
            $inputStream.CopyTo($crypto,1048576);$crypto.FlushFinalBlock()
        } else { $null=$hash.ComputeHash($inputStream) }
        $actual=([BitConverter]::ToString($hash.Hash)).Replace('-','').ToLowerInvariant()
        if($actual -ne [string]$Spec.sha256) { throw "Package hash mismatch: $($Spec.path)" }
    } finally {
        if($crypto) { $crypto.Dispose() };if($outputStream) { $outputStream.Dispose() }
        $hash.Dispose();$inputStream.Dispose()
    }
}

$archivePath=[IO.Path]::GetFullPath($PackagePath)
$destinationPath=[IO.Path]::GetFullPath($Target).TrimEnd('\')
if(-not $VerifyOnly -and -not $ShowLicenses) {
    if(-not $AcceptLicenses -and -not $Interactive) { throw 'Read docs/release-notices.md and the included license texts, then pass -AcceptLicenses for this installation, or use -Interactive. The sender cannot accept terms for a recipient.' }
    if(-not $ExtractOnly -and $destinationPath -ne 'C:\AI') { throw 'This build requires C:\AI. Use -ExtractOnly to inspect source/files elsewhere; those files will not be a runnable installation.' }
    if(Test-Path -LiteralPath $destinationPath) { throw 'Destination already exists. Nothing was changed. This installer never merges with or overwrites an existing AI workspace.' }
    Assert-NoReparseAncestors $destinationPath
}
$archive=[IO.Compression.ZipFile]::OpenRead($archivePath)
$stage=$null
try {
    if($Interactive -and -not $AcceptLicenses -and -not $VerifyOnly -and -not $ShowLicenses) {
        $noticeEntry=$archive.GetEntry('docs/release-notices.md')
        if(-not $noticeEntry) { throw 'The package license notices are missing.' }
        Write-Host (Read-EntryText $noticeEntry 1048576)
        $answer=Read-Host 'After reviewing the included terms, type ACCEPT to install, or press Enter to cancel'
        if($answer -cne 'ACCEPT') { throw 'Installation cancelled. No destination files were created.' }
        $AcceptLicenses=$true
    }
    if($ShowLicenses) {
        $notices=$archive.GetEntry('docs/release-notices.md')
        if($notices) { Write-Output (Read-EntryText $notices 1048576) }
        Write-Output 'Included license/notice files:'
        $archive.Entries | Where-Object {$_.FullName -match '(?i)(^docs/licenses/|license|copying|thirdpartynotices)'} | ForEach-Object { Write-Output ('  '+$_.FullName) }
        return
    }
    $manifestEntries=@($archive.Entries | Where-Object FullName -CEQ 'package-manifest.json')
    if($manifestEntries.Count -ne 1) { throw 'Expected exactly one package manifest.' }
    $manifestText=Read-EntryText $manifestEntries[0] 67108864
    $manifest=$manifestText | ConvertFrom-Json
    if($manifest.schema -ne 1 -or $manifest.profile -notin @('core','personal-offline') -or $manifest.install_prefix -ne 'C:\AI' -or $manifest.platform -ne 'windows-x86_64') { throw 'Unsupported package format/platform.' }
    if(-not [Environment]::Is64BitOperatingSystem) { throw '64-bit Windows is required.' }
    $expected=[Collections.Generic.Dictionary[string,object]]::new([StringComparer]::OrdinalIgnoreCase)
    [long]$totalBytes=0
    foreach($spec in @($manifest.entries)) {
        Assert-RelativePackagePath ([string]$spec.path)
        if([string]$spec.path -eq 'package-manifest.json' -or $expected.ContainsKey([string]$spec.path)) { throw 'Duplicate package manifest path.' }
        if($spec.bytes -lt 0 -or [string]$spec.sha256 -notmatch '^[a-f0-9]{64}$') { throw 'Invalid package file metadata.' }
        $expected.Add([string]$spec.path,$spec);$totalBytes += [long]$spec.bytes
    }
    if($expected.Count -ne [long]$manifest.files -or $totalBytes -ne [long]$manifest.logical_bytes) { throw 'Manifest count/size mismatch.' }
    $seen=[Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    foreach($entry in $archive.Entries) {
        Assert-RelativePackagePath $entry.FullName
        if(-not $seen.Add($entry.FullName)) { throw 'Duplicate ZIP entry.' }
        if($entry.FullName -ceq 'package-manifest.json') { continue }
        if(-not $expected.ContainsKey($entry.FullName)) { throw 'Unlisted ZIP entry.' }
        $spec=$expected[$entry.FullName]
        if($entry.FullName -cne [string]$spec.path -or $entry.Length -ne [long]$spec.bytes) { throw 'ZIP metadata differs from the manifest.' }
        if((($entry.ExternalAttributes -shr 16) -band 61440) -eq 40960) { throw 'Symbolic links are not accepted in package ZIP entries.' }
    }
    if($seen.Count -ne ($expected.Count+1)) { throw 'A manifest file is absent from the ZIP.' }
    foreach($junction in @($manifest.junctions)) {
        if($junction.path -ne 'apps/python/cpython-3.12-windows-x86_64-none' -or $junction.target -ne 'apps/python/cpython-3.12.15-windows-x86_64-none') { throw 'Unsupported package junction.' }
        if(-not $expected.ContainsKey($junction.target+'/python.exe')) { throw 'The managed base interpreter is missing.' }
    }
    if(-not $VerifyOnly) {
        $parent=[IO.Path]::GetDirectoryName($destinationPath)
        if(-not (Test-Path -LiteralPath $parent -PathType Container)) { throw 'The destination parent folder must already exist.' }
        $drive=[IO.DriveInfo]::new([IO.Path]::GetPathRoot($parent))
        if($drive.AvailableFreeSpace -lt ($totalBytes+75GB+67108864)) { throw 'Extraction would violate the 75 GiB free-disk reserve.' }
        $stage=Join-Path $parent ('.'+[IO.Path]::GetFileName($destinationPath)+'.install-'+[guid]::NewGuid().ToString('N'))
        [IO.Directory]::CreateDirectory($stage) | Out-Null
    }
    foreach($entry in $archive.Entries) {
        if($entry.FullName -ceq 'package-manifest.json') { continue }
        $path=$null
        if($stage) {
            $path=[IO.Path]::GetFullPath((Join-Path $stage $entry.FullName.Replace('/','\')))
            if(-not $path.StartsWith($stage+'\',[StringComparison]::OrdinalIgnoreCase)) { throw 'An extracted path escaped the staging folder.' }
        }
        Copy-VerifiedEntry $entry $expected[$entry.FullName] $path
    }
    if($stage) {
        [IO.File]::WriteAllText((Join-Path $stage 'package-manifest.json'),$manifestText,[Text.UTF8Encoding]::new($false))
        [IO.Directory]::Move($stage,$destinationPath);$stage=$null
        foreach($junction in @($manifest.junctions)) {
            New-Item -ItemType Junction -Path (Join-Path $destinationPath $junction.path.Replace('/','\')) -Target (Join-Path $destinationPath $junction.target.Replace('/','\')) | Out-Null
        }
    }
    [ordered]@{verified=$true;profile=$manifest.profile;files=$expected.Count;logical_bytes=$totalBytes;installed=if($VerifyOnly){$null}else{$destinationPath};source_only=($manifest.profile -eq 'core');services_started=$false} | ConvertTo-Json -Depth 5
} finally {
    $archive.Dispose()
    if($stage) { Write-Warning "Installation did not commit. Its private staging folder is retained for inspection: $stage" }
}
