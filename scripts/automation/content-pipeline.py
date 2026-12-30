"""Real local text -> TTS -> ASR demonstration using guarded existing components."""
import datetime
import argparse
import json
from pathlib import Path
import urllib.request
import time
from speech_job import ROOT, run_job, job_lock, prepare_memory, owned_running, api

p=argparse.ArgumentParser();p.add_argument('--topic',default='a small orange robot reading a blue book in a quiet library');args=p.parse_args()
assert 1<=len(args.topic)<=300,'Topic must be 1–300 characters'
result={"started":datetime.datetime.now().astimezone().isoformat(),"passed":False,"stages":{}}
stamp=datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
directory=ROOT/"outputs/pipelines"/stamp;directory.mkdir(parents=True,exist_ok=False)
target=directory/"pipeline.json"
result['output_manifest']=str(target)
try:
    tick=time.perf_counter()
    prompt=f"Write one simple English sentence of 12 to 18 words about {args.topic}. Return only the sentence. No preface, quotes or list."
    config=json.loads((ROOT/"configs/llm-baseline.json").read_text(encoding="utf-8-sig"))
    with job_lock():
        assert owned_running('ollama'),"Start the recorded project Ollama first"
        prepare_memory()
        tags=api('http://127.0.0.1:11434/api/tags')['models']
        assert any(m['name']==config['model'] and m['digest']==config['expected_digest'] for m in tags)
        body={"model":config['model'],"messages":[{"role":"user","content":prompt}],"stream":False,"think":False,"options":config['options'],"keep_alive":0}
        request=urllib.request.Request('http://127.0.0.1:11434/api/chat',data=json.dumps(body).encode(),headers={'Content-Type':'application/json'})
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request,timeout=240) as response:generated=json.load(response)
    text=generated['message']['content'].strip();assert 10<=len(text)<=400 and "\n" not in text,"Unexpected unbounded LLM output"
    result["stages"]["text"]={"prompt":prompt,"output":text,"wall_seconds":time.perf_counter()-tick}
    (directory/"caption.txt").write_text(text,encoding="utf-8")
    target.write_text(json.dumps(result,indent=2),encoding="utf-8")
    speech=run_job("tts",{"cases":[{"text":text,"voice":"af_heart","lang":"en-us","speed":1.0}]})
    audio=speech["worker"]["cases"][0]
    result["stages"]["tts"]={"receipt":speech["receipt_path"],"output":audio["output"],"audio_seconds":audio["audio_seconds"],"wall_seconds":speech["wall_seconds"]}
    target.write_text(json.dumps(result,indent=2),encoding="utf-8")
    asr=run_job("asr",{"model":"turbo","device":"cuda","compute_type":"int8_float16","cases":[{"input":audio["output"],"language":"en","reference":text}]})
    transcript=asr["worker"]["cases"][0]
    result["stages"]["asr"]={"receipt":asr["receipt_path"],"text":transcript["text"],"word_error":transcript["word_error"],"wall_seconds":asr["wall_seconds"]}
    assert transcript["word_error"]["wer"]<=0.15,"Round-trip content mismatch"
    result["passed"]=True
except Exception as exc:
    result["error"]=str(exc);raise
finally:
    result["finished"]=datetime.datetime.now().astimezone().isoformat()
    result["limitations"]="One short English generated-speech round trip, not a general speech or content quality score; n8n was not changed."
    target.write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps(result,indent=2))
if result["passed"]:
    summary=ROOT/"benchmarks/results/content-pipeline.json"
    if not summary.exists():
        summary.write_text(json.dumps({**result,"output_manifest":str(target)},indent=2),encoding="utf-8")
