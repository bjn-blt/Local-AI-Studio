'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');

// Source-level DOM fixtures only. No browser, real iframe navigation, model
// reads, GPU work, task submission, service mutation or UI automation.
class Classes{
  constructor(){this.values=new Set();}
  contains(value){return this.values.has(value);}
  add(...values){for(const value of values)this.values.add(value);}
  remove(...values){for(const value of values)this.values.delete(value);}
  toggle(value){if(this.values.has(value)){this.values.delete(value);return false;}this.values.add(value);return true;}
}
class Element{
  constructor(tag='div',id=''){this.tagName=tag.toUpperCase();this.id=id;this.children=[];this.parentNode=null;this.attributes=new Map();this.classList=new Classes();this.className='';this.value='';this._text='';this._src='';this.disabled=false;this.hidden=false;this.dataset={};this.onload=null;this.removedSources=0;}
  append(...values){for(const value of values){if(value.parentNode)value.remove();value.parentNode=this;this.children.push(value);}}
  replaceChildren(...values){for(const value of this.children)value.parentNode=null;this.children=[];this._text='';this.append(...values);}
  set textContent(value){this.replaceChildren();this._text=String(value);}
  get textContent(){return this._text+this.children.map(value=>value.textContent).join('');}
  set innerHTML(_value){throw Error('Graph metadata must remain literal text.');}
  set src(value){this._src=String(value);this.attributes.set('src',this._src);}
  get src(){return this._src;}
  setAttribute(name,value){this.attributes.set(name,String(value));}
  removeAttribute(name){this.attributes.delete(name);if(name==='src'){this._src='';this.removedSources++;}}
  remove(){if(this.parentNode){this.parentNode.children.splice(this.parentNode.children.indexOf(this),1);this.parentNode=null;}}
}
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function deferred(){let resolve;const promise=new Promise(done=>{resolve=done;});return {promise,resolve};}
function model(id='piper-model',name='Piper model',components=[{role:'voice',path:'models/voice.onnx',bytes:1024}]){return {id,name,installed:true,enabled:true,components};}
function info(id='piper-model',role='voice'){return {url:'/model-viewer/'+encodeURIComponent(id)+'/'+encodeURIComponent(role)+'/',bytes:1024};}
async function fixture({search='',models=[model(),model('kitten-model','Kitten model')],route=()=>undefined}={}){
  const ids=['graph-model','graph-component','graph-workspace','graph-frame-host','graph-status','graph-empty','graph-empty-title','graph-empty-detail','graph-title','graph-load','graph-unload','graph-focus','graph-fullscreen'];
  const nodes=Object.fromEntries(ids.map(id=>[id,new Element(id.includes('model')||id.includes('component')?'select':'div',id)]));
  nodes['graph-frame-host'].append(nodes['graph-empty']);nodes['graph-focus'].textContent='Focus mode';nodes['graph-fullscreen'].textContent='Fullscreen';
  const commands=['zoom-out','zoom-in','actual-size','find','properties'].map(command=>{const node=new Element('button');node.dataset.graphCommand=command;node.disabled=true;return node;});
  const rootHandlers=new Map(),documentHandlers=new Map(),timers=new Map(),created=[],calls=[],history=[],canvases=[];let timerId=0;
  const document={documentElement:new Element('html'),fullscreenElement:null,getElementById:id=>nodes[id],querySelectorAll:selector=>{assert.equal(selector,'[data-graph-command]');return commands;},
    createElement:tag=>{const value=new Element(tag);if(tag==='iframe'){value.contentWindow={};value.contentDocument={body:new Element('body'),getElementById:id=>id==='message-text'?value.messageNode:null};value.messageNode=new Element('div');}created.push(value);return value;},
    addEventListener(name,handler){documentHandlers.set(name,handler);},async exitFullscreen(){document.fullscreenElement=null;documentHandlers.get('fullscreenchange')?.();}};
  nodes['graph-workspace'].requestFullscreen=async()=>{document.fullscreenElement=nodes['graph-workspace'];documentHandlers.get('fullscreenchange')?.();};
  const context=vm.createContext({document,URLSearchParams,AbortController,StudioStructureCanvas:{mount(host,options){
    const node=new Element('section'),controller=new AbortController(),actions=[],target={zoom:0.75};host.append(node);
    const canvas={host,options,node,controller,actions,target,disposed:false,data:null};canvases.push(canvas);
    const api={zoomIn(){actions.push('zoomIn');target.zoom*=1.1;},zoomOut(){actions.push('zoomOut');target.zoom*=0.9;},resetZoom(){actions.push('resetZoom');target.zoom=1;},find(){actions.push('find');},showModelProperties(){actions.push('showModelProperties');},dispose(){canvas.disposed=true;actions.push('dispose');controller.abort();node.remove();}};
    api.ready=Promise.resolve().then(()=>options.load({parent:options.initialParent||'',offset:0,limit:48,query:'',signal:controller.signal})).then(data=>{canvas.data=data;});canvas.api=api;return api;
  }},location:{search},history:{replaceState(...args){history.push(args);}},
    setInterval(callback){const id=++timerId;timers.set(id,callback);return id;},clearInterval(id){timers.delete(id);},
    addEventListener(name,handler){rootHandlers.set(name,handler);},
    fetch:async(url,options={})=>{assert.ok(!options.method||options.method==='GET','The graph screen is read-only.');assert.ok(url==='/model-catalog'||/^\/models\/[^/]+\/(viewer|canvas)\?/.test(url),'Only catalog and bounded local metadata APIs may be called.');const call={url,options};calls.push(call);let result=await route(call);if(result===undefined){if(url==='/model-catalog')result={models};else{const parsed=new URL(url,'http://fixture.local');const id=decodeURIComponent(parsed.pathname.split('/')[2]),role=parsed.searchParams.get('role');result=parsed.pathname.endsWith('/canvas')?{kind:role?'containment':'manifest',title:id,description:'Registered metadata fixture',nodes:[],edges:[],breadcrumbs:[],total:0,offset:0,limit:48,details:{}}:info(id,role);}}return result?.http?{ok:result.ok,json:async()=>result.value}:{ok:true,json:async()=>result};}});
  vm.runInContext(fs.readFileSync(path.resolve(__dirname,'../control-panel/model-graph.js'),'utf8'),context);
  await tick();
  return {nodes,commands,document,created,calls,history,timers,canvases,
    node:id=>nodes['graph-'+id],command:name=>commands.find(value=>value.dataset.graphCommand===name),frames:()=>created.filter(value=>value.tagName==='IFRAME'),
    async click(id){await nodes['graph-'+id].onclick();await tick();},
    async select(id,value){nodes['graph-'+id].value=value;await nodes['graph-'+id].onchange();await tick();},
    pulse(){for(const callback of [...timers.values()])callback();},
    emitRoot(name,event={}){rootHandlers.get(name)?.(event);},emitDocument(name,event={}){documentHandlers.get(name)?.(event);},
    ready(frame=this.frames().at(-1)){const actions=[],target={zoom:0.75};const view={model:{format:'ONNX'},target,zoomIn(){actions.push('zoomIn');target.zoom*=1.1;},zoomOut(){actions.push('zoomOut');target.zoom*=0.9;},resetZoom(){actions.push('resetZoom');target.zoom=1;},find(){actions.push('find');},showModelProperties(){actions.push('showModelProperties');},dispose(){actions.push('dispose');}};frame.contentWindow.__view__=view;frame.contentDocument.body.classList.add('default');this.pulse();return {view,actions,target};}
  };
}

