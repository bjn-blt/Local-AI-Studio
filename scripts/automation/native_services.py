"""Owned native service controls for Windows, macOS and Linux.

Only fixed Studio service commands can be launched. No daemon registration,
elevation, arbitrary shell command, external n8n profile or global settings.
Windows bootstrap goes through WMI and verifies it escaped the caller's job;
POSIX children get their own session and closed standard input.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
import uuid

import psutil

from atomic_json import save_json

ROOT = Path(os.environ.get('LOCAL_AI_STUDIO_HOME') or Path(__file__).resolve().parents[2]).resolve()
SERVICES = {
    'dashboard': ('queue', 8002, '/health'),
    'llm': ('ollama', 11434, '/api/version'),
    'comfyui': ('comfyui', 8188, '/system_stats'),
    'speech': ('speech', 8001, '/health'),
    'n8n-owned': ('n8n-owned', 5680, '/healthz'),
}
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        return None


HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _root(root=None):
    return Path(root or ROOT).resolve(strict=True)


def _state(root, service):
    return root / 'logs' / (SERVICES[service][0] + '-process.json')


def _safe_directory(root, suffix):
    target = root / suffix
    if target.resolve() != target:
        raise RuntimeError('Service state directory must not be redirected')
    target.mkdir(parents=True, exist_ok=True)
    if target.resolve() != target or target.is_symlink():
        raise RuntimeError('Service state directory must not be redirected')
    return target


@contextlib.contextmanager
def _service_guard(root, service):
    directory = _safe_directory(_root(root), 'state/service-locks')
    path = directory/(service+'.lock')
    if path.is_symlink():raise RuntimeError('Service lock must not be redirected')
    with path.open('a+b') as stream:
        if os.name == 'nt':
            import msvcrt
            stream.seek(0, 2)
            if not stream.tell():stream.write(b'0');stream.flush()
            stream.seek(0)
            try:msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:raise RuntimeError('Another control action is in progress for this service') from None
            try:yield
            finally:stream.seek(0);msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            try:fcntl.flock(stream.fileno(), fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise RuntimeError('Another control action is in progress for this service') from None
            try:yield
            finally:fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _runtime(root):
    path = root / 'configs/native-runtime.json'
    if not path.exists():
        return {}
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    if value.get('schema') != 1 or not isinstance(value.get('executables', {}), dict):
        raise ValueError('Invalid native runtime configuration')
    return value


def python_executable(root, name):
    names = ('studio', 'whisper') if name == 'studio' else (name,)
    for environment in names:
        path = root / 'environments' / environment / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        if path.is_file():
            return path
    raise RuntimeError(f'The {name} Python environment is not installed; run the native setup command')


def environment(root):
    names = ('SystemRoot', 'windir', 'SystemDrive', 'ComSpec', 'TEMP', 'TMP', 'USERPROFILE',
             'APPDATA', 'LOCALAPPDATA', 'HOMEDRIVE', 'HOMEPATH', 'USERNAME', 'USERDOMAIN',
             'PATH', 'PATHEXT', 'PROCESSOR_ARCHITECTURE', 'NUMBER_OF_PROCESSORS', 'HOME',
             'USER', 'LOGNAME', 'LANG', 'LC_ALL', 'TMPDIR', 'DISPLAY', 'WAYLAND_DISPLAY',
             'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS', 'ProgramFiles', 'ProgramW6432',
             'ProgramFiles(x86)', 'ProgramData', 'CommonProgramFiles', 'CommonProgramW6432',
             'CommonProgramFiles(x86)', 'SSL_CERT_FILE', 'SSL_CERT_DIR')
    clean = {name: os.environ[name] for name in names if name in os.environ}
    clean.update(LOCAL_AI_STUDIO_HOME=str(root), PYTHONUTF8='1', PYTHONIOENCODING='utf-8',
                 HF_HOME=str(root/'cache/huggingface'), TORCH_HOME=str(root/'cache/torch'),
                 OLLAMA_MODELS=str(root/'models/llm'), OLLAMA_HOST='127.0.0.1:11434',
                 OLLAMA_NUM_PARALLEL='1', OLLAMA_MAX_LOADED_MODELS='1',
                 OLLAMA_CONTEXT_LENGTH='2048', OLLAMA_KEEP_ALIVE='2m', OLLAMA_NO_CLOUD='1',
                 HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1', HF_HUB_DISABLE_TELEMETRY='1',
                 DO_NOT_TRACK='1', NO_PROXY='127.0.0.1,localhost', C_AI_INDEPENDENT_SERVICE='1')
    return clean


def _executable(root, name):
    configured = _runtime(root).get('executables', {}).get(name)
    candidate = Path(configured) if configured else root / 'apps' / name / (name + ('.exe' if os.name == 'nt' else ''))
    if not candidate.is_file():
        raise RuntimeError(f'{name} is not enrolled. Run native setup to select the existing runtime')
    return candidate.resolve(strict=True)


def _torch_backend(root):
    requested = _runtime(root).get('backend', 'auto')
    if requested not in ('auto', 'cuda', 'mps', 'cpu'):
        raise ValueError('Unsupported compute backend')
    probe = ('import json,torch;print(json.dumps({"cuda":torch.cuda.is_available(),'
             '"mps":bool(getattr(torch.backends,"mps",None) and torch.backends.mps.is_available())}))')
    result = subprocess.run([str(python_executable(root, 'comfyui')), '-c', probe],
                            env=environment(root), capture_output=True, text=True, timeout=30, check=True)
    devices = json.loads(result.stdout.strip().splitlines()[-1])
    chosen = ('cuda' if devices.get('cuda') else 'mps' if devices.get('mps') else 'cpu') if requested == 'auto' else requested
    if chosen != 'cpu' and not devices.get(chosen):
        raise RuntimeError(f'The selected {chosen.upper()} backend is unavailable; repair the runtime or explicitly select CPU')
    return chosen


def _advanced_model_paths(root):
    """Write only owned native state; never rewrite legacy configuration."""
    directory=_safe_directory(root,'state/comfyui')
    target=directory/'extra-model-paths.yaml'
    if target.is_symlink() or target.resolve()!=target:
        raise RuntimeError('ComfyUI model path state must not be redirected')
    # JSON is a strict subset of YAML accepted by ComfyUI's path loader.
    save_json(target,{
        'local_video':{'base_path':str(root/'models/video'),'checkpoints':'checkpoints','text_encoders':'text_encoders'},
        'local_music':{'base_path':str(root/'models/music'),'diffusion_models':'diffusion_models','text_encoders':'text_encoders','vae':'vae'},
        'local_3d':{'base_path':str(root/'models/3d'),'checkpoints':'checkpoints'},
    })
    return target


def command(root, service, options=None):
    """Build a fixed command; no request-supplied executable or flags."""
    if service not in SERVICES:
        raise ValueError('Unknown Studio service')
    options = options or {}
    if set(options) - {'preset', 'bf16_text_encoder'}:
        raise ValueError('Unknown service option')
    if service == 'dashboard':
        return [str(python_executable(root, 'studio')), str(root/'scripts/automation/queue_server.py')], root
    if service == 'speech':
        return [str(python_executable(root, 'tts')), str(root/'scripts/automation/speech_server.py')], root
    if service == 'llm':
        return [str(_executable(root, 'ollama')), 'serve'], root
    if service == 'n8n-owned':
        from n8n_integration import verify_runtime
        runtime = verify_runtime(root=root)
        return [runtime['node'], str(root/'scripts/automation/n8n-owned.cjs')], root
    preset = options.get('preset', 'image')
    if preset not in ('image', 'advanced') or type(options.get('bf16_text_encoder', False)) is not bool:
        raise ValueError('Invalid ComfyUI preset')
    backend = _torch_backend(root)
    main = root/'apps/comfyui/main.py'
    if not main.is_file():
        raise RuntimeError('ComfyUI source is not installed')
    directories = ('state/comfyui/user', 'models/image', 'outputs/images', 'cache/engine-inputs/images', 'cache/comfyui')
    for suffix in directories:
        _safe_directory(root, suffix)
    args = [str(python_executable(root, 'comfyui')), str(main), '--listen', '127.0.0.1', '--port', '8188',
            '--base-directory', str(root/'state/comfyui'), '--models-directory', str(root/'models/image'),
            '--output-directory', str(root/'outputs' if preset == 'advanced' else root/'outputs/images'),
            '--input-directory', str(root/'cache/engine-inputs/images'), '--temp-directory', str(root/'cache/comfyui'),
            '--user-directory', str(root/'state/comfyui/user'), '--offline', '--disable-all-custom-nodes',
            '--disable-assets', '--disable-auto-launch', '--disable-pinned-memory', '--reserve-vram', '0.7']
    if backend == 'cuda':
        args += ['--cuda-device', '0']
    elif backend == 'cpu':
        args += ['--cpu']
    # Native ComfyUI selects MPS itself. Never pass CUDA flags on Apple Silicon.
    args += (['--cache-none', '--bf16-vae' if backend == 'cuda' else '--fp32-vae', '--extra-model-paths-config', str(_advanced_model_paths(root))]
             if preset == 'advanced' else ['--cache-ram', '3', '3', '--fp32-vae'])
    if options.get('bf16_text_encoder'):
        if backend != 'cuda':
            raise RuntimeError('This BF16 music preset requires a compatible CUDA runtime')
        args += ['--bf16-text-enc']
    return args, root/'apps/comfyui'


def _json(url, body=None, timeout=3, headers=None):
    request = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode('utf-8'),
                                     headers={'Content-Type': 'application/json', **(headers or {})})
    with HTTP.open(request, timeout=timeout) as response:
        raw = response.read(1024*1024+1)
        if len(raw) > 1024*1024:
            raise RuntimeError('Local service reply exceeded its limit')
        return json.loads(raw) if raw else {}


def recorded_process(root, service):
    path = _state(root, service)
    if not path.exists():
        return None, None
    record = json.loads(path.read_text(encoding='utf-8-sig'))
    try:
        process = psutil.Process(record['pid'])
        expected = record.get('create_time')
        if expected is None:
            expected = datetime.fromisoformat(record['started'].replace('Z', '+00:00')).timestamp()
        if (Path(process.exe()).resolve() != Path(record['executable']).resolve()
                or abs(process.create_time() - expected) > .1):
            raise RuntimeError('Recorded service identity changed; no process was stopped')
        return process, record
    except psutil.NoSuchProcess:
        return None, record


def _port_available(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as stream:
        if os.name == 'nt':
            stream.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            stream.bind(('127.0.0.1', port))
        except OSError:
            return False
    return True


def _verified_listener(process, port, expected=None):
    candidates = [process, *process.children(recursive=True)]
    for candidate in candidates:
        try:
            try:
                addresses = [c.laddr.ip for c in candidate.net_connections(kind='inet')
                             if c.status == psutil.CONN_LISTEN and c.laddr.port == port]
            except psutil.AccessDenied:
                # macOS restricts psutil's socket table even for same-user
                # processes. Native lsof can inspect this owned PID without
                # root and without scanning other users' process details.
                lsof = Path('/usr/sbin/lsof')
                if sys.platform != 'darwin' or not lsof.is_file():raise
                reply = subprocess.run([str(lsof), '-nP', '-a', '-p', str(candidate.pid),
                                        '-iTCP:'+str(port), '-sTCP:LISTEN', '-Fn'],
                                       capture_output=True, text=True, timeout=3)
                if reply.returncode not in (0, 1):raise RuntimeError('Owned socket identity could not be verified')
                addresses = [line[1:].rsplit(':', 1)[0] for line in reply.stdout.splitlines() if line.startswith('n')]
            if not addresses:
                continue
            if any(address != '127.0.0.1' for address in addresses):
                raise RuntimeError('Service attempted a non-loopback listener')
            if expected and expected not in candidate.cmdline():
                raise RuntimeError('Service listener command changed')
            return candidate
        except psutil.NoSuchProcess:
            continue
    return None


def _spawn_posix(argv, cwd, env, stdout, stderr):
    with stdout.open('ab') as out, stderr.open('ab') as err:
        return subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                stdout=out, stderr=err, close_fds=True, start_new_session=True)


def _spawn_windows(root, service, options, stdout, stderr):
    logs = _safe_directory(root, 'logs')
    request = logs / ('native-launch-' + uuid.uuid4().hex + '.json')
    argv,cwd=command(root,service,options)
    save_json(request, {'root': str(root), 'service': service, 'argv':argv, 'cwd':str(cwd),
                        'stdout': str(stdout), 'stderr': str(stderr)})
    result_path = Path(str(request)+'.result.json')
    base = Path(getattr(sys, '_base_executable', sys.executable)).resolve(strict=True)
    line = subprocess.list2cmdline([str(base), str(root/'scripts/automation/native_service_bootstrap.py'), str(request)])
    payload = base64.b64encode(json.dumps({'command': line, 'root': str(root), 'env': environment(root)}).encode()).decode()
    script = ("$ErrorActionPreference='Stop';$r=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('"+payload+"'))|ConvertFrom-Json;"
              "$e=@();$r.env.PSObject.Properties|ForEach-Object{$e+=($_.Name+'='+[string]$_.Value)};"
              "$s=New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ShowWindow=[uint16]0;CreateFlags=[uint32]16778240;EnvironmentVariables=$e};"
              "$c=Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine=$r.command;CurrentDirectory=$r.root;ProcessStartupInformation=$s};"
              "if($c.ReturnValue -ne 0){throw ('WMI launch failed: '+$c.ReturnValue)}")
    powershell = Path(os.environ.get('SystemRoot', r'C:\Windows'))/'System32/WindowsPowerShell/v1.0/powershell.exe'
    subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-EncodedCommand',
                    base64.b64encode(script.encode('utf-16-le')).decode()], check=True, capture_output=True, timeout=20,
                   creationflags=subprocess.CREATE_NO_WINDOW)
    deadline = time.monotonic()+25
    while time.monotonic() < deadline:
        if result_path.is_file():
            value = json.loads(result_path.read_text(encoding='utf-8'))
            if value.get('error') or value.get('bootstrap_in_job') is not False:
                raise RuntimeError(value.get('error') or 'Independent Windows launch could not be verified')
            return psutil.Process(value['pid'])
        time.sleep(.1)
    raise RuntimeError('Independent Windows bootstrap did not return; inspect the owned service logs')


def status(service, *, root=None):
    root = _root(root)
    if service not in SERVICES:
        raise ValueError('Unknown Studio service')
    process, record = recorded_process(root, service)
    if not process:
        return {'service': service, 'running': False, 'ready': False}
    port, endpoint = SERVICES[service][1:]
    listener = _verified_listener(process, port)
    ready = False
    if listener:
        _json(f'http://127.0.0.1:{port}{endpoint}')
        ready = True
    return {'service': service, 'running': True, 'ready': ready, 'launch_mode': record.get('launch_mode')}


def _start(service, *, root=None, options=None):
    root = _root(root)
    if service not in SERVICES:
        raise ValueError('Unknown Studio service')
    options = options or {}
    _safe_directory(root, 'logs')
    process, record = recorded_process(root, service)
    if process:
        if service == 'comfyui' and record.get('options') != options:
            raise RuntimeError('ComfyUI uses a different preset; stop the idle owned service before switching')
        return status(service, root=root)
    ports = [5680, 5681, 5682] if service == 'n8n-owned' else [SERVICES[service][1]]
    if any(not _port_available(port) for port in ports):
        raise RuntimeError('A service port is occupied by an unrecorded process; it was not changed')
    if service in ('comfyui', 'n8n-owned'):
        if psutil.virtual_memory().available < 2*1024**3:
            raise RuntimeError('Free at least 2 GiB RAM before starting this runtime')
        if shutil.disk_usage(root).free < 75*1024**3:
            raise RuntimeError('Keep at least 75 GiB SSD space free')
    if service == 'comfyui':
        hook = root/'scripts/setup/install-memory-recovery.py'
        subprocess.run([str(python_executable(root, 'comfyui')), str(hook)], cwd=root,
                       env=environment(root), capture_output=True, text=True, timeout=30, check=True)
    argv, cwd = command(root, service, options)
    stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:8]
    stdout, stderr = [root/'logs'/f'{SERVICES[service][0]}-{stamp}.{stream}.log' for stream in ('stdout', 'stderr')]
    child = (_spawn_windows(root, service, options, stdout, stderr) if os.name == 'nt'
             else _spawn_posix(argv, cwd, environment(root), stdout, stderr))
    launcher = psutil.Process(child.pid)
    # Record immediately, retaining safe stop/diagnosis if readiness times out.
    record = {'pid': launcher.pid, 'executable': launcher.exe(), 'create_time': launcher.create_time(),
              'started': datetime.fromtimestamp(launcher.create_time(), timezone.utc).isoformat(),
              'main': argv[1], 'arguments': argv[1:], 'options': options,
              'preset': options.get('preset', 'image'), 'memory_recovery_revision': 1,
              'launch_mode': 'wmi-independent-v2' if os.name == 'nt' else 'posix-session-v1'}
    save_json(_state(root, service), record)
    deadline = time.monotonic()+(90 if service in ('comfyui', 'n8n-owned') else 30)
    while time.monotonic() < deadline:
        if not launcher.is_running() or launcher.status() == psutil.STATUS_ZOMBIE:
            raise RuntimeError('Owned service exited; inspect its log before trying again')
        listener = _verified_listener(launcher, SERVICES[service][1], argv[1])
        if listener:
            record.update(pid=listener.pid, executable=listener.exe(), create_time=listener.create_time(),
                          started=datetime.fromtimestamp(listener.create_time(), timezone.utc).isoformat())
            save_json(_state(root, service), record)
            try:
                return status(service, root=root)
            except (OSError, ValueError):
                pass
        time.sleep(.25)
    raise RuntimeError('Owned service did not become ready; its recorded process was retained for diagnosis')


def _queue_idle(root):
    if not _port_available(8002):
        process, _ = recorded_process(root, 'dashboard')
        if not process or not _verified_listener(process, 8002):
            raise RuntimeError('The Studio coordinator is not verified; no engine was stopped')
        value = _json('http://127.0.0.1:8002/health')
        if value.get('active_job'):
            raise RuntimeError('Wait for the active Studio job before stopping an engine')


def _stop(service, *, root=None):
    root = _root(root)
    process, record = recorded_process(root, service)
    if not process:
        return {'service': service, 'running': False, 'stopped': True}
    if not _verified_listener(process, SERVICES[service][1]):
        raise RuntimeError('Service listener identity is not ready; no process was stopped')
    _queue_idle(root)
    if service == 'dashboard':
        _json('http://127.0.0.1:8002/shutdown', {})
    elif service == 'n8n-owned':
        from n8n_integration import owned_status
        value = owned_status(root=root)
        if not value.get('control_ready') or value.get('active_executions') != 0:
            raise RuntimeError('Wait for verified idle owned n8n before stopping it')
        control = json.loads((root/'state/n8n-owned/control.json').read_text(encoding='utf-8'))
        if control.get('pid') != process.pid or control.get('port') != 5682 or not _verified_listener(process, 5682):
            raise RuntimeError('Owned n8n control identity changed')
        _json('http://127.0.0.1:5682/shutdown', {}, headers={'Authorization': 'Bearer '+control['token']})
    else:
        if service == 'comfyui':
            queue = _json('http://127.0.0.1:8188/queue')
            if queue.get('queue_running') or queue.get('queue_pending'):
                raise RuntimeError('ComfyUI has running or queued work; it was not stopped')
            _json('http://127.0.0.1:8188/free', {'unload_models': True, 'free_memory': True})
        if service == 'llm':
            for model in _json('http://127.0.0.1:11434/api/ps').get('models', []):
                _json('http://127.0.0.1:11434/api/generate', {'model': model['name'], 'keep_alive': 0}, timeout=30)
        process.terminate()
    try:
        process.wait(timeout=40 if service == 'n8n-owned' else 15)
    except psutil.TimeoutExpired:
        raise RuntimeError('Service has not stopped; it was not forcibly killed') from None
    return {'service': service, 'stopped': True, 'running': False}


def start(service, *, root=None, options=None):
    if service not in SERVICES:raise ValueError('Unknown Studio service')
    with _service_guard(root, service):
        if service in ('llm', 'comfyui', 'speech'):
            from platform_runtime import gpu_lock
            with gpu_lock(root=root):
                return _start(service, root=root, options=options)
        return _start(service, root=root, options=options)


def stop(service, *, root=None):
    if service not in SERVICES:
        raise ValueError('Unknown Studio service')
    with _service_guard(root, service):
        if service in ('llm', 'comfyui', 'speech'):
            from platform_runtime import gpu_lock
            with gpu_lock(root=root):
                return _stop(service, root=root)
        return _stop(service, root=root)


def control(script_name, args=(), *, root=None, logdir=None):
    """Compatibility adapter used by platform_runtime.run_control."""
    mapping = {'dashboard': 'dashboard', 'llm': 'llm', 'images': 'comfyui', 'comfyui': 'comfyui',
               'video': 'comfyui', 'music': 'comfyui', 'speech': 'speech', 'n8n-owned': 'n8n-owned'}
    root = _root(root)
    name = Path(script_name).name.removesuffix('.ps1')
    action, _, suffix = name.partition('-')
    if action not in ('start', 'stop', 'status') or suffix not in mapping:
        raise ValueError('Unsupported native service control')
    if os.name == 'nt' and root == Path(r'C:\AI') and not (root/'configs/native-runtime.json').exists() and (root/'apps/powershell/pwsh.exe').is_file():
        # Preserve the already validated workstation launchers. New installations
        # at per-user paths use the native controller below.
        legacy = root/'scripts/launch'/(name+'.ps1')
        if legacy.is_file():
            result = subprocess.run([str(root/'apps/powershell/pwsh.exe'), '-NoProfile', '-NonInteractive',
                                     '-File', str(legacy), *args], cwd=root, capture_output=True,
                                    text=True, encoding='utf-8', timeout=240,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            _control_log(logdir or root/'logs/queue',name,result.stdout+result.stderr)
            if result.returncode:
                raise RuntimeError('Owned service control failed; inspect the project service logs')
            return result
    if args:
        raise ValueError('Native service controls do not accept arbitrary flags')
    service = mapping[suffix]
    options = {'preset': 'advanced', 'bf16_text_encoder': suffix == 'music'} if suffix in ('video', 'music') else {}
    value = start(service, root=root, options=options) if action == 'start' else globals()[action](service, root=root)
    result = subprocess.CompletedProcess([script_name], 0, json.dumps(value, ensure_ascii=False), '')
    _control_log(logdir or root/'logs/queue',name,result.stdout)
    return result


def _control_log(logdir,name,text):
    directory=Path(logdir);directory.mkdir(parents=True,exist_ok=True)
    (directory/(name+'-'+uuid.uuid4().hex+'.log')).write_text(text+'\n',encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('start', 'stop', 'status'))
    parser.add_argument('service', nargs='?', default='dashboard', choices=(*SERVICES, 'all'))
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--open', action='store_true', help='Open Studio in the default browser after it is ready')
    args = parser.parse_args()
    selected = (['dashboard'] if args.action == 'start' else list(SERVICES)) if args.service == 'all' else [args.service]
    # Start only the small coordinator; inference runtimes start on demand.
    values = [globals()[args.action](service, root=args.root) for service in selected]
    print(json.dumps(values, indent=2, ensure_ascii=False))
    if args.open and args.action == 'start':
        import webbrowser
        webbrowser.open('http://127.0.0.1:8002')


if __name__ == '__main__':
    main()
