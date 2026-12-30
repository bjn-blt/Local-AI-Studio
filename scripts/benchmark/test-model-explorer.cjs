const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');

// Source-level DOM only: no browser, model files, iframe navigation or inference.
class Element{
  constructor(tag){this.tagName=tag.toUpperCase();this.children=[];this.parentNode=null;this.className='';this.style={};this.attributes=new Map();this.value='';this.hidden=false;this.disabled=false;this._text='';this._src='';this.removedSources=0;}
  append(...nodes){for(const node of nodes){if(node.parentNode)node.remove();node.parentNode=this;this.children.push(node);}}
  replaceChildren(...nodes){for(const child of this.children)child.parentNode=null;this.children=[];this._text='';this.append(...nodes);}
  set textContent(value){this.replaceChildren();this._text=String(value);}
  get textContent(){return this._text+this.children.map(node=>node.textContent).join('');}
  set innerHTML(_value){throw Error('Untrusted metadata must not be parsed as HTML');}
  set src(value){this._src=String(value);this.attributes.set('src',this._src);}
  get src(){return this._src;}
  setAttribute(name,value){this.attributes.set(name,String(value));}
  removeAttribute(name){this.attributes.delete(name);if(name==='src'){this._src='';this.removedSources++;}}
  remove(){if(this.parentNode){this.parentNode.children.splice(this.parentNode.children.indexOf(this),1);this.parentNode=null;}}
}
function descendants(root,predicate){return root.children.flatMap(node=>[...(predicate(node)?[node]:[]),...descendants(node,predicate)]);}
const byTag=(root,tag)=>descendants(root,node=>node.tagName===tag.toUpperCase());
const byClass=(root,name)=>descendants(root,node=>node.className.split(' ').includes(name));
const button=(root,title)=>byTag(root,'button').find(node=>node.textContent===title);
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function deferred(){let resolve;const promise=new Promise(done=>{resolve=done});return {promise,resolve};}
function component(format='safetensors',role='model'){return {role,format,supported:true,tensor_count:200,stored_parameters:4096,stored_tensor_bytes:16384,dtypes:{F32:200},integrity:{check:'fixture metadata only'}};}
function overview(id='small-model',format='safetensors'){return {model_id:id,name:id,components:[component(format)],scope:'Stored metadata fixture'};}
function page(items,offset=0,limit=48,total=items.length){return {items,offset,limit,total};}
function tensor(name){return {name,shape:[2,4],dtype:'F32',parameters:8,bytes:32};}
function group(id,name=id.split('/').at(-1),has_children=true){return {id,name,kind:has_children?'group':'tensor',has_children,tensor_count:3,parameters:24,bytes:96};}
async function fixture({models=[{id:'small-model',name:'Small model'}],format='safetensors',route=()=>undefined}={}){
  const created=[],calls=[],changes=[],timers=new Map();let timerId=0;
  const document={createElement:tag=>{const element=new Element(tag);created.push(element);return element;},querySelector(){throw Error('The explorer must not access the create form');}};
  const context=vm.createContext({document,URLSearchParams,AbortController,
    setTimeout(callback){const id=++timerId;timers.set(id,callback);return id;},clearTimeout(id){timers.delete(id);},
    fetch:async(url,options={})=>{
      assert.ok(!options.method||options.method==='GET','metadata requests must be read-only');
      const parsed=new URL(url,'http://fixture.local');const call={url,parsed,options};calls.push(call);
      let value=await route(call);
      if(value===undefined){
        const identifier=decodeURIComponent(parsed.pathname.split('/')[2]||'small-model');
        if(parsed.pathname.endsWith('/structure'))value=overview(identifier,format);
        else if(parsed.pathname.endsWith('/hierarchy'))value=page([],Number(parsed.searchParams.get('offset')),48);
        else if(parsed.pathname.endsWith('/tensors'))value=page([],Number(parsed.searchParams.get('offset')),80);
        else if(parsed.pathname.endsWith('/viewer'))value={url:'/model-viewer/'+encodeURIComponent(identifier)+'/'+encodeURIComponent(parsed.searchParams.get('role'))+'/',bytes:1024};
        else throw Error('Unexpected metadata endpoint: '+url);
      }
      return {ok:true,json:async()=>value};
    }});
  vm.runInContext(fs.readFileSync(path.resolve(__dirname,'../control-panel/model-explorer.js'),'utf8'),context);
  const container=new Element('div'),draft=new Element('textarea');draft.value='My unchanged task draft';
  context.StudioExplorer.mount(container,{catalog:{models},modelId:models[0]?.id,onModelChange:id=>changes.push(id)});
  await tick();
  return {api:context.StudioExplorer,container,draft,created,calls,changes,
    model:()=>byTag(container,'select').find(node=>node.ariaLabel==='Model to explore'),
    component:()=>byTag(container,'select').find(node=>node.ariaLabel==='Component to explore'),
    async timers(){const callbacks=[...timers.values()];timers.clear();for(const callback of callbacks)callback();await tick();},
    callsTo:action=>calls.filter(call=>call.parsed.pathname.endsWith('/'+action))};
}