test('a plain page lists every installed registered model but loads only after an explicit click',async()=>{
  const view=await fixture({models:[model(),model('weights','Weights',[{role:'weights',path:'model.safetensors',bytes:512}]),model('huge','Huge',[{role:'voice',path:'huge.onnx',bytes:385*1024**2}]),{...model('disabled','Disabled but installed',[{role:'weights',path:'model.gguf',bytes:512}]),enabled:false},{...model('missing','Missing'),installed:false},model('import-validation-test','Diagnostic')]});
  assert.equal(view.node('model').children.length,4);assert.ok(view.node('model').children.some(option=>option.value==='disabled'));assert.deepEqual(view.node('component').children.map(option=>option.value),['','voice']);assert.equal(view.calls.length,1);assert.equal(view.frames().length,0);
  await view.select('component','voice');await view.click('load');assert.equal(view.calls.length,2);const frame=view.frames()[0];assert.equal(frame.src,'/model-viewer/piper-model/voice/');assert.equal(frame.attributes.get('sandbox'),'allow-scripts allow-same-origin');assert.equal(frame.attributes.get('allow'),'fullscreen');assert.equal(frame.allowFullscreen,true);assert.equal(frame.referrerPolicy,'no-referrer');assert.equal(view.node('empty').hidden,true);
  assert.equal(view.history.at(-1)[2],'/model-graph?model=piper-model&component=voice');view.emitRoot('pagehide');
});

