"""Native platform paths, interpreters and the shared cross-process job lock.

The installed source tree is also the default data root. An explicit local
launcher may set LOCAL_AI_STUDIO_HOME; HTTP requests cannot select this root.
"""
import contextlib
import ctypes
import json
import os
from pathlib import Path
import sys
import re
import threading


def installation_root():
    selected=os.environ.get('LOCAL_AI_STUDIO_HOME')
    return Path(selected).expanduser().resolve() if selected else Path(__file__).resolve().parents[2]


ROOT=installation_root()
_THREAD_LOCKS={}
_LOCKS_GUARD=threading.Lock()
_LOCAL=threading.local()


def system_name():
    # platform.system() can invoke "ver" on Windows during a queue import.
    return {'win32':'windows','darwin':'macos','linux':'linux'}.get(sys.platform,'unsupported')


def is_legacy_workstation(root=None):
    root=Path(root or ROOT).resolve()
    return system_name()=='windows' and root==Path(r'C:\AI').resolve() and not (root/'configs/native-runtime.json').is_file()


def backend_policy(root=None):
    root=Path(root or ROOT);path=root/'configs/native-runtime.json'
    if path.is_file():
        if path.stat().st_size>1024**2:raise ValueError('Native runtime configuration is too large')
        value=json.loads(path.read_text(encoding='utf-8')).get('backend','auto')
        if value not in ('auto','cuda','mps','cpu'):raise ValueError('Unsupported compute backend')
        return value
    # Preserve the original workstation's strict CUDA policy. Fresh native
    # installations select their compatible accelerator and report CPU use.
    return 'cuda' if is_legacy_workstation(root) else 'auto'


def python_executable(environment,root=None,*,system=None):
    if not isinstance(environment,str) or not re.fullmatch(r'[a-z][a-z0-9-]{0,39}',environment):
        raise ValueError('Choose a registered runtime environment')
    directory=Path(root or ROOT)/'environments'/environment
    return directory/('Scripts/python.exe' if (system or system_name())=='windows' else 'bin/python')


def worker_python(kind,root=None):
    root=Path(root or ROOT)
    environment='comfyui' if kind in ('image','video','music','3d','upscale','mesh_cleanup','pipeline') else 'tts' if kind=='tts' else 'whisper' if kind=='asr' else 'studio'
    executable=python_executable(environment,root)
    # Keep the established workstation's interpreter layout valid. Fresh native
    # installs use studio for queue/CPU/control work and explicit optional packs.
    if environment=='studio' and not executable.is_file():
        for fallback in ('comfyui','whisper'):
            candidate=python_executable(fallback,root)
            if candidate.is_file():return candidate
    return executable


def run_control(name,*arguments,root=None,logdir=None):
    from native_services import control
    return control(name,arguments,root=Path(root or ROOT),logdir=logdir)


@contextlib.contextmanager
def gpu_lock(blocking=False,root=None):
    """Same Windows mutex as legacy helpers; POSIX flock with thread reentrancy."""
    directory=Path(root or ROOT).resolve();key=str(directory)
    with _LOCKS_GUARD:thread_lock=_THREAD_LOCKS.setdefault(key,threading.RLock())
    if not thread_lock.acquire(blocking=blocking):raise RuntimeError('Another project GPU/speech job is active')
    held=getattr(_LOCAL,'held',None)
    if held is None:held={};_LOCAL.held=held
    if key in held:
        held[key]+=1
        try:yield
        finally:held[key]-=1;thread_lock.release()
        return
    handle=None;kernel=None;stream=None
    try:
        if system_name()=='windows':
            from ctypes import wintypes
            kernel=ctypes.WinDLL('kernel32',use_last_error=True)
            kernel.CreateMutexW.argtypes=[wintypes.LPVOID,wintypes.BOOL,wintypes.LPCWSTR]
            kernel.CreateMutexW.restype=wintypes.HANDLE
            kernel.WaitForSingleObject.argtypes=[wintypes.HANDLE,wintypes.DWORD]
            kernel.WaitForSingleObject.restype=wintypes.DWORD
            kernel.ReleaseMutex.argtypes=[wintypes.HANDLE];kernel.CloseHandle.argtypes=[wintypes.HANDLE]
            handle=kernel.CreateMutexW(None,False,'Local\\C_AI_GPU_JOB')
            if not handle:raise ctypes.WinError(ctypes.get_last_error())
            outcome=kernel.WaitForSingleObject(handle,0xffffffff if blocking else 0)
            if outcome not in (0,0x80):
                kernel.CloseHandle(handle);handle=None
                raise RuntimeError('Another project GPU/speech job is active')
        else:
            import fcntl
            lock_directory=directory/'state/locks'
            if lock_directory.resolve()!=lock_directory:raise ValueError('Job lock directory changed')
            lock_directory.mkdir(parents=True,exist_ok=True)
            lock_path=lock_directory/'gpu.lock'
            if lock_path.is_symlink():raise ValueError('Job lock file changed')
            stream=lock_path.open('a+b')
            try:fcntl.flock(stream.fileno(),fcntl.LOCK_EX|(0 if blocking else fcntl.LOCK_NB))
            except BlockingIOError:raise RuntimeError('Another project GPU/speech job is active') from None
        held[key]=1
        try:yield
        finally:held.pop(key,None)
    finally:
        if handle is not None:kernel.ReleaseMutex(handle);kernel.CloseHandle(handle)
        if stream is not None:
            import fcntl
            fcntl.flock(stream.fileno(),fcntl.LOCK_UN);stream.close()
        thread_lock.release()


def subprocess_options():
    return {'creationflags':getattr(__import__('subprocess'),'CREATE_NO_WINDOW',0)} if system_name()=='windows' else {}
