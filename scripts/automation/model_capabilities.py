"""Explicit platform support and ONNX provider selection without importing models.

Catalog support describes the adapter, not proof that a host has its runtime,
weights or enough memory. Runtime providers are checked inside the worker.
"""
import os
from pathlib import Path
import platform
import sys


def system_name():
    value=platform.system()
    return 'macOS' if value=='Darwin' else value


def _system(value=None):
    value=value or platform.system()
    return 'Darwin' if value in ('macOS','Darwin') else value


def model_capability(adapter,operating_system=None,providers=None,machine=None):
    """Return conservative adapter support; never probe/import a model runtime."""
    system=_system(operating_system);supported=system in ('Windows','Linux','Darwin');machine=(machine or platform.machine()).lower()
    devices=[];reason=None;notes=[]
    if adapter.startswith('ollama'):
        devices=['metal','cpu'] if system=='Darwin' else ['cuda','cpu']
        notes=['Ollama chooses an installed compatible accelerator; actual residency is checked before inference.']
    elif adapter in ('kokoro','piper','kitten'):
        devices=['coreml','cpu'] if system=='Darwin' else ['cuda','cpu']
        if providers is not None:
            devices=[device for device in devices if {'cuda':'CUDAExecutionProvider','coreml':'CoreMLExecutionProvider','cpu':'CPUExecutionProvider'}[device] in providers]
        notes=['CoreML may partition supported operators with CPU; available providers are checked in the isolated speech runtime.'] if system=='Darwin' else ['Explicit CUDA requests refuse a missing CUDA provider rather than silently switching to CPU.']
    elif adapter=='whisper':
        devices=['cpu'] if system=='Darwin' else ['cuda','cpu']
        notes=['The CTranslate2 adapter uses CPU on macOS; it does not claim Metal acceleration.'] if system=='Darwin' else ['CUDA requires compatible cuBLAS and cuDNN libraries; CPU uses int8.']
    elif adapter in ('research_laya','research_ncm'):
        devices=['cuda']
        if system=='Darwin':
            supported=False;reason='This research adapter requires CUDA. Metal/CPU execution has not been validated; use an Ollama alternative on macOS.'
        elif system=='Linux' and machine not in ('amd64','x86_64'):
            supported=False;reason='The pinned research runtime requires x86_64 Linux and NVIDIA CUDA.'
        notes=['CUDA-only research adapter; no automatic CPU or Metal fallback.']
    elif adapter.startswith('comfy_'):
        devices=['mps'] if system=='Darwin' else ['cuda']
        if system=='Darwin' and machine not in ('arm64','aarch64'):
            supported=False;reason='The pinned ComfyUI/PyTorch runtime requires Apple Silicon on macOS. Intel Macs can use the other supported native tasks.'
        if system=='Linux' and machine not in ('amd64','x86_64'):
            supported=False;reason='The pinned ComfyUI runtime requires x86_64 Linux. Core, text and supported speech tasks remain available.'
        if system=='Darwin' and adapter in ('comfy_video','comfy_music','comfy_3d'):
            supported=False;reason='The bundled model preset requires CUDA or FP8 operations that are not supported by this macOS adapter. Select a supported model instead.'
        notes=['Requires a separately prepared local ComfyUI runtime and its registered model files.']
    elif adapter=='pipeline':
        devices=['cuda']
        if system=='Darwin':
            supported=False;reason='The complete-video pipeline includes CUDA/FP8 stages unavailable on macOS. Individual supported tasks remain available.'
        elif system=='Linux' and machine not in ('amd64','x86_64'):
            supported=False;reason='The complete-video pipeline requires the pinned x86_64 CUDA media runtime.'
    elif adapter in ('recolor','mesh_cleanup','utility'):
        devices=['cpu']
    else:
        supported=False;reason='No reviewed native adapter is registered for this model.'
    if not devices and supported:
        supported=False;reason='No compatible inference provider is installed in this runtime.'
    if system not in ('Windows','Linux','Darwin'):reason='This operating system is not supported.'
    return {'supported':supported,'operating_system':'macOS' if system=='Darwin' else system,
            'devices':devices,'default_device':devices[0] if devices else None,'reason':reason,'notes':notes,
            'verification':'Adapter support; clean-host inference must be validated on the target hardware.'}


def require_supported(adapter,operating_system=None):
    capability=model_capability(adapter,operating_system)
    if not capability['supported']:raise RuntimeError(capability['reason'])
    return capability


def select_model(kind,selection=None,model_id=None):
    """Resolve current catalog defaults, not private workstation audit receipts."""
    from model_registry import REGISTRY,verify_selection
    if selection is not None:return verify_selection(selection)
    selected=REGISTRY.resolve(kind,model_id)
    if selected is None:raise ValueError('No installed model is selected for this task')
    return verify_selection(selected)


def requested_speech_device(kind,requested=None,operating_system=None):
    system=_system(operating_system)
    if requested is None or requested=='auto':
        if system=='Windows':return 'auto'
        if system=='Darwin':return 'auto' if kind=='tts' else 'cpu'
        return 'auto'
    if requested not in ('cuda','cpu','coreml'):raise ValueError('Choose CUDA, CoreML, CPU or Auto')
    if requested=='coreml' and (system!='Darwin' or kind!='tts'):raise ValueError('CoreML is available only for ONNX speech synthesis on macOS')
    if requested=='cuda' and system=='Darwin':raise RuntimeError('CUDA is unavailable on macOS. Use CoreML/CPU for speech synthesis or CPU transcription.')
    return requested


