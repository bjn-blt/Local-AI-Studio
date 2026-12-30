param([switch]$OpenBrowser)
$ErrorActionPreference='Stop'
& 'C:\AI\scripts\launch\start-dashboard.ps1' | Out-Null
Write-Output 'Local AI Studio is ready: http://127.0.0.1:8002'
Write-Output 'Studio runs independently. You can close this window.'
if($OpenBrowser){Start-Process -FilePath 'http://127.0.0.1:8002'}
