# Local WMI creates the bootstrap outside the calling app's process tree/job.
# No credentials, elevation, scheduled task, Windows service or policy change.
function Start-ProjectService {
    param(
        [Parameter(Mandatory=$true)][string]$Executable,
        [Parameter(Mandatory=$true)][string[]]$Arguments,
        [Parameter(Mandatory=$true)][string]$WorkingDirectory,
        [Parameter(Mandatory=$true)][string]$StdoutPath,
        [Parameter(Mandatory=$true)][string]$StderrPath
    )
    New-Item -ItemType Directory -Force -Path 'C:\AI\logs' | Out-Null
    $requestPath='C:\AI\logs\service-launch-'+[guid]::NewGuid().ToString('N')+'.request.json'
    $resultPath=$requestPath+'.result.json'
    $request=@{executable=$Executable;arguments=@($Arguments);working_directory=$WorkingDirectory;stdout=$StdoutPath;stderr=$StderrPath}
    [IO.File]::WriteAllText($requestPath,($request|ConvertTo-Json -Depth 8),[Text.UTF8Encoding]::new($false))
    $basePython='C:\AI\apps\python\cpython-3.12-windows-x86_64-none\python.exe'
    if(-not(Test-Path -LiteralPath $basePython)){throw 'Project-managed base Python is missing.'}
    $names=@('SystemRoot','windir','SystemDrive','ComSpec','TEMP','TMP','USERPROFILE','APPDATA','LOCALAPPDATA','HOMEDRIVE','HOMEPATH','USERNAME','USERDOMAIN','PATHEXT','PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS',
        # NVML needs the native Program Files location even with an absolute nvidia-smi path.
        'ProgramFiles','ProgramW6432','ProgramFiles(x86)','ProgramData','CommonProgramFiles','CommonProgramW6432','CommonProgramFiles(x86)',
        'UV_CACHE_DIR','UV_PYTHON_INSTALL_DIR','UV_PYTHON_BIN_DIR','PYTHONUTF8','PYTHONIOENCODING','HF_HOME','TORCH_HOME','CUDA_VISIBLE_DEVICES','OLLAMA_MODELS','OLLAMA_HOST','OLLAMA_NUM_PARALLEL','OLLAMA_MAX_LOADED_MODELS','OLLAMA_CONTEXT_LENGTH','OLLAMA_KEEP_ALIVE','OLLAMA_NO_CLOUD',
        'HF_HUB_OFFLINE','TRANSFORMERS_OFFLINE','HF_HUB_DISABLE_TELEMETRY','DO_NOT_TRACK')
    $environment=[Collections.Generic.List[string]]::new()
    foreach($name in $names){$value=[Environment]::GetEnvironmentVariable($name);if($null -ne $value){$environment.Add($name+'='+$value)}}
    $cleanPath=($env:PATH -split ';'|Where-Object {$_ -and $_ -notlike '*\codex-runtimes\*' -and $_ -notlike '*\OpenAI\Codex\*'}) -join ';'
    $environment.Add('PATH='+$cleanPath)
    $environment.Add('C_AI_INDEPENDENT_SERVICE=1')
    $startup=New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{
        ShowWindow=[uint16]0;CreateFlags=[uint32]16778240;EnvironmentVariables=$environment.ToArray()
    }
    $command='"{0}" "C:\AI\scripts\automation\service_bootstrap.py" "{1}"' -f $basePython,$requestPath
    $created=Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
        CommandLine=$command;CurrentDirectory='C:\AI';ProcessStartupInformation=$startup
    }
    if($created.ReturnValue -ne 0){throw "Independent service launch failed (Windows code $($created.ReturnValue))."}
    for($attempt=0;$attempt -lt 80;$attempt++){
        if(Test-Path -LiteralPath $resultPath){
            $result=Get-Content -LiteralPath $resultPath -Raw|ConvertFrom-Json
            if($result.error){throw $result.error}
            if($result.bootstrap_in_job -ne $false){throw 'Independent bootstrap was not verified.'}
            return [Diagnostics.Process]::GetProcessById($result.pid)
        }
        Start-Sleep -Milliseconds 250
    }
    throw 'Independent bootstrap did not return a result; inspect service-launch logs.'
}