def prepare_onnx_import(root,device,operating_system=None):
    """Retain the legacy Windows target; POSIX uses its normal isolated wheel."""
    root=Path(root)
    if device in ('cuda','auto') and _system(operating_system)=='Windows':
        target=root/'environments/tts-cuda-runtime'
        if (target/'onnxruntime/capi/onnxruntime_providers_cuda.dll').is_file():sys.path.insert(0,str(target))


def prepare_cuda_libraries(root,ort=None,operating_system=None):
    """Process-local library preparation. Windows-only DLL APIs stay on Windows."""
    root=Path(root);system=_system(operating_system);handle=None
    if system=='Darwin':raise RuntimeError('CUDA libraries are unavailable on macOS')
    candidates=[root/'environments/comfyui/Lib/site-packages/torch/lib'] if system=='Windows' else sorted((root/'environments/comfyui/lib').glob('python*/site-packages/torch/lib'))
    library=next((path for path in candidates if path.is_dir()),None)
    if system=='Windows' and library:
        handle=os.add_dll_directory(str(library));os.environ['PATH']=str(library)+os.pathsep+os.environ.get('PATH','')
    if ort is not None and hasattr(ort,'preload_dlls'):
        # ORT searches its own NVIDIA pip dependencies when no Torch directory
        # is present. Never manufacture a Windows DLL path on a POSIX host.
        ort.preload_dlls(directory=str(library) if library else None)
    return handle


_CUDA_HANDLES=[]
def asr_cuda_libraries_available(root,operating_system=None):
    """Probe CTranslate2's two CUDA dependencies before Auto selects CUDA.

    Explicit CUDA requests still fail normally if their runtime is incomplete.
    Loading libraries here is process-local; no PATH/system setting is changed.
    """
    import ctypes
    root=Path(root);system=_system(operating_system)
    if system=='Darwin':return False
    names=('cublas64_12.dll','cudnn64_9.dll') if system=='Windows' else ('libcublas.so.12','libcudnn.so.9')
    directories=[root/'environments/comfyui/Lib/site-packages/torch/lib']
    if system!='Windows':
        for packages in (root/'environments/comfyui/lib').glob('python*/site-packages'):
            directories.extend([packages/'torch/lib',packages/'nvidia/cublas/lib',packages/'nvidia/cudnn/lib'])
    for name in names:
        candidate=next((str(directory/name) for directory in directories if (directory/name).is_file()),name)
        try:_CUDA_HANDLES.append(ctypes.CDLL(candidate))
        except OSError:return False
    return True


def onnx_providers(ort,device,*,memory_gib=3,operating_system=None):
    system=_system(operating_system);available=ort.get_available_providers()
    if device=='auto':device='coreml' if system=='Darwin' and 'CoreMLExecutionProvider' in available else ('cuda' if system!='Darwin' and 'CUDAExecutionProvider' in available else 'cpu')
    mapping={'cuda':'CUDAExecutionProvider','coreml':'CoreMLExecutionProvider','cpu':'CPUExecutionProvider'}
    if device not in mapping:raise ValueError('Unsupported ONNX device')
    if device=='coreml' and system!='Darwin':raise ValueError('CoreML requires macOS')
    if mapping[device] not in available:raise RuntimeError(mapping[device]+' is unavailable; an explicit device request cannot silently switch to CPU')
    if device=='cuda':providers=[('CUDAExecutionProvider',{'device_id':0,'arena_extend_strategy':'kSameAsRequested','cudnn_conv_algo_search':'HEURISTIC','cudnn_conv_use_max_workspace':'0','gpu_mem_limit':memory_gib*1024**3}),'CPUExecutionProvider']
    elif device=='coreml':providers=[('CoreMLExecutionProvider',{'MLComputeUnits':'ALL'}),'CPUExecutionProvider']
    else:providers=['CPUExecutionProvider']
    return device,providers


def verify_onnx_session(session,device):
    session.disable_fallback()
    expected={'cuda':'CUDAExecutionProvider','coreml':'CoreMLExecutionProvider','cpu':'CPUExecutionProvider'}[device]
    if not session.get_providers() or session.get_providers()[0]!=expected:raise RuntimeError('Requested speech provider did not initialize; generation was refused')


def runtime_file_available(value,root,operating_system=None):
    """Translate only the two historical, known TTS runtime markers on POSIX."""
    root=Path(root);path=root/value
    if path.is_file():return True
    packages=[]
    for name in ('tts','tts-addons'):
        if _system(operating_system)=='Windows':packages.append(root/'environments'/name/'Lib/site-packages')
        else:packages.extend((root/'environments'/name/'lib').glob('python*/site-packages'))
    if value=='environments/tts-addons/piper/__init__.py':return any((folder/'piper/__init__.py').is_file() for folder in packages)
    if value=='environments/tts-cuda-runtime/onnxruntime/capi/onnxruntime_providers_cuda.dll':return any((folder/'onnxruntime/__init__.py').is_file() for folder in packages)
    return False
