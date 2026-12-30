"""Offline, single-request CUDA workers for the approved Laya and NCM models."""
import argparse
import gc
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import traceback

from platform_runtime import ROOT
from model_capabilities import require_supported,select_model
# Set before importing either upstream package. No request-time downloads or login.
os.environ.update(HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1',
                  HF_HOME=str(ROOT/'cache/huggingface'),TORCH_HOME=str(ROOT/'cache/torch'),
                  USE_TF='0',USE_FLAX='0',TOKENIZERS_PARALLELISM='false',LAYA_CUDA_AMP='fp16')

from job_runtime import digest,progress,save
from memory_recovery import MemoryGate,queue_memory_path
from research_inputs import decision_question


def verify_files(kind):
    # The model registry verifies selected weight/config hashes. Private audit
    # receipts contain old machine-absolute paths and are not a runtime input.
    files=('apps/laya/laya/agent.py',) if kind=='decision' else ('apps/ncm/models/vqvae.py','apps/ncm/models/next_concept.py','apps/ncm/tokenization/hf_tokenizer.py')
    if not all((ROOT/value).is_file() for value in files):raise RuntimeError('The isolated research runtime source is missing; install its supported optional runtime before using this model')


class Checkpoints:
    def __init__(self):
        self.gate=MemoryGate(queue_memory_path(),phase='research_inference',prompt_id=os.environ.get('C_AI_QUEUE_JOB_ID','research'))
        self.checked_at=0.0
    def check(self,*_):
        if time.monotonic()-self.checked_at>=.25:
            self.gate.wait();self.checked_at=time.monotonic()
    def attach(self,modules):
        return [module.register_forward_pre_hook(self.check) for module in modules]


def decision(payload,checkpoints,selection=None):
    import torch
    sys.path.insert(0,str(ROOT/'apps/laya'))
    from laya.agent import Agent

    class CudaOnlyAgent(Agent):
        # The pinned upstream runtime retries CUDA OOM on CPU. This explicit eager
        # adapter propagates CUDA errors; inference is never migrated to CPU.
        def _infer(self,batch):
            checkpoints.check()
            if self.device.type!='cuda':raise RuntimeError('CUDA-only decision worker required')
            for item in batch.get('meta',[]):
                stats=item.get('state_stats') or {}
                if stats.get('truncated') or stats.get('state_tokens_dropped',0):raise ValueError('Decision input exceeds the token budget; shorten the state or options')
            keys=('input_ids','attention_mask','marker_pos','marker_mask','qtype')
            extra={key:batch[key].to(self.device) for key in ('position_ids','option_ids') if key in batch}
            with torch.inference_mode(),torch.autocast('cuda',dtype=torch.float16):
                return self.model(*(batch[key].to(self.device) for key in keys),**extra)

    questions=decision_question(payload)
    cache=ROOT/'cache/research-models';cache.mkdir(parents=True,exist_ok=True)
    # Upstream adapts tokenizer JSON for Transformers. Keep verified originals
    # immutable by adapting a private runtime copy; large read-only files link.
    with tempfile.TemporaryDirectory(prefix='laya-',dir=cache) as temporary:
        runtime=Path(temporary);assert runtime.resolve().is_relative_to(cache.resolve())
        source=ROOT/selection['execution']['model_path']
        for name in ('model.safetensors','rl_agent_config.json','config.json','encoder/config.json','tokenizer/tokenizer.json','tokenizer/tokenizer_config.json'):
            target=runtime/name;target.parent.mkdir(parents=True,exist_ok=True)
            if name in ('model.safetensors','tokenizer/tokenizer.json'):os.link(source/name,target)
            else:shutil.copyfile(source/name,target)
        progress('loading','Loading '+(selection['name'] if selection else 'Laya multilingual')+' on the NVIDIA GPU')
        started=time.perf_counter()
        with CudaOnlyAgent(str(runtime),device='cuda:0',backend='eager',fast=False,compile=False) as agent:
            load_seconds=time.perf_counter()-started
            if any(parameter.device.type!='cuda' for parameter in agent.model.parameters()):raise RuntimeError('Decision model is not fully CUDA resident')
            hooks=checkpoints.attach(agent.model.encoder.layers)
            checkpoints.check();progress('inference','Evaluating the supplied decision')
            torch.cuda.synchronize();started=time.perf_counter()
            result=agent.system_one(payload['state'],questions,max_len=payload.get('max_length',1024))
            torch.cuda.synchronize();elapsed=time.perf_counter()-started
            for hook in hooks:hook.remove()
            if result.get('usage',{}).get('truncated'):raise ValueError('Decision input exceeds the token budget; shorten the state or options')
            if agent.cpu_fallback_count:raise RuntimeError('Unexpected CPU fallback')
        gc.collect()
    answer=result['answers']['decision'];mode=payload.get('decision_type','choice')
    if mode=='choice':text='Choice: '+str(answer['choice'])
    elif mode=='score':text='Score: '+str(answer['score'])+' (levels start at 0)'
    else:text='Probability of yes: '+format(answer['noul'],'.1%')
    if mode!='noul' and 'answer_confidence' in answer:text+='\nAnswer probability: '+format(answer['answer_confidence'],'.1%')
    text+='\n\n'+json.dumps(answer,ensure_ascii=False,indent=2)
    return {'text':text,'decision':result,'model':selection['name'] if selection else 'Laya multilingual','load_seconds':load_seconds,'inference_seconds':elapsed,
            'warning':'Experimental model: probabilities can be overconfident. Review decisions before acting on them.'}


