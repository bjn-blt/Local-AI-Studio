"""Install the narrow Comfy cancellation-point hook; preserve original source."""
import ast
import hashlib
import json
from pathlib import Path
import shutil

ROOT=Path(__file__).resolve().parents[2]
main_tree=ast.parse((ROOT/'apps/comfyui/main.py').read_text(encoding='utf-8-sig'))
workers=[node for node in ast.walk(main_tree) if isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute)
         and node.func.attr=='Thread' and any(k.arg=='target' and isinstance(k.value,ast.Name) and k.value.id=='prompt_worker' for k in node.keywords)]
if len(workers)!=1 or any(k.arg=='name' for k in workers[0].keywords):
    raise RuntimeError('Comfy execution thread naming changed; review before enabling cooperative waits')
target=ROOT/'apps/comfyui/comfy/model_management.py'
source=ROOT/'scripts/automation/memory_recovery.py'
deployed=target.with_name('project_memory_recovery.py')
marker='    # C_AI_COOPERATIVE_MEMORY_RECOVERY_V1'
original=target.read_bytes();text=original.decode('utf-8')
anchor='''def throw_exception_if_processing_interrupted():
    global interrupt_processing
    global interrupt_processing_mutex
    with interrupt_processing_mutex:
        if interrupt_processing:
            interrupt_processing = False
            raise InterruptProcessingException()'''
# Normalize only for locating a known function; preserve existing newline style.
normalized=text.replace('\r\n','\n')
hook=anchor+'\n'+marker+'\n    from .project_memory_recovery import comfy_checkpoint\n    comfy_checkpoint()'
if marker not in normalized:
    if normalized.count(anchor)!=1:raise RuntimeError('Comfy cancellation hook changed; refusing an unreviewed patch')
    backup=ROOT/'backups/comfyui-model-management-before-memory-recovery.py'
    backup.parent.mkdir(parents=True,exist_ok=True)
    if backup.exists() and backup.read_bytes()!=original:raise RuntimeError('Existing original-source backup differs')
    if not backup.exists():backup.write_bytes(original)
    normalized=normalized.replace(anchor,hook)
    ast.parse(normalized)
    target.write_bytes(normalized.replace('\n','\r\n').encode() if b'\r\n' in original else normalized.encode())
elif normalized.count(hook)!=1:raise RuntimeError('Installed cooperative hook differs from the reviewed patch')
atomic_source=ROOT/'scripts/automation/atomic_json.py'
atomic_deployed=target.with_name('project_atomic_json.py')
shutil.copyfile(atomic_source,atomic_deployed)
shutil.copyfile(source,deployed)
receipt={'revision':1,'target':str(target),'backup':str(ROOT/'backups/comfyui-model-management-before-memory-recovery.py'),
         'original_sha256':hashlib.sha256((ROOT/'backups/comfyui-model-management-before-memory-recovery.py').read_bytes()).hexdigest(),
         'target_sha256':hashlib.sha256(target.read_bytes()).hexdigest(),'module_sha256':hashlib.sha256(deployed.read_bytes()).hexdigest(),
         'atomic_json_sha256':hashlib.sha256(atomic_deployed.read_bytes()).hexdigest(),
         'scope':'Only project client IDs; cooperative wait outside interrupt mutex. No process suspension or live model unloading.'}
(ROOT/'reports').mkdir(parents=True,exist_ok=True)
(ROOT/'reports/memory-recovery-install.json').write_text(json.dumps(receipt,indent=2)+'\n',encoding='utf-8')
print('Comfy cooperative memory hook installed/verified.')