test('only a validated model query automatically loads its selected component or model overview',async()=>{
  const valid=await fixture({search:'?model=kitten-model&component=voice'});assert.equal(valid.frames().length,1);assert.equal(valid.frames()[0].src,'/model-viewer/kitten-model/voice/');valid.emitRoot('pagehide');
  const root=await fixture({search:'?model=piper-model'});assert.equal(root.frames().length,0);assert.equal(root.canvases.length,1);assert.equal(root.canvases[0].options.modelId,'piper-model');assert.equal(root.canvases[0].options.role,'');assert.equal(root.canvases[0].data.kind,'manifest');root.emitRoot('pagehide');
  for(const search of ['?component=voice','?model=unknown&component=voice','?model=piper-model&component=other','?model=piper-model&model=kitten-model&component=voice','?model=piper-model&component=voice&url=https://untrusted.invalid']){const view=await fixture({search});assert.equal(view.frames().length,0,search);assert.equal(view.calls.length,1,search);view.emitRoot('pagehide');}
});

test('an unexpected or external viewer address is rejected before creating an iframe',async()=>{
  for(const url of ['https://untrusted.invalid/model','/model-viewer/other/voice/','/model-viewer/piper-model/voice/?url=x','//localhost:8002/model-viewer/piper-model/voice/']){const view=await fixture({route:call=>call.url.includes('/viewer?')?{url,bytes:1024}:undefined});await view.select('component','voice');await view.click('load');assert.equal(view.frames().length,0);assert.match(view.node('status').textContent,/unexpected local address/);assert.equal(view.node('load').disabled,false);view.emitRoot('pagehide');}
});

test('changing selection aborts a stale preflight and its late response cannot mount a graph',async()=>{
  const pending=deferred();const view=await fixture({route:call=>call.url.includes('/viewer?')?pending.promise:undefined});await view.select('component','voice');const loading=view.click('load');await tick();const request=view.calls.at(-1);assert.equal(request.options.signal.aborted,false);
  await view.select('model','kitten-model');assert.equal(request.options.signal.aborted,true);pending.resolve(info());await loading;assert.equal(view.frames().length,0);assert.equal(view.node('model').value,'kitten-model');assert.match(view.node('status').textContent,/Click Load graph/);view.emitRoot('pagehide');
});

test('Unload aborts a pending preflight without mounting its late response',async()=>{
  const pending=deferred();const view=await fixture({route:call=>call.url.includes('/viewer?')?pending.promise:undefined});await view.select('component','voice');const loading=view.click('load');await tick();const request=view.calls.at(-1);await view.click('unload');assert.equal(request.options.signal.aborted,true);pending.resolve(info());await loading;assert.equal(view.frames().length,0);assert.equal(view.node('title').textContent,'No graph loaded');assert.match(view.node('status').textContent,/Graph unloaded/);view.emitRoot('pagehide');
});