test('untrusted model and tensor names stay literal text and exploration leaves the task form alone',async()=>{
  const malicious='<img src=x onerror="globalThis.compromised=true">';
  const view=await fixture({models:[{id:'small-model',name:malicious}],route:call=>{
    if(call.parsed.pathname.endsWith('/hierarchy'))return page([group('literal',malicious,false)]);
    if(call.parsed.pathname.endsWith('/tensors'))return page([tensor(malicious)],0,80);
  }});
  assert.equal(view.model().children[0].textContent,malicious);
  assert.ok(view.container.textContent.includes(malicious));
  button(view.container,'Tensor table').onclick();await tick();
  assert.equal(byClass(view.container,'explorer-tensor-name')[0].textContent,malicious);
  assert.equal(view.created.some(node=>['IMG','SCRIPT'].includes(node.tagName)),false);
  assert.equal(view.draft.value,'My unchanged task draft');
  assert.ok(view.calls.every(call=>call.parsed.pathname.startsWith('/models/')));
});

test('tensor pages and debounced searches are bounded and stale search responses cannot replace newer rows',async()=>{
  const old=deferred();
  const view=await fixture({route:call=>{
    if(!call.parsed.pathname.endsWith('/tensors'))return;
    const offset=Number(call.parsed.searchParams.get('offset')),query=call.parsed.searchParams.get('query');
    if(query==='older')return old.promise;
    return page([tensor(query==='latest'?'Latest search result':'Page '+offset)],offset,80,query?1:161);
  }});
  button(view.container,'Tensor table').onclick();await tick();
  assert.equal(view.callsTo('tensors').at(-1).parsed.searchParams.get('limit'),'80');
  const firstPrevious=button(view.container,'Previous');assert.equal(firstPrevious.disabled,true);
  button(view.container,'Next').onclick();await tick();
  assert.equal(view.callsTo('tensors').at(-1).parsed.searchParams.get('offset'),'80');
  assert.ok(view.container.textContent.includes('Page 80'));
  button(view.container,'Previous').onclick();await tick();
  assert.equal(view.callsTo('tensors').at(-1).parsed.searchParams.get('offset'),'0');
  const search=byTag(view.container,'input').find(node=>node.type==='search');
  search.value='older';search.oninput();await view.timers();
  search.value='latest';search.oninput();await view.timers();
  assert.ok(view.container.textContent.includes('Latest search result'));
  old.resolve(page([tensor('Stale result')],0,80,1));await tick();
  assert.ok(!view.container.textContent.includes('Stale result'));
  assert.equal(view.callsTo('tensors').at(-1).parsed.searchParams.get('query'),'latest');
  assert.equal(view.callsTo('tensors').at(-1).parsed.searchParams.get('offset'),'0');
  view.api.destroy();
});

