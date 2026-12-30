param([Parameter(Mandatory=$true)][ValidateSet('text','image','video','tts','asr','music','3d','upscale','recolor','mesh_cleanup','pipeline','search','decision','ncm','service')][string]$Kind,[Parameter(Mandatory=$true)][string]$InputJson,[switch]$Wait)
$ErrorActionPreference='Stop'
& 'C:\AI\scripts\launch\start-dashboard.ps1' | Out-Null
$payload=@{kind=$Kind;input=($InputJson | ConvertFrom-Json)} | ConvertTo-Json -Depth 15 -Compress
$job=Invoke-RestMethod 'http://127.0.0.1:8002/jobs' -Method Post -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($payload)) -TimeoutSec 10
if(-not $Wait) { $job;return }
do {
    Start-Sleep -Seconds 2
    $status=Invoke-RestMethod "http://127.0.0.1:8002/jobs/$($job.id)" -TimeoutSec 10
    if($status.progress) { Write-Progress -Activity $Kind -Status "$($status.status): $($status.progress.stage) $($status.progress.detail)" }
} while($status.status -in @('queued','running','cancelling'))
Write-Progress -Activity $Kind -Completed
if($status.status -ne 'completed') { throw "Job $($status.id) $($status.status): $($status.error)" }
$status.result