test('commands wait for successful layout then call the fixed actual Netron view methods',async()=>{
  const view=await fixture();await view.select('component','voice');await view.click('load');const frame=view.frames()[0];const loading={model:{format:'ONNX'},target:null,find(){throw Error('Not ready');}};frame.contentWindow.__view__=loading;frame.contentDocument.body.classList.add('default');view.pulse();assert.ok(view.commands.every(value=>value.disabled));view.command('find').onclick();assert.match(view.node('status').textContent,/Wait for the graph layout/);
  const runtime=view.ready(frame);assert.ok(view.commands.every(value=>!value.disabled));for(const command of ['zoom-in','zoom-out','actual-size','find','properties'])view.command(command).onclick();assert.deepEqual(runtime.actions,['zoomIn','zoomOut','resetZoom','find','showModelProperties']);assert.equal(runtime.target.zoom,1);
  runtime.view.target=null;view.pulse();assert.ok(view.commands.every(value=>value.disabled));view.command('find').onclick();assert.equal(runtime.actions.length,5);view.emitRoot('pagehide');
});

test('Netron alert and fatal message screens disable controls and display bounded literal errors',async()=>{
  for(const classes of [['alert'],['welcome','message']]){const view=await fixture();await view.select('component','voice');await view.click('load');const frame=view.frames()[0],runtime=view.ready(frame);frame.contentDocument.body.classList.add(...classes);frame.messageNode.textContent='<img src=x onerror=bad> '+ 'x'.repeat(500);view.pulse();assert.ok(view.commands.every(value=>value.disabled));assert.equal(view.node('status').className,'error');assert.equal(view.node('status').textContent.length,350);assert.ok(view.node('status').textContent.startsWith('<img'));view.command('find').onclick();assert.deepEqual(runtime.actions,[]);view.emitRoot('pagehide');}
});

test('Unload disposes the viewer and removes its source, frame and monitoring interval',async()=>{
  const view=await fixture();await view.select('component','voice');await view.click('load');const frame=view.frames()[0],runtime=view.ready(frame),onload=frame.onload,request=view.calls.at(-1);assert.equal(view.timers.size,1);await view.click('unload');assert.deepEqual(runtime.actions,['dispose']);assert.equal(frame.src,'');assert.equal(frame.parentNode,null);assert.equal(frame.onload,null);assert.equal(frame.removedSources,1);assert.equal(request.options.signal.aborted,true);assert.equal(view.timers.size,0);assert.ok(view.commands.every(value=>value.disabled));onload();assert.match(view.node('status').textContent,/Graph unloaded/);view.emitRoot('pagehide');
});

test('fullscreen enters and exits without replacing the iframe, its address or its zoom target',async()=>{
  const view=await fixture();await view.select('component','voice');await view.click('load');const frame=view.frames()[0],runtime=view.ready(frame),address=frame.src,target=runtime.view.target;await view.click('fullscreen');assert.equal(view.document.fullscreenElement,view.node('workspace'));assert.equal(view.node('fullscreen').textContent,'Exit fullscreen');assert.equal(view.frames().length,1);assert.equal(frame.src,address);assert.equal(runtime.view.target,target);assert.equal(target.zoom,0.75);assert.deepEqual(runtime.actions,[]);
  // Escape is represented by the browser's fullscreenchange notification.
  view.document.fullscreenElement=null;view.emitDocument('fullscreenchange');assert.equal(view.node('fullscreen').textContent,'Fullscreen');await view.click('fullscreen');await view.click('fullscreen');assert.equal(view.document.fullscreenElement,null);assert.equal(frame.src,address);assert.equal(view.frames().length,1);view.emitRoot('pagehide');
});