test('hierarchy drill and Up one group retain slash-separated parent paths',async()=>{
  const view=await fixture({route:call=>{
    if(!call.parsed.pathname.endsWith('/hierarchy'))return;
    const parent=call.parsed.searchParams.get('parent');
    const next={'':group('encoder'),'encoder':group('encoder/layers'),'encoder/layers':group('encoder/layers/0'),'encoder/layers/0':group('encoder/layers/0/weight','weight',false)}[parent];
    return page(next?[next]:[]);
  }});
  for(const name of ['encoder','layers','0']){const node=byClass(view.container,'explorer-layer').find(item=>item.children[0].textContent===name);assert.equal(node.tagName,'BUTTON');node.onclick();await tick();}
  assert.equal(view.callsTo('hierarchy').at(-1).parsed.searchParams.get('parent'),'encoder/layers/0');
  button(view.container,'Up one group').onclick();await tick();
  assert.equal(view.callsTo('hierarchy').at(-1).parsed.searchParams.get('parent'),'encoder/layers');
  assert.equal(view.callsTo('hierarchy').at(-1).parsed.searchParams.get('limit'),'48');
  button(view.container,'All layers').onclick();await tick();
  assert.equal(view.callsTo('hierarchy').at(-1).parsed.searchParams.get('parent'),'');
  view.api.destroy();
});

test('switching explored models aborts the prior request and ignores its late overview',async()=>{
  const old=deferred();
  const view=await fixture({models:[{id:'small-model',name:'Small model'},{id:'other-model',name:'Other model'}],route:call=>{
    if(call.parsed.pathname==='/models/small-model/structure')return old.promise;
    if(call.parsed.pathname==='/models/other-model/structure')return {...overview('other-model'),scope:'Current overview'};
  }});
  const first=view.callsTo('structure')[0];view.model().value='other-model';await view.model().onchange();await tick();
  assert.equal(first.options.signal.aborted,true);
  old.resolve({...overview('small-model'),scope:'Stale overview'});await tick();
  assert.equal(view.model().value,'other-model');assert.ok(view.container.textContent.includes('Current overview'));
  assert.ok(!view.container.textContent.includes('Stale overview'));assert.equal(view.draft.value,'My unchanged task draft');
  assert.deepEqual(view.changes,['small-model','other-model']);view.api.destroy();
});

test('ONNX graph loads only after a click and destroy removes the iframe and aborts pending metadata',async()=>{
  const operators=deferred();
  const view=await fixture({format:'onnx',route:call=>call.parsed.pathname.endsWith('/graph')?operators.promise:undefined});
  assert.equal(byTag(view.container,'iframe').length,0);
  button(view.container,'Computation graph').onclick();
  assert.equal(view.callsTo('viewer').length,0);assert.equal(byTag(view.container,'iframe').length,0);
  await button(view.container,'Open local graph').onclick();
  const frame=byTag(view.container,'iframe')[0];assert.ok(frame);
  assert.equal(frame.src,'/model-viewer/small-model/model/');assert.equal(frame.referrerPolicy,'no-referrer');
  assert.equal(frame.attributes.get('sandbox'),'allow-scripts allow-same-origin');
  await button(view.container,'Open local graph').onclick();assert.equal(view.callsTo('viewer').length,1);
  button(view.container,'Close graph').onclick();assert.equal(frame.src,'');assert.equal(frame.parentNode,null);
  await button(view.container,'Open local graph').onclick();const reopened=byTag(view.container,'iframe')[0];
  const pending=button(view.container,'Read operator list').onclick();const request=view.callsTo('graph')[0];
  view.api.destroy();assert.equal(reopened.src,'');assert.equal(reopened.parentNode,null);
  assert.equal(request.options.signal.aborted,true);assert.equal(byTag(view.container,'iframe').length,0);
  operators.resolve({nodes:['Late metadata must not render']});await pending;
  assert.ok(!view.container.textContent.includes('Late metadata must not render'));
});

test('an unexpected viewer URL never becomes an iframe source',async()=>{
  const view=await fixture({format:'onnx',route:call=>call.parsed.pathname.endsWith('/viewer')?{url:'https://untrusted.invalid/model',bytes:10}:undefined});
  button(view.container,'Computation graph').onclick();await button(view.container,'Open local graph').onclick();
  assert.equal(byTag(view.container,'iframe').length,0);assert.ok(view.container.textContent.includes('unexpected local address'));
  assert.equal(button(view.container,'Open local graph').disabled,false);view.api.destroy();
});

