param([Parameter(Mandatory=$true)][string]$Topic,[ValidateRange(1,4)][int]$Scenes=2,[ValidateSet('fast','balanced','quality')][string]$Preset='balanced',[switch]$StillOnly,[switch]$NoMusic,[switch]$Wait)
$request=@{topic=$Topic;scenes=$Scenes;preset=$Preset;animate=(-not $StillOnly);music=(-not $NoMusic)} | ConvertTo-Json -Compress
& 'C:\AI\scripts\launch\submit-job.ps1' -Kind pipeline -InputJson $request -Wait:$Wait