test('rejected or unavailable native fullscreen falls back to focus mode while retaining the graph',async()=>{
  for(const supported of [true,false]){const view=await fixture();await view.select('component','voice');await view.click('load');const frame=view.frames()[0],runtime=view.ready(frame);view.node('workspace').requestFullscreen=supported?async()=>{throw Error('Browser denied fullscreen');}:undefined;await view.click('fullscreen');assert.equal(view.document.documentElement.classList.contains('graph-focus'),true);assert.equal(view.node('focus').ariaPressed,'true');assert.equal(view.node('focus').textContent,'Exit focus mode');assert.match(view.node('status').textContent,/Focus mode fills this window/);await view.click('fullscreen');assert.equal(view.document.documentElement.classList.contains('graph-focus'),true);assert.equal(view.frames()[0],frame);assert.equal(runtime.target.zoom,0.75);assert.deepEqual(runtime.actions,[]);await view.click('focus');assert.equal(view.document.documentElement.classList.contains('graph-focus'),false);view.emitRoot('pagehide');}
});

test('pagehide aborts metadata and disposes the current frame; restored pages do not retain a stale graph',async()=>{
  const view=await fixture();await view.select('component','voice');await view.click('load');const frame=view.frames()[0],runtime=view.ready(frame);view.emitRoot('pagehide');assert.ok(view.calls.every(call=>call.options.signal.aborted));assert.deepEqual(runtime.actions,['dispose']);assert.equal(frame.parentNode,null);assert.equal(frame.src,'');assert.equal(view.timers.size,0);view.emitRoot('pageshow',{persisted:true});assert.match(view.node('status').textContent,/Graph unloaded/);assert.equal(view.frames().length,1);assert.equal(view.frames()[0].parentNode,null);
});

test('untrusted model captions are literal text and command names cannot dispatch arbitrary methods',async()=>{
  const view=await fixture({models:[model('piper-model','<img src=x onerror=bad>')]});assert.equal(view.node('model').children[0].textContent,'<img src=x onerror=bad>');await view.select('component','voice');await view.click('load');const frame=view.frames()[0],runtime=view.ready(frame);assert.equal(frame.title,'<img src=x onerror=bad> · Netron graph');let ran=false;runtime.view.destroyEverything=()=>{ran=true;};const command=view.command('find');command.dataset.graphCommand='destroyEverything';command.onclick();assert.equal(ran,false);assert.ok(view.calls.every(call=>call.url==='/model-catalog'||call.url.includes('/viewer?')));view.emitRoot('pagehide');
});


test('GGUF, Safetensors, opaque checkpoints and oversized ONNX components use bounded metadata canvases',async()=>{
  for(const [file,kind] of [['model.gguf','containment'],['model.safetensors','containment'],['model.pt','manifest'],['model.pth','manifest'],['pytorch_model.bin','manifest'],['large.onnx','manifest']]){
    const bytes=file==='large.onnx'?385*1024**2:512;
    const view=await fixture({models:[model('stored-model','Stored model',[{role:'weights',path:'models/'+file,bytes}])],route:call=>call.url.includes('/canvas?')?{kind,title:'Stored structure',description:kind==='containment'?'Containment, not execution':'Registered manifest, no pickle read',nodes:[],edges:[],breadcrumbs:[],total:0,offset:0,limit:48,details:{}}:undefined});
    assert.equal(view.node('model').children.length,1,file);assert.equal(view.frames().length,0);assert.equal(view.canvases.length,0);
    await view.select('component','weights');await view.click('load');
    assert.equal(view.canvases.length,1,file);assert.equal(view.frames().length,0,file);const canvas=view.canvases[0];
    assert.equal(canvas.options.modelId,'stored-model');assert.equal(canvas.options.role,'weights');assert.equal(canvas.data.kind,kind);assert.equal(canvas.node.parentNode,view.node('frame-host'));
    assert.ok(view.calls.every(call=>!call.url.includes('/viewer?')&&!call.url.includes('/model-viewer/')),file+' must never reach the ONNX file-serving API');
    const endpoint=new URL(view.calls.at(-1).url,'http://fixture.local');assert.equal(endpoint.pathname,'/models/stored-model/canvas');assert.equal(endpoint.searchParams.get('role'),'weights');assert.equal(endpoint.searchParams.get('limit'),'48');
    assert.ok(view.commands.every(command=>!command.disabled));for(const name of ['zoom-in','zoom-out','actual-size','find','properties'])view.command(name).onclick();assert.deepEqual(canvas.actions,['zoomIn','zoomOut','resetZoom','find','showModelProperties']);
    view.emitRoot('pagehide');assert.equal(canvas.disposed,true);assert.equal(canvas.node.parentNode,null);
  }
});

