"""Narrow compatibility patch for native ACE 1.5 with only its approved 0.6B encoder."""
import ast
import difflib
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

ROOT=Path(r"C:\AI")
assert not (ROOT/"reports/ace-planner-off-patch.json").exists(), "Patch receipt exists; inspect instead of applying twice"
base=ROOT/"apps/comfyui"
files={p:(base/p).read_text(encoding="utf-8") for p in ("comfy/sd.py","comfy/text_encoders/ace15.py")}

def option_methods(source):
    cls=next(n for n in ast.parse(source).body if isinstance(n,ast.ClassDef) and n.name=="ACE15TEModel")
    module=ast.Module(body=[n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name in ("set_clip_options","reset_clip_options")],type_ignores=[])
    namespace={};exec(compile(ast.fix_missing_locations(module),"actual-ace-option-methods","exec"),namespace)
    return namespace

dummy=SimpleNamespace(qwen3_06b=SimpleNamespace(set_clip_options=lambda options:None,reset_clip_options=lambda:None),lm_model=None)
old=option_methods(files["comfy/text_encoders/ace15.py"])
failures={}
for name,args in (("set_clip_options",({},)),("reset_clip_options",())):
    try:old[name](dummy,*args)
    except TypeError as exc:failures[name]=str(exc)
assert len(failures)==2, "Expected unpatched optional-planner failure not reproduced; inspect source"

patched=dict(files)
needle='''        elif te_model == TEModel.QWEN3_06B:
            clip_target.clip = comfy.text_encoders.anima.te(**llama_detect(clip_data))
            clip_target.tokenizer = comfy.text_encoders.anima.AnimaTokenizer'''
replacement='''        elif te_model == TEModel.QWEN3_06B:
            # C:\\AI patch: ACE 1.5 supports the 0.6B encoder with planner disabled.
            if clip_type == CLIPType.ACE:
                clip_target.clip = comfy.text_encoders.ace15.te(lm_model=None, **llama_detect(clip_data))
                clip_target.tokenizer = comfy.text_encoders.ace15.ACE15Tokenizer
            else:
                clip_target.clip = comfy.text_encoders.anima.te(**llama_detect(clip_data))
                clip_target.tokenizer = comfy.text_encoders.anima.AnimaTokenizer'''
assert patched["comfy/sd.py"].count(needle)==1
patched["comfy/sd.py"]=patched["comfy/sd.py"].replace(needle,replacement)
needle='lm_model = getattr(self, self.lm_model, None)'
assert patched["comfy/text_encoders/ace15.py"].count(needle)==2
patched["comfy/text_encoders/ace15.py"]=patched["comfy/text_encoders/ace15.py"].replace(needle,'lm_model = getattr(self, self.lm_model, None) if self.lm_model is not None else None')
checks=option_methods(patched["comfy/text_encoders/ace15.py"])
for name,args in (("set_clip_options",({},)),("reset_clip_options",())):
    checks[name](dummy,*args)
    checks[name](SimpleNamespace(qwen3_06b=dummy.qwen3_06b,lm_model="planner",planner=dummy.qwen3_06b),*args)

receipt=ROOT/"reports/ace-planner-off-patch.json"
assert not receipt.exists(), "Patch receipt exists; inspect before applying again"
result={"upstream_commit":"63be2f9b82ad0dac88a7ceaa28a9cf3154125a18","hash_scope":"UTF-8 source with normalized LF newlines","reproduced_source_method_failures":failures,
        "patched_method_tests":"None and named planner both passed", "full_inference_tested":False,"files":[]}
diff=[]
for name,original in files.items():
    ast.parse(patched[name])
    diff.extend(difflib.unified_diff(original.splitlines(True),patched[name].splitlines(True),fromfile="a/"+name,tofile="b/"+name))
    backup=ROOT/"downloads/ace-patch-original"/name;backup.parent.mkdir(parents=True,exist_ok=True)
    assert not backup.exists();backup.write_text(original,encoding="utf-8")
    result["files"].append({"file":name,"original_sha256":hashlib.sha256(original.encode()).hexdigest(),"patched_sha256":hashlib.sha256(patched[name].encode()).hexdigest()})
    (base/name).write_text(patched[name],encoding="utf-8")
(ROOT/"configs/ace-planner-off.patch").write_text("".join(diff),encoding="utf-8")
receipt.write_text(json.dumps(result,indent=2),encoding="utf-8")
print(json.dumps(result,indent=2))
