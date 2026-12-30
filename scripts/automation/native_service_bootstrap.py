"""Standard-library-only WMI bootstrap; must run in the base Python runtime."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


def in_job():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.IsProcessInJob.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
    value = ctypes.c_int()
    if not kernel.IsProcessInJob(kernel.GetCurrentProcess(), None, ctypes.byref(value)):
        raise ctypes.WinError(ctypes.get_last_error())
    return bool(value.value)


def validate(request, root):
    """No arbitrary executable, script, environment, working directory or log."""
    service, argv = request.get('service'), request.get('argv')
    if service not in ('dashboard', 'speech', 'comfyui', 'llm', 'n8n-owned') or not isinstance(argv, list) or not argv:
        raise ValueError('Unsupported native service request')
    if any(not isinstance(arg, str) or '\x00' in arg for arg in argv):
        raise ValueError('Invalid service argument')
    executable = Path(argv[0]).resolve(strict=True)
    python = lambda env: (root/'environments'/env/'Scripts/python.exe').resolve()
    if service in ('dashboard', 'speech'):
        environments = ('studio', 'whisper') if service == 'dashboard' else ('tts',)
        main = root/'scripts/automation'/('queue_server.py' if service == 'dashboard' else 'speech_server.py')
        if executable not in [python(env) for env in environments] or argv[1:] != [str(main)]:
            raise ValueError('Unsupported native Python service')
    elif service == 'comfyui':
        if executable != python('comfyui') or len(argv)<2 or argv[1] != str(root/'apps/comfyui/main.py'):
            raise ValueError('Unsupported ComfyUI executable')
        singles = {'--offline', '--disable-all-custom-nodes', '--disable-assets', '--disable-auto-launch',
                   '--disable-pinned-memory', '--cache-none', '--bf16-vae', '--fp32-vae', '--bf16-text-enc', '--cpu'}
        pairs = {'--listen': '127.0.0.1', '--port': '8188', '--base-directory': str(root/'state/comfyui'),
                 '--models-directory': str(root/'models/image'), '--input-directory': str(root/'cache/engine-inputs/images'),
                 '--temp-directory': str(root/'cache/comfyui'), '--user-directory': str(root/'state/comfyui/user'),
                 '--reserve-vram': '0.7', '--cuda-device': '0',
                 '--extra-model-paths-config': str(root/'state/comfyui/extra-model-paths.yaml')}
        cursor, seen = 2, set()
        while cursor<len(argv):
            flag=argv[cursor]
            if flag in seen:raise ValueError('Duplicate ComfyUI flag')
            seen.add(flag)
            if flag in singles:cursor+=1;continue
            if flag == '--cache-ram' and argv[cursor+1:cursor+3] == ['3','3']:cursor+=3;continue
            if flag == '--output-directory' and cursor+1<len(argv) and argv[cursor+1] in (str(root/'outputs'),str(root/'outputs/images')):cursor+=2;continue
            if flag in pairs and cursor+1<len(argv) and argv[cursor+1]==pairs[flag]:cursor+=2;continue
            raise ValueError('Unsupported ComfyUI argument')
        if not {'--listen','--port','--offline','--disable-all-custom-nodes'}.issubset(seen):
            raise ValueError('Missing ComfyUI safety flags')
    elif service == 'llm':
        configuration = root/'configs/native-runtime.json'
        configured = json.loads(configuration.read_text(encoding='utf-8')).get('executables',{}).get('ollama') if configuration.is_file() else None
        expected = Path(configured).resolve() if configured else (root/'apps/ollama/ollama.exe').resolve()
        if executable != expected or argv[1:] != ['serve']:raise ValueError('Unsupported Ollama command')
    else:
        runtime=json.loads((root/'configs/n8n-runtime.json').read_text(encoding='utf-8'))
        if executable != Path(runtime['node']).resolve() or argv[1:] != [str(root/'scripts/automation/n8n-owned.cjs')]:
            raise ValueError('Unsupported owned n8n command')
    expected_cwd=root/'apps/comfyui' if service=='comfyui' else root
    if Path(request['cwd']).resolve()!=expected_cwd:raise ValueError('Unsupported working directory')
    for field in ('stdout','stderr'):
        file=Path(request[field])
        if file.resolve()!=file or file.parent!=root/'logs':raise ValueError('Logs must be owned files')
    return argv,expected_cwd


def main():
    if os.name!='nt' or in_job():raise RuntimeError('Independent bootstrap remains inside a Windows job')
    path=Path(sys.argv[1]).resolve(strict=True)
    root=Path(__file__).resolve().parents[2]
    if path.parent!=root/'logs' or not path.name.startswith('native-launch-'):
        raise ValueError('Bootstrap request is not an owned file')
    result=Path(str(path)+'.result.json')
    try:
        request=json.loads(path.read_text(encoding='utf-8'))
        if Path(request['root']).resolve()!=root:raise ValueError('Bootstrap root changed')
        argv,cwd=validate(request,root)
        with Path(request['stdout']).open('ab') as out,Path(request['stderr']).open('ab') as err:
            child=subprocess.Popen(argv,cwd=cwd,stdin=subprocess.DEVNULL,stdout=out,stderr=err,close_fds=True,
                                   creationflags=subprocess.CREATE_NO_WINDOW|subprocess.CREATE_NEW_PROCESS_GROUP)
        value={'pid':child.pid,'bootstrap_in_job':False}
    except Exception as error:value={'error':str(error),'bootstrap_in_job':False}
    temporary=result.with_name(result.name+'.'+str(os.getpid())+'.tmp')
    temporary.write_text(json.dumps(value),encoding='utf-8');temporary.replace(result)
    if 'error' in value:sys.exit(1)


if __name__=='__main__':main()