test('the standalone graph entry follows the explored ONNX component without fetching weights or editing the task',async()=>{
  const modelId='registered-model',role='decoder + output?';
  const view=await fixture({models:[{id:modelId,name:'Registered ONNX model'},{id:'other-model',name:'Other ONNX model'}],route:call=>{
    if(call.parsed.pathname.endsWith('/structure'))return {...overview(decodeURIComponent(call.parsed.pathname.split('/')[2]),'onnx'),components:[component('onnx','encoder'),component('onnx',role)]};
  }});
  button(view.container,'Computation graph').onclick();
  let link=byClass(view.container,'explorer-open-screen')[0];
  assert.ok(link,'ONNX graphs must have a dedicated screen entry');
  assert.equal(link.tagName,'A');assert.equal(link.textContent,'Open graph screen');
  let destination=new URL(link.href||link.attributes.get('href'),'http://127.0.0.1:8002');
  assert.equal(destination.pathname,'/model-graph');
  assert.equal(destination.searchParams.get('model'),modelId);
  assert.equal(destination.searchParams.get('component'),'encoder');
  assert.equal(link.target||link.attributes.get('target'),'_blank');assert.equal(link.rel||link.attributes.get('rel'),'noopener noreferrer');
  view.component().value=role;view.component().onchange();await tick();
  link=byClass(view.container,'explorer-open-screen')[0];
  destination=new URL(link.href||link.attributes.get('href'),'http://127.0.0.1:8002');
  assert.equal(destination.searchParams.get('model'),modelId);
  assert.equal(destination.searchParams.get('component'),role);
  assert.equal(destination.hash,'');
  view.model().value='other-model';await view.model().onchange();await tick();
  link=byClass(view.container,'explorer-open-screen')[0];
  destination=new URL(link.href||link.attributes.get('href'),'http://127.0.0.1:8002');
  assert.equal(destination.searchParams.get('model'),'other-model');
  assert.equal(destination.searchParams.get('component'),'encoder');
  assert.equal(view.callsTo('viewer').length,0,'opening the graph view must not prefetch the Netron model');
  assert.equal(byTag(view.container,'iframe').length,0);
  assert.equal(view.draft.value,'My unchanged task draft');
  assert.ok(view.calls.every(call=>call.parsed.pathname.startsWith('/models/')));
  view.api.destroy();
});

test('all checkpoint formats offer the registered structure canvas without pretending to be execution graphs',async()=>{
  for(const format of ['safetensors','gguf','pytorch']){
    const view=await fixture({format,route:call=>call.parsed.pathname.endsWith('/structure')?{...overview('small-model',format),components:[{...component(format),supported:format!=='pytorch'}]}:undefined});
    button(view.container,'Computation graph').onclick();
    const link=byClass(view.container,'explorer-open-screen')[0];assert.ok(link,format+' must remain accessible in the canvas');
    const destination=new URL(link.href||link.attributes.get('href'),'http://127.0.0.1:8002');
    assert.equal(destination.pathname,'/model-graph');assert.equal(destination.searchParams.get('model'),'small-model');assert.equal(destination.searchParams.get('component'),'model');
    assert.equal(link.target||link.attributes.get('target'),'_blank');assert.equal(link.rel||link.attributes.get('rel'),'noopener noreferrer');
    assert.equal(button(view.container,'Open local graph'),undefined,format);
    assert.match(view.container.textContent,/containment|manifest|not a recorded computation graph/i,format);
    assert.equal(view.callsTo('viewer').length,0);assert.equal(byTag(view.container,'iframe').length,0);assert.equal(view.draft.value,'My unchanged task draft');view.api.destroy();
  }
});

test('a registered pipeline without a weight component still offers its model-level canvas',async()=>{
  const view=await fixture({models:[{id:'video-pipeline',name:'Video pipeline'}],route:call=>call.parsed.pathname.endsWith('/structure')?{...overview('video-pipeline'),components:[],scope:'Registered pipeline manifest'}:undefined});
  button(view.container,'Computation graph').onclick();
  const link=byClass(view.container,'explorer-open-screen')[0];assert.ok(link,'A pipeline with no checkpoint still needs a model-level canvas entry');
  const destination=new URL(link.href||link.attributes.get('href'),'http://127.0.0.1:8002');
  assert.equal(destination.pathname,'/model-graph');assert.equal(destination.searchParams.get('model'),'video-pipeline');assert.equal(destination.searchParams.has('component'),false);
  assert.equal(view.callsTo('viewer').length,0);assert.equal(byTag(view.container,'iframe').length,0);assert.equal(view.draft.value,'My unchanged task draft');view.api.destroy();
});
