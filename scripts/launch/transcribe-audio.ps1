param(
    [Parameter(Mandatory=$true)][string]$AudioPath,
    [ValidateSet('auto','en','ru','kk')][string]$Language='auto',
    [ValidateSet('cuda','cpu')][string]$Device='cuda',
    [ValidateSet('small','turbo')][string]$Model='turbo',
    [switch]$TranslateToEnglish
)
$ErrorActionPreference='Stop'
if ($Device -eq 'cpu' -and -not $PSBoundParameters.ContainsKey('Model')) { $Model='small' }
if ($TranslateToEnglish) {
    if (-not $PSBoundParameters.ContainsKey('Model')) { $Model='small' }
    if ($Model -eq 'turbo') { throw 'Turbo is not trained for translation; use -Model small.' }
}
. 'C:\AI\scripts\setup\project-env.ps1'
$resolved=(Resolve-Path -LiteralPath $AudioPath).Path
if (-not ($resolved.StartsWith('C:\AI\inputs\',[StringComparison]::OrdinalIgnoreCase) -or $resolved.StartsWith('C:\AI\outputs\',[StringComparison]::OrdinalIgnoreCase))) { throw 'Copy audio into project inputs or outputs first; no personal folder scanning.' }
$case=@{input=$resolved;task=$(if ($TranslateToEnglish) {'translate'} else {'transcribe'})}
if ($Language -ne 'auto') { $case.language=$Language }
$stamp=Get-Date -Format 'yyyyMMdd-HHmmss-fffffff'
$requestPath="C:\AI\logs\asr-request-$stamp.json"
@{model=$Model;device=$Device;compute_type=$(if ($Device -eq 'cuda') {'int8_float16'} else {'int8'});cases=@($case)} | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $requestPath -Encoding UTF8
$raw=& 'C:\AI\environments\whisper\Scripts\python.exe' 'C:\AI\scripts\automation\speech_job.py' asr $requestPath
if ($LASTEXITCODE) { throw 'Local transcription failed; inspect latest asr log and raw speech receipt.' }
$result=$raw | ConvertFrom-Json
$result.worker.cases | Select-Object text,language,task,audio_seconds,seconds,rtf
Write-Output "Saved: $($result.worker.transcript_path)"
