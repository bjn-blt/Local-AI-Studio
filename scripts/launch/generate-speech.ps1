param(
    [Parameter(Mandatory=$true)][ValidateLength(1,1500)][string]$Text,
    [ValidatePattern('^[a-z]{2}_[a-z]+$')][string]$Voice='af_heart',
    [ValidateSet('en-us','en-gb')][string]$Language='en-us',
    [ValidateRange(0.5,2)][double]$Speed=1.0,
    [ValidateSet('cuda','cpu')][string]$Device='cuda'
)
$ErrorActionPreference='Stop'
. 'C:\AI\scripts\setup\project-env.ps1'
$stamp=Get-Date -Format 'yyyyMMdd-HHmmss-fffffff'
$requestPath="C:\AI\logs\tts-request-$stamp.json"
@{device=$Device;cases=@(@{text=$Text;voice=$Voice;lang=$Language;speed=$Speed})} | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $requestPath -Encoding UTF8
$raw=& 'C:\AI\environments\tts\Scripts\python.exe' 'C:\AI\scripts\automation\speech_job.py' tts $requestPath
if ($LASTEXITCODE) { throw 'Local speech generation failed; inspect latest tts log and raw speech receipt.' }
$result=$raw | ConvertFrom-Json
$result.worker.cases | Select-Object output,audio_seconds,seconds,rtf,sample_rate
