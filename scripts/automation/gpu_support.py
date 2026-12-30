"""GPU-first execution checks and truthful NVIDIA telemetry; no system changes."""
import csv
import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import urllib.request

from platform_runtime import ROOT,backend_policy,system_name
MIN_RAM = 2 * 1024 ** 3
MODEL_JOBS = {'text', 'image', 'video', 'music', 'tts', 'asr', 'search', '3d', 'upscale', 'pipeline', 'decision', 'ncm'}


def query_nvidia(columns, *, timeout=3):
    system_binary=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32/nvidia-smi.exe'
    executable=str(system_binary) if system_binary.is_file() else shutil.which('nvidia-smi')
    if not executable:raise FileNotFoundError('NVIDIA telemetry utility not found')
    try:
        return subprocess.check_output([executable,'--query-gpu='+columns,
            '--format=csv,nounits,noheader'],text=True,timeout=timeout,stderr=subprocess.STDOUT).strip()
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f'NVIDIA telemetry failed (exit {exc.returncode}): {(exc.output or "").strip()[:240]}') from exc


def read_gpus():
    raw=query_nvidia('index,uuid,name,memory.used,memory.total,utilization.gpu,temperature.gpu')
    def number(value):
        try: return int(value.strip())
        except ValueError: return None
    devices = []
    for row in csv.reader(raw.splitlines()):
        if len(row) != 7: raise ValueError('Unexpected NVIDIA telemetry format')
        devices.append(dict(index=number(row[0]), uuid=row[1].strip(), name=row[2].strip(),
            memory_used_mib=number(row[3]), memory_total_mib=number(row[4]),
            utilization_percent=number(row[5]), temperature_c=number(row[6])))
    return devices


def observe_job(record, devices):
    record['samples'] = record.get('samples', 0) + 1
    record['updated'] = datetime.datetime.now().astimezone().isoformat()
    for device in devices:
        key = device['uuid']
        previous = record.setdefault('devices', {}).setdefault(key, {
            'name': device['name'], 'peak_sampled_vram_mib': None,
            'peak_sampled_utilization_percent': None})
        for source, target in [('memory_used_mib', 'peak_sampled_vram_mib'),
                               ('utilization_percent', 'peak_sampled_utilization_percent')]:
            value = device.get(source)
            if value is not None: previous[target] = max(value, previous[target] or 0)
    record['scope'] = 'Whole-device samples during this job, may include other GPU applications and miss short peaks.'
    return record


def waiting_memory(kind, available):
    if kind in MODEL_JOBS and available < MIN_RAM:
        return f'Waiting for RAM: {available / 2**30:.2f} GiB free; at least 2 GiB needed before model loading. GPU-first policy retained.'
    return None


def load_ollama_gpu(model, options, *, embedding=False):
    """Load normally, then reject CPU-only placement before generating tokens."""
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def call(path, body=None):
        request = urllib.request.Request('http://127.0.0.1:11434' + path,
            data=None if body is None else json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
        with http.open(request, timeout=300) as response: return json.load(response)
    body={'model':model,'options':options,'keep_alive':'30s'}
    if embedding:body['input']=['GPU initialization']
    call('/api/embed' if embedding else '/api/generate',body)
    placement = next((m for m in call('/api/ps')['models'] if m['name'] == model), None)
    resident=placement.get('size_vram',0) if placement else 0
    policy=backend_policy()
    if not placement or (resident<=0 and policy in ('cuda','mps')):
        call('/api/generate', {'model': model, 'keep_alive': 0})
        raise RuntimeError('GPU-first policy: Ollama loaded no model bytes on the GPU; CPU-only fallback refused.')
    return {'device': ('metal' if system_name()=='macos' else 'cuda') if resident>0 else 'cpu', 'backend': 'Ollama', 'gpu_resident_bytes': resident,
            'loaded_size_bytes': placement.get('size'),
            'scope': 'Reported placement checked before inference; necessary CPU processing/offload may remain.'}


def require_comfy_cuda(stats):
    devices = stats.get('devices', [])
    types={str(d.get('type','')).lower() for d in devices}
    if 'cuda' in types or any(str(d.get('name','')).lower().startswith('cuda:') for d in devices):return devices
    if system_name()=='macos' and 'mps' in types and backend_policy() in ('auto','mps'):return devices
    if backend_policy()=='cpu' and 'cpu' in types:return devices
    raise RuntimeError('No permitted ComfyUI accelerator is available. CPU generation requires an explicit CPU backend setting.')