def pick_ncm_tokens(logits,allowance,generation):
    """Preserve the published XSum frequency/adjacency decoding recipe."""
    import torch
    logits=logits.double();batch,length,vocab=logits.shape
    frequency=float(generation.frequency_penalty);mu=float(generation.frequency_deficit)
    alpha,window,decay=[float(value) for value in str(generation.adjacency_penalty).split(',')]
    allowance=(allowance[:vocab]*length)[None,:]
    counts=torch.zeros(batch,vocab,dtype=torch.float64,device=logits.device)
    output=torch.empty(batch,length,dtype=torch.long,device=logits.device);history=[]
    for index in range(length):
        step=logits[:,index,:].clone()
        step-=frequency*(counts-allowance).clamp_min(0)
        step+=mu*((length-index)/length)*(allowance-counts).clamp_min(0)
        for offset,previous in enumerate(reversed(history[-int(window):])):
            step.scatter_add_(1,previous[:,None],torch.full((batch,1),-alpha*decay**offset,dtype=torch.float64,device=logits.device))
        selected=step.argmax(-1);output[:,index]=selected;history.append(selected)
        counts.scatter_add_(1,selected[:,None],torch.ones(batch,1,dtype=torch.float64,device=logits.device))
    return output


def ncm(payload,checkpoints,selection=None):
    import torch
    from omegaconf import OmegaConf
    sys.path.insert(0,str(ROOT/'apps/ncm'))
    from tokenization.hf_tokenizer import HFTokenizer
    from models.vqvae import VQVAE
    from models.next_concept import NextConceptTransformer
    directory=ROOT/selection['execution']['model_path']
    config=OmegaConf.load(directory/'config.yaml')
    config.tokenizer.pre_tokenizer.model_id=str(ROOT/selection['execution']['pre_tokenizer_path'])
    # Instantiate the published model directly so weights_only=True is enforced.
    tokenizer=HFTokenizer.from_config(config.tokenizer.pre_tokenizer)
    tokens=tokenizer.encode(payload['article'])
    prefix_length=int(config.model.prefix_len)
    if len(tokens)>prefix_length:raise ValueError(f'NCM XSum accepts at most {prefix_length} tokens; this article has {len(tokens)}. Shorten it before submitting.')
    progress('loading','Loading NCM XSum on the NVIDIA GPU')
    started=time.perf_counter()
    tokenizer_state=torch.load(directory/'tokenizer.pt',map_location='cpu',weights_only=True)
    parameters=dict(config.tokenizer.vqvae);parameters.pop('checkpoint_path',None)
    vqvae=VQVAE(**parameters);vqvae.load_state_dict(tokenizer_state['model'],strict=True)
    del tokenizer_state
    vqvae=vqvae.cuda().eval()
    generator_state=torch.load(directory/'generator.pt',map_location='cpu',weights_only=True)
    generator=NextConceptTransformer(vqvae_local=vqvae,config=config.model)
    generator.load_state_dict(generator_state['model'],strict=True)
    allowance=generator_state['inference']['token_unigram'].to('cuda').double()
    del generator_state
    generator=generator.cuda().eval();gc.collect()
    hooks=checkpoints.attach(list(generator.transformer.blocks))
    load_seconds=time.perf_counter()-started
    seed=payload.get('seed',42);torch.manual_seed(seed)
    checkpoints.check();progress('inference','Refining the summary through nine concept levels')
    prefix=torch.tensor([tokens+[tokenizer.pad_token_id]*(prefix_length-len(tokens))],device='cuda')
    torch.cuda.synchronize();started=time.perf_counter()
    with torch.inference_mode():
        codes=generator.generate(None,prefix,temperature=float(config.generation.temperature),top_k=int(config.generation.top_k),
                                 top_p=float(config.generation.top_p),cfg_scale=float(config.generation.cfg_scale),cfg_null_eos=tokenizer.eos_token_id)
        _,levels=vqvae.vq.idx_to_zhats(codes,return_zlevels=True)
        ids=pick_ncm_tokens(vqvae.decoder(levels[-1]),allowance,config.generation)[0].tolist()
        refinements=[]
        for number,level in enumerate(levels,1):
            checkpoints.check()
            raw=vqvae.decoder(level).argmax(-1)[0].tolist()
            if tokenizer.eos_token_id in raw:raw=raw[:raw.index(tokenizer.eos_token_id)]
            refinements.append({'level':number,'text':tokenizer.hf_tokenizer.decode([token for token in raw if token!=tokenizer.pad_token_id],skip_special_tokens=True)})
    torch.cuda.synchronize();elapsed=time.perf_counter()-started
    for hook in hooks:hook.remove()
    if tokenizer.eos_token_id in ids:ids=ids[:ids.index(tokenizer.eos_token_id)]
    text=tokenizer.hf_tokenizer.decode([token for token in ids if token!=tokenizer.pad_token_id],skip_special_tokens=True).strip()
    if not text:raise RuntimeError('NCM returned an empty summary; diagnostic files retained')
    return {'text':text,'model':'NCM XSum','input_tokens':len(tokens),'output_tokens':len(ids),'seed':seed,'refinements':refinements,
            'load_seconds':load_seconds,'inference_seconds':elapsed,
            'warning':'Research checkpoint: short English news-style summaries, up to 512 input and 48 output tokens. Check factual details.'}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('request',type=Path);parser.add_argument('output',type=Path);args=parser.parse_args()
    request=json.loads(args.request.read_text(encoding='utf-8'));kind=request['kind']
    if kind not in ('decision','ncm'):raise ValueError('Unsupported research model')
    selection=select_model(kind,request.get('selection'))
    require_supported(selection['adapter'])
    verify_files(kind)
    import torch
    if not torch.cuda.is_available():raise RuntimeError('A CUDA GPU is required; CPU inference fallback is disabled')
    torch.cuda.set_device(0);torch.set_num_threads(4);torch.cuda.reset_peak_memory_stats()
    checkpoints=Checkpoints();checkpoints.check()
    value=(decision if kind=='decision' else ncm)(request['input'],checkpoints,selection)
    value['execution']={'device':'cuda:0','gpu_name':torch.cuda.get_device_name(0),'torch_version':torch.__version__,
                        'peak_allocated_bytes':torch.cuda.max_memory_allocated(),'peak_reserved_bytes':torch.cuda.max_memory_reserved(),
                        'cpu_fallback':False,'offline':True,'paused_seconds':checkpoints.gate.paused_seconds}
    save(args.output,value)


if __name__=='__main__':
    try:main()
    except Exception as error:
        traceback.print_exc()
        if len(sys.argv)==3:save(Path(sys.argv[2]),{'error':str(error),'error_type':type(error).__name__})
        sys.exit(1)
