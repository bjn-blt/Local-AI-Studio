"""Create a project service outside the invoking app's Windows job/tree."""
import ctypes
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(r'C:\AI')


def in_job():
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    kernel.GetCurrentProcess.restype=ctypes.c_void_p
    kernel.IsProcessInJob.argtypes=[ctypes.c_void_p,ctypes.c_void_p,ctypes.POINTER(ctypes.c_int)]
    value=ctypes.c_int()
    if not kernel.IsProcessInJob(kernel.GetCurrentProcess(),None,ctypes.byref(value)):
        raise ctypes.WinError(ctypes.get_last_error())
    return bool(value.value)


def launch(request):
    # WMI must launch the base interpreter, not the venv shim. The shim uses a
    # kill-on-close job of its own, which would otherwise capture grandchildren.
    if in_job():raise RuntimeError('Service bootstrap is still inside a Windows job; independent launch refused')
    executable=Path(request['executable']).resolve()
    arguments=request['arguments']
    pairs={
        (ROOT/'environments/whisper/Scripts/python.exe').resolve():ROOT/'scripts/automation/queue_server.py',
        (ROOT/'environments/tts/Scripts/python.exe').resolve():ROOT/'scripts/automation/speech_server.py',
        (ROOT/'environments/comfyui/Scripts/python.exe').resolve():ROOT/'apps/comfyui/main.py',
    }
    if executable==Path(os.environ.get('ProgramFiles',r'C:\Program Files'),'nodejs/node.exe').resolve():
        if arguments!=[str(ROOT/'scripts/automation/n8n-owned.cjs')]:
            raise ValueError('Unsupported owned n8n launch')
    elif executable==(ROOT/'apps/ollama/ollama.exe').resolve():
        if arguments!=['serve']:raise ValueError('Unsupported Ollama launch')
    elif executable in pairs:
        if not arguments or Path(arguments[0]).resolve()!=pairs[executable].resolve():
            raise ValueError('Unsupported project service script')
    else:raise ValueError('Unsupported service executable')
    directory=Path(request['working_directory']).resolve()
    if directory not in (ROOT.resolve(),(ROOT/'apps/comfyui').resolve()):raise ValueError('Unsupported working directory')
    files=[Path(request[key]).resolve() for key in ('stdout','stderr')]
    if any(not p.is_relative_to((ROOT/'logs').resolve()) for p in files):raise ValueError('Logs must stay under project logs')
    with files[0].open('ab') as stdout,files[1].open('ab') as stderr:
        child=subprocess.Popen([str(executable),*arguments],cwd=directory,stdin=subprocess.DEVNULL,
            stdout=stdout,stderr=stderr,close_fds=True,
            creationflags=subprocess.CREATE_NO_WINDOW|subprocess.CREATE_NEW_PROCESS_GROUP)
    return {'pid':child.pid,'bootstrap_pid':os.getpid(),'bootstrap_parent_pid':os.getppid(),
            'bootstrap_in_job':False,'bootstrap_python':sys.executable,'launch_mode':'wmi-independent-v1'}


if __name__=='__main__':
    request_path=Path(sys.argv[1]).resolve()
    if not request_path.is_relative_to((ROOT/'logs').resolve()):raise ValueError('Request must be a project log file')
    result_path=Path(str(request_path)+'.result.json')
    try:result=launch(json.loads(request_path.read_text(encoding='utf-8-sig')))
    except Exception as exc:result={'error':str(exc),'bootstrap_pid':os.getpid()}
    temporary=result_path.with_name(result_path.name+'.tmp')
    temporary.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8');temporary.replace(result_path)
    if 'error' in result:sys.exit(1)
