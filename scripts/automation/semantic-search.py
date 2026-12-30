"""Search the saved local workstation index; no remote service or document rescan."""
import argparse
import json
import math
from pathlib import Path
import sys
from speech_job import run_job
from input_storage import is_project_input

from platform_runtime import ROOT
parser=argparse.ArgumentParser();parser.add_argument('--query',required=True);parser.add_argument('--index');parser.add_argument('--selection');args=parser.parse_args()
baseline_file=ROOT/'benchmarks/results/embedding-baseline.json'
default_index=None
if not args.index and baseline_file.is_file():
 baseline=json.loads(baseline_file.read_text(encoding='utf-8'));default_index=baseline['worker']['index_path']
path=Path(args.index or default_index or ROOT/'configs/studio-search-demo.json').resolve()
if not (is_project_input(path,ROOT,'indexes') or path==ROOT/'configs/studio-search-demo.json'):raise SystemExit('Use an uploaded project JSON index')
if not path.is_file() or path.stat().st_size>16*1024**2:raise ValueError('Use an existing JSON index smaller than 16 MiB')
saved=json.loads(path.read_text(encoding='utf-8-sig'))
request={'reuse_index':str(path),'queries':[{'id':'search','text':args.query}]}
if args.selection:
 selected_path=Path(args.selection).resolve()
 if not selected_path.is_relative_to(ROOT/'outputs'):raise ValueError('Model selection must be a captured project record')
 from model_registry import verify_selection
 selected=verify_selection(json.loads(selected_path.read_text(encoding='utf-8')));request['selection']=selected
 if saved.get('model')!=selected['execution']['model'] or saved.get('digest')!=selected['execution']['digest']:
  request.pop('reuse_index');request['documents']=saved['documents']
if not saved.get('embeddings') and 'vectors' not in saved:
 request.pop('reuse_index',None);request['documents']=saved['documents']
if not args.index and path==ROOT/'configs/studio-search-demo.json':request['documents']=saved['documents']
result=run_job('embedding',request)
ranking=result['worker']['cases'][0]['ranking'];docs={doc['id']:doc for doc in saved['documents']}
gpu=[]
for sample in result['samples']:
 try:
  used=float(sample['gpu_csv'].split(',')[0])
  if math.isfinite(used) and used>=0:gpu.append(used)
 except (KeyError,TypeError,ValueError):pass
output={'query':args.query,'matches':[dict(docs[x['id']],score=x['score']) for x in ranking],'index_reused':bool(request.get('reuse_index')),'receipt_path':result['receipt_path'],'wall_seconds':result['wall_seconds'],'peak_sampled_gpu_mib':max(gpu,default=None),'min_available_ram_bytes':min((x['available_ram_bytes'] for x in result['samples'] if isinstance(x.get('available_ram_bytes'),(int,float))),default=None)}
sys.stdout.reconfigure(encoding='utf-8');print(json.dumps(output,indent=2,ensure_ascii=False))