test('an installed pipeline without weight files loads its declared component overview',async()=>{
  const view=await fixture({models:[model('video-pipeline','Video pipeline',[])],route:call=>call.url.includes('/canvas?')?{kind:'pipeline',title:'Video pipeline',description:'Declared pipeline stages',nodes:[{id:'planning',label:'Planning'}],edges:[],breadcrumbs:[],total:1,offset:0,limit:48,details:{}}:undefined});
  assert.equal(view.node('model').children.length,1);assert.equal(view.node('load').disabled,false);assert.equal(view.node('component').value,'');
  await view.click('load');assert.equal(view.canvases[0].data.kind,'pipeline');assert.equal(view.canvases[0].options.role,'');assert.equal(view.frames().length,0);assert.ok(view.calls.every(call=>call.url==='/model-catalog'||call.url.includes('/canvas?')));
  assert.equal(view.history.at(-1)[2],'/model-graph?model=video-pipeline');view.emitRoot('pagehide');
});

test('changing a model disposes its pending metadata canvas and ignores a late response',async()=>{
  const pending=deferred();const view=await fixture({models:[model('stored','Stored',[{role:'weights',path:'model.gguf',bytes:512}]),model()],route:call=>call.url.includes('/canvas?')?pending.promise:undefined});
  const loading=view.click('load');await tick();const canvas=view.canvases[0],request=view.calls.at(-1);assert.equal(request.options.signal.aborted,false);
  await view.select('model','piper-model');assert.equal(canvas.disposed,true);assert.equal(request.options.signal.aborted,true);assert.equal(canvas.node.parentNode,null);
  pending.resolve({kind:'manifest',title:'Late old model',nodes:[],edges:[],total:0,offset:0,limit:48});await loading;
  assert.equal(view.node('model').value,'piper-model');assert.equal(view.frames().length,0);assert.equal(view.canvases.length,1);assert.equal(canvas.node.parentNode,null);assert.ok(view.commands.every(command=>command.disabled));assert.ok(!view.node('status').textContent.includes('Late old model'));view.emitRoot('pagehide');
});

test('Unload cancels a pending metadata canvas without restoring it after its response',async()=>{
  const pending=deferred();const view=await fixture({models:[model('stored','Stored',[{role:'weights',path:'model.safetensors',bytes:512}])],route:call=>call.url.includes('/canvas?')?pending.promise:undefined});
  const loading=view.click('load');await tick();const canvas=view.canvases[0],request=view.calls.at(-1);await view.click('unload');assert.equal(canvas.disposed,true);assert.equal(request.options.signal.aborted,true);assert.equal(canvas.node.parentNode,null);
  pending.resolve({kind:'manifest',title:'Late old model',nodes:[],edges:[],total:0,offset:0,limit:48});await loading;assert.equal(view.node('title').textContent,'No graph loaded');assert.match(view.node('status').textContent,/Graph unloaded/);assert.ok(view.commands.every(command=>command.disabled));view.emitRoot('pagehide');
});

