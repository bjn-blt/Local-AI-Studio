"""Use the official text2music instruction when ACE audio-code planner is off."""
import ast
import difflib
import hashlib
import json
import math
from pathlib import Path
from types import SimpleNamespace

root=Path(r'C:\AI');path=root/'apps/comfyui/comfy/text_encoders/ace15.py'
receipt=root/'reports/ace-dit-instruction-patch.json'
assert not receipt.exists(),'Inspect existing patch receipt rather than applying twice'
before=path.read_text(encoding='utf-8')
needle='        qwen3_06b_template = "# Instruction\\nGenerate audio semantic tokens based on the given conditions:\\n\\n# Caption\\n{}\\n\\n# Metas\\n{}\\n<|endoftext|>\\n<|endoftext|>"'
replacement='''        # C:\\AI: match official text2music task when no LM audio codes are generated.
        instruction = "Generate audio semantic tokens based on the given conditions:" if generate_audio_codes else "Fill the audio semantic mask based on the given conditions:"
        qwen3_06b_template = "# Instruction\\n" + instruction + "\\n\\n# Caption\\n{}\\n\\n# Metas\\n{}\\n<|endoftext|>\\n<|endoftext|>"'''
assert before.count(needle)==1
after=before.replace(needle,replacement);ast.parse(after)
def prompts(source,enabled):
 cls=next(n for n in ast.parse(source).body if isinstance(n,ast.ClassDef) and n.name=='ACE15Tokenizer')
 fn=next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=='tokenize_with_weights')
 ns={'math':math};exec(compile(ast.fix_missing_locations(ast.Module(body=[fn],type_ignores=[])),'actual-ace-tokenizer','exec'),ns)
 dummy=SimpleNamespace(qwen3_06b=SimpleNamespace(tokenize_with_weights=lambda text,*a,**kw:text),_metas_to_cot=lambda **kw:'metadata',_metas_to_cap=lambda **kw:'metadata')
 return ns['tokenize_with_weights'](dummy,'instrumental guitar',generate_audio_codes=enabled,duration=10)
assert 'Generate audio semantic tokens' in prompts(before,False)['qwen3_06b']
assert 'Fill the audio semantic mask' in prompts(after,False)['qwen3_06b']
assert prompts(before,True)==prompts(after,True),'Planner-on prompt must stay unchanged'
backup=root/'downloads/ace-patch-original/ace15-before-dit-instruction.py';assert not backup.exists();backup.write_text(before,encoding='utf-8')
path.write_text(after,encoding='utf-8')
patch=''.join(difflib.unified_diff(before.splitlines(True),after.splitlines(True),fromfile='a/comfy/text_encoders/ace15.py',tofile='b/comfy/text_encoders/ace15.py'))
(root/'configs/ace-dit-instruction.patch').write_text(patch,encoding='utf-8')
data={'source':'https://github.com/ace-step/ACE-Step-1.5/blob/main/acestep/constants.py','source_task':'text2music DEFAULT_DIT_INSTRUCTION differs from cover DEFAULT_LM_INSTRUCTION',
 'prior_failed_receipt':'benchmarks/raw/music/music-20261020-161113-006953.json','prior_flac_rms':31.650074331797917/32768,'prior_flac_peak':114/32768,
 'normalized_source_before_sha256':hashlib.sha256(before.encode()).hexdigest(),'normalized_source_after_sha256':hashlib.sha256(after.encode()).hexdigest(),
 'actual_tokenizer_method_tests':'Planner-off prefix corrected; planner-on prompt dictionary unchanged','inference_after_patch_tested':False}
receipt.write_text(json.dumps(data,indent=2),encoding='utf-8');print(json.dumps(data,indent=2))
