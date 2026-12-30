"""Loopback-only JSON speech API; bounded child jobs, no cloud dependencies."""
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
from pathlib import Path
from urllib.parse import unquote,urlparse

from speech_job import run_job

from platform_runtime import ROOT,is_legacy_workstation
class Handler(BaseHTTPRequestHandler):
 def respond(self,status,data):
  body=json.dumps(data,ensure_ascii=False).encode('utf-8')
  self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
 def do_GET(self):
  if self.path=='/health':return self.respond(200,{'status':'ok','inference':'on demand via isolated workers','tts':'Selected ONNX provider; compatible GPU preferred','asr':'CTranslate2 CUDA or CPU according to platform','bind':'127.0.0.1:8001'})
  if self.path.startswith('/audio/'):
   name=unquote(urlparse(self.path).path[len('/audio/'):])
   if Path(name).name!=name or not name.endswith('.wav'):return self.respond(400,{'error':'Invalid speech filename'})
   path=(ROOT/'outputs/speech'/name).resolve()
   if not path.is_relative_to((ROOT/'outputs/speech').resolve()) or not path.is_file():return self.respond(404,{'error':'Speech file absent'})
   data=path.read_bytes();self.send_response(200);self.send_header('Content-Type','audio/wav');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data);return
  self.respond(404,{'error':'Unknown endpoint'})
 def do_POST(self):
  origin=self.headers.get('Origin')
  if origin and origin not in ('http://127.0.0.1:8001','http://localhost:8001'):return self.respond(403,{'error':'Cross-origin requests disabled'})
  try:
   length=int(self.headers.get('Content-Length','0'))
   if not 0<length<=65536:raise ValueError('JSON body must be 1–65536 bytes')
   if self.headers.get_content_type()!='application/json':raise ValueError('Use application/json')
   data=json.loads(self.rfile.read(length))
   if self.path=='/v1/audio/speech':
    text=data.get('text','')
    if not isinstance(text,str) or not 0<len(text)<=1500:raise ValueError('Text length must be 1–1500 characters')
    lang=data.get('lang','en-us')
    if lang not in ('en-us','en-gb'):raise ValueError('Tested TTS languages: en-us/en-gb')
    device=data.get('device','cuda' if is_legacy_workstation() else 'auto')
    if device not in ('auto','cuda','coreml','cpu'):raise ValueError('Choose Auto, CUDA, CoreML or CPU')
    r=run_job('tts',{'device':device,'cases':[{'text':text,'voice':data.get('voice','af_heart'),'speed':data.get('speed',1.0),'lang':lang}]})
    case=r['worker']['cases'][0];case['audio_url']='http://127.0.0.1:8001/audio/'+Path(case['output']).name
    return self.respond(200,{'result':case,'receipt_path':r['receipt_path'],'wall_seconds':r['wall_seconds']})
   if self.path=='/v1/audio/transcriptions':
    if not isinstance(data.get('input'),str):raise ValueError('input must be a project-local audio path')
    device=data.get('device','cuda' if is_legacy_workstation() else 'auto')
    if device not in ('auto','cuda','cpu'):raise ValueError('Choose Auto, CUDA or CPU')
    model=data.get('model','small' if device=='cpu' or data.get('task')=='translate' else 'turbo')
    if model not in ('small','turbo'):raise ValueError('model must be small or turbo')
    case={'input':data['input'],'task':data.get('task','transcribe')}
    if data.get('language'):case['language']=data['language']
    r=run_job('asr',{'model':model,'device':device,'cases':[case]})
    return self.respond(200,{'result':r['worker']['cases'][0],'transcript_path':r['worker']['transcript_path'],'receipt_path':r['receipt_path'],'wall_seconds':r['wall_seconds']})
   self.respond(404,{'error':'Unknown endpoint'})
  except (ValueError,KeyError,TypeError,AssertionError) as exc:self.respond(400,{'error':str(exc)})
  except RuntimeError as exc:self.respond(409 if 'Another project' in str(exc) else 503,{'error':str(exc)})
  except Exception as exc:self.respond(500,{'error':str(exc)})

if __name__=='__main__':
 server=ThreadingHTTPServer(('127.0.0.1',8001),Handler)
 server.daemon_threads=True
 print('Local speech API on http://127.0.0.1:8001',flush=True)
 server.serve_forever()