test('metadata fullscreen and focus retain the same canvas, zoom target and fetched data',async()=>{
  const view=await fixture({models:[model('stored','Stored',[{role:'weights',path:'model.gguf',bytes:512}])]});await view.click('load');const canvas=view.canvases[0],target=canvas.target,data=canvas.data,requests=view.calls.length;
  await view.click('fullscreen');assert.equal(view.document.fullscreenElement,view.node('workspace'));assert.equal(view.canvases.length,1);assert.equal(canvas.target,target);assert.equal(canvas.data,data);assert.equal(target.zoom,0.75);assert.deepEqual(canvas.actions,[]);assert.equal(view.calls.length,requests);
  await view.click('fullscreen');await view.click('focus');assert.equal(view.document.documentElement.classList.contains('graph-focus'),true);assert.equal(canvas.node.parentNode,view.node('frame-host'));assert.equal(view.frames().length,0);assert.equal(view.calls.length,requests);
  view.emitRoot('pagehide');assert.equal(canvas.disposed,true);assert.ok(view.calls.every(call=>call.options.signal.aborted));assert.equal(view.canvases.length,1);assert.deepEqual(canvas.actions,['dispose']);
});

test('an error reading metadata leaves no active canvas and never falls back to model execution',async()=>{
  const view=await fixture({models:[model('stored','Stored',[{role:'weights',path:'model.pt',bytes:512}])],route:call=>call.url.includes('/canvas?')?{http:true,ok:false,value:{error:'Registered component changed'}}:undefined});
  await view.click('load');assert.match(view.node('status').textContent,/Registered component changed/);assert.equal(view.node('load').disabled,false);assert.ok(view.commands.every(command=>command.disabled));assert.equal(view.frames().length,0);assert.ok(view.canvases.every(canvas=>canvas.disposed));assert.ok(view.calls.every(call=>call.url==='/model-catalog'||call.url.includes('/canvas?')));view.emitRoot('pagehide');
});


test('a validated tensor-group link selects only its registered component and bounded group metadata',async()=>{
  const stored=model('stored','Stored',[{role:'weights',path:'model.safetensors',bytes:512}]),parent='encoder/layers + special?';
  const view=await fixture({models:[stored],search:'?'+new URLSearchParams({model:'stored',component:'weights',parent})});
  assert.equal(view.canvases.length,1);assert.equal(view.frames().length,0);const endpoint=new URL(view.calls.at(-1).url,'http://fixture.local');assert.equal(endpoint.searchParams.get('parent'),parent);assert.equal(endpoint.searchParams.get('limit'),'48');
  view.emitRoot('pagehide');
  for(const search of ['?model=stored&parent=encoder','?model=stored&component=weights&parent=a&parent=b','?model=stored&component=weights&parent='+'x'.repeat(2049)]){
    const invalid=await fixture({models:[stored],search});assert.equal(invalid.calls.length,1);assert.equal(invalid.canvases.length,0);assert.equal(invalid.frames().length,0);assert.equal(invalid.node('status').className,'error');invalid.emitRoot('pagehide');
  }
});

test('component-map navigation opens only installed registered targets and disposes the prior canvas',async()=>{
  const view=await fixture({models:[model('pipeline','Pipeline',[]),model()]});await view.click('load');const canvas=view.canvases[0];
  canvas.options.onNavigate({modelId:'unregistered',role:'voice'});await tick();assert.equal(canvas.disposed,false);assert.equal(view.canvases.length,1);assert.equal(view.frames().length,0);
  canvas.options.onNavigate({modelId:'piper-model',role:'not-registered'});await tick();assert.equal(canvas.disposed,false);assert.equal(view.frames().length,0);
  canvas.options.onNavigate({modelId:'piper-model',role:'voice'});await tick();assert.equal(canvas.disposed,true);assert.equal(view.node('model').value,'piper-model');assert.equal(view.node('component').value,'voice');assert.equal(view.frames().length,1);assert.equal(view.frames()[0].src,'/model-viewer/piper-model/voice/');
  canvas.options.onNavigate({modelId:'pipeline'});await tick();assert.equal(view.frames().length,1,'A disposed canvas must not navigate the new view');view.emitRoot('pagehide');
});
