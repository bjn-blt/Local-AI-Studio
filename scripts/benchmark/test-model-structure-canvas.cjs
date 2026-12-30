'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');

// Plain source-level elements and event fixtures; no browser automation, model
// file reads, inference, network request or GPU allocation is performed here.
class Element{
  constructor(tag){this.tagName=tag;this.children=[];this.parentNode=null;this.attributes=new Map();this.listeners=new Map();this.className='';this._text='';this.hidden=false;this.value='';this.focused=false;const classes=new Set();this.classList={add:value=>classes.add(value),remove:value=>classes.delete(value),contains:value=>classes.has(value)};}
  append(...nodes){for(const node of nodes){node.remove();node.parentNode=this;this.children.push(node);}}
  replaceChildren(...nodes){for(const child of this.children)child.parentNode=null;this.children=[];this._text='';this.append(...nodes);}
  set textContent(value){this.replaceChildren();this._text=String(value);}
  get textContent(){return this._text+this.children.map(node=>node.textContent).join('');}
  set innerHTML(_){throw Error('Metadata must remain literal text.');}
  setAttribute(key,value){this.attributes.set(key,String(value));}
  getAttribute(key){return this.attributes.get(key);}
  remove(){if(this.parentNode){this.parentNode.children.splice(this.parentNode.children.indexOf(this),1);this.parentNode=null;}}
  addEventListener(name,fn){this.listeners.set(name,fn);}
  removeEventListener(name,fn){if(this.listeners.get(name)===fn)this.listeners.delete(name);}
  focus(){this.focused=true;}
  closest(selector){if(selector==='.structure-node'&&String(this.attributes.get('class')||this.className).split(' ').includes('structure-node'))return this;return this.parentNode?.closest(selector)||null;}
  getBoundingClientRect(){return {left:0,top:0,width:1000,height:720};}
  setPointerCapture(id){this.capture=id;}
  releasePointerCapture(){this.capture=null;}
}
function elements(parent,predicate){const result=[];for(const child of parent.children){if(predicate(child))result.push(child);result.push(...elements(child,predicate));}return result;}
const cls=(parent,name)=>elements(parent,node=>node.className===name||node.getAttribute('class')===name)[0];
const button=(parent,label)=>elements(parent,node=>node.tagName==='button'&&node.textContent===label)[0];
const renderedNodes=host=>elements(host,node=>String(node.getAttribute('class')||'').split(' ').includes('structure-node'));
const tick=()=>new Promise(resolve=>setImmediate(resolve));
function deferred(){let resolve;const promise=new Promise(done=>resolve=done);return {promise,resolve};}
function page(overrides={}){return {kind:'containment',title:'Text weights',description:'Connections show containment, never execution order.',parent:'',breadcrumbs:[{id:'',label:'Text weights'}],nodes:[{id:'model',label:'model',kind:'group',expandable:true,metadata:{tensor_count:12,parameters:300,bytes:600}},{id:'final_norm',label:'final_norm',kind:'tensor',metadata:{name:'final_norm.weight',dtype:'F16',shape:[12],parameters:12,bytes:24}}],edges:[{source:'@root',target:'model',label:'Contains'},{source:'@root',target:'final_norm',label:'Contains'}],total:2,offset:0,limit:48,details:{model_id:'text',role:'weights',format:'GGUF'},...overrides};}
function fixture({load=async()=>page(),initial,initialParent}={}){
  const host=new Element('div'),created=[],calls=[],messages=[],targets=[];
  const context=vm.createContext({document:{createElement:tag=>{const node=new Element(tag);created.push(node);return node;},createElementNS:(namespace,tag)=>{assert.equal(namespace,'http://www.w3.org/2000/svg');const node=new Element(tag);created.push(node);return node;}},AbortController});
  vm.runInContext(fs.readFileSync(path.resolve(__dirname,'../control-panel/model-structure-canvas.js'),'utf8'),context);
  const canvas=context.StudioStructureCanvas.mount(host,{load:args=>{calls.push(args);return load(args);},onStatus:(...args)=>messages.push(args),onNavigate:target=>targets.push(target),initial,initialParent});
  return {host,canvas,calls,messages,targets,created,cls:name=>cls(host,name),button:label=>button(host,label),nodes:()=>renderedNodes(host),node:label=>renderedNodes(host).find(node=>node.getAttribute('aria-label').startsWith(label+'.'))};
}

test('registered metadata loads through only the supplied read-only callback and renders real names',async()=>{
  const view=fixture();await view.canvas.ready;assert.equal(view.calls.length,1);assert.equal(view.calls[0].parent,'');assert.equal(view.calls[0].offset,0);assert.equal(view.calls[0].limit,48);assert.equal(view.calls[0].query,'');assert.equal(view.calls[0].signal.aborted,false);assert.equal(view.nodes().length,3);assert.match(view.host.textContent,/Text weights/);assert.match(view.host.textContent,/containment, never execution/);assert.ok(view.messages.at(-1)[0].includes('Stored tensor hierarchy'));assert.equal(view.messages.at(-1)[1],'ready');view.canvas.dispose();
});

test('an already admitted initial page does not cause another metadata request',async()=>{
  const view=fixture({initial:page()});await view.canvas.ready;assert.equal(view.calls.length,0);assert.equal(view.nodes().length,3);view.canvas.dispose();
});

test('an initial group prefix reaches the first metadata load without masquerading as preloaded page data',async()=>{
  const view=fixture({initialParent:'model/layers/12/self_attn'});await view.canvas.ready;assert.equal(view.calls.length,1);assert.equal(view.calls[0].parent,'model/layers/12/self_attn');assert.equal(view.calls[0].offset,0);assert.equal(view.calls[0].query,'');assert.equal(view.nodes().length,3);view.canvas.find();assert.match(view.cls('structure-find').textContent,/Find in model/);assert.match(view.cls('structure-find').textContent,/Name, shape or data type/);view.canvas.dispose();
});

test('tensor inspection exposes actual shapes, precision and bytes without opening a file',async()=>{
  const view=fixture();await view.canvas.ready;view.node('final_norm').onclick();assert.equal(view.cls('structure-inspector').hidden,false);const body=view.cls('structure-inspector-body');assert.match(body.textContent,/final_norm.weight/);assert.match(body.textContent,/F16/);assert.match(body.textContent,/12/);assert.equal(view.calls.length,1);view.button('Close').onclick();assert.equal(view.cls('structure-inspector').hidden,true);assert.equal(view.cls('structure-viewport').focused,true);view.canvas.dispose();
});

test('single click inspects a group while its explicit Open group action drills to its actual prefix',async()=>{
  const view=fixture();await view.canvas.ready;view.node('model').onclick();assert.equal(view.calls.length,1);view.button('Open group').onclick();await tick();assert.equal(view.calls.length,2);assert.equal(view.calls[1].parent,'model');assert.equal(view.calls[1].offset,0);assert.equal(view.calls[1].query,'');view.canvas.dispose();
});

test('double click and keyboard open targets select registered components instead of inventing layers',async()=>{
  const target={modelId:'music',role:'vae',parent:''},view=fixture({initial:page({kind:'manifest',nodes:[{id:'vae',label:'Audio decoder',kind:'component',target,metadata:{format:'PyTorch checkpoint'}}],edges:[{source:'@root',target:'vae'}]})});await view.canvas.ready;
  view.node('Audio decoder').ondblclick();assert.equal(view.targets.length,1);assert.equal(view.targets[0].modelId,'music');assert.equal(view.targets[0].role,'vae');let prevented=false,stopped=false;view.node('Audio decoder').onkeydown({key:'ArrowRight',preventDefault(){prevented=true;},stopPropagation(){stopped=true;}});assert.equal(view.targets.length,2);assert.equal(prevented,true);assert.equal(stopped,true);assert.equal(view.calls.length,0);view.canvas.dispose();
});

test('registered pipeline composition is explicitly labelled and breadcrumb targets route through the host',async()=>{
  const view=fixture({initial:page({kind:'pipeline',breadcrumbs:[{id:'',label:'All pipeline components',target:{modelId:'pipeline',role:''}}],nodes:[{id:'speech',label:'Speech stage',kind:'stage',target:{modelId:'kokoro',role:''},metadata:{task:'speech'}}],edges:[{source:'@root',target:'speech'}]})});await view.canvas.ready;assert.match(view.host.textContent,/Declared pipeline components/);assert.match(view.host.textContent,/Registered composition/);view.button('All pipeline components').onclick();assert.equal(view.targets[0].modelId,'pipeline');assert.equal(view.calls.length,0);view.canvas.dispose();
});

test('pagination remains bounded and preserves the current metadata location',async()=>{
  const view=fixture({load:async args=>page({total:105,offset:args.offset})});await view.canvas.ready;assert.equal(view.button('Previous').disabled,true);assert.equal(view.button('Next').disabled,false);view.button('Next').onclick();await tick();assert.equal(view.calls.at(-1).offset,48);assert.equal(view.button('Previous').disabled,false);view.button('Previous').onclick();await tick();assert.equal(view.calls.at(-1).offset,0);view.canvas.dispose();
});

test('Find queries stored metadata and Clear search restores the hierarchy',async()=>{
  const view=fixture();await view.canvas.ready;view.canvas.find();assert.equal(view.cls('structure-find').hidden,false);const input=elements(view.host,node=>node.tagName==='input')[0];input.value='attention';const form=view.cls('structure-find-form');let prevented=false;form.onsubmit({preventDefault(){prevented=true;}});await tick();assert.equal(prevented,true);assert.equal(view.calls.at(-1).query,'attention');assert.equal(view.calls.at(-1).offset,0);assert.match(view.host.textContent,/Search: attention/);view.canvas.find();view.button('Clear search').onclick();await tick();assert.equal(view.calls.at(-1).query,'');view.canvas.dispose();
});

test('a late response cannot overwrite a newer search and previous metadata requests are aborted',async()=>{
  const pending=deferred(),view=fixture({load:args=>args.query?Promise.resolve(page({title:'New search'})):pending.promise});view.canvas.find();elements(view.host,node=>node.tagName==='input')[0].value='new';view.cls('structure-find-form').onsubmit({preventDefault(){}});await tick();assert.equal(view.calls[0].signal.aborted,true);assert.match(view.host.textContent,/New search/);pending.resolve(page({title:'Stale response'}));await view.canvas.ready;assert.doesNotMatch(view.host.textContent,/Stale response/);view.canvas.dispose();
});

test('pan, zoom, wheel and keyboard controls update the existing SVG without remounting it',async()=>{
  const view=fixture();await view.canvas.ready;const viewport=view.cls('structure-viewport'),svg=elements(view.host,node=>node.tagName==='svg')[0],drawing=svg.children[0];const start=drawing.getAttribute('transform');view.canvas.zoomIn();assert.notEqual(drawing.getAttribute('transform'),start);view.canvas.resetZoom();assert.equal(drawing.getAttribute('transform'),start);let prevented=false;viewport.listeners.get('keydown')({key:'ArrowDown',target:viewport,preventDefault(){prevented=true;}});assert.equal(prevented,true);assert.match(drawing.getAttribute('transform'),/-50/);viewport.listeners.get('wheel')({deltaY:-1,ctrlKey:true,clientX:500,clientY:300,preventDefault(){}});assert.match(drawing.getAttribute('transform'),/scale\(1.12\)/);view.canvas.resetZoom();viewport.listeners.get('wheel')({deltaX:-1,deltaY:0,shiftKey:true,clientX:500,clientY:300,preventDefault(){}});assert.match(drawing.getAttribute('transform'),/scale\(1.12\)/);viewport.listeners.get('pointerdown')({button:0,pointerId:1,clientX:100,clientY:100,target:svg});viewport.listeners.get('pointermove')({pointerId:1,clientX:150,clientY:200});viewport.listeners.get('pointerup')({pointerId:1});assert.equal(viewport.capture,null);assert.equal(elements(view.host,node=>node.tagName==='svg')[0],svg);assert.equal(view.calls.length,1);view.canvas.dispose();
});

test('model details expose bounded registered metadata and no model state is changed',async()=>{
  const view=fixture();await view.canvas.ready;view.canvas.showModelProperties();assert.equal(view.cls('structure-inspector').hidden,false);assert.match(view.cls('structure-inspector-body').textContent,/GGUF/);assert.match(view.cls('structure-inspector-body').textContent,/weights/);assert.equal(view.calls.length,1);view.canvas.dispose();
});

test('untrusted names and metadata remain literal and every render enforces the node bound',async()=>{
  const nodes=Array.from({length:200},(_,index)=>({id:'node-'+index,label:index===0?'<img src=x onerror=bad>':'Node '+index,kind:'tensor',metadata:{name:'<script>bad()</script>',note:'x'.repeat(10000)}})),view=fixture({initial:page({title:'<svg onload=bad>',nodes,total:200})});await view.canvas.ready;assert.equal(view.nodes().length,81);assert.match(view.host.textContent,/<svg onload=bad>/);view.nodes()[1].onclick();assert.match(view.cls('structure-inspector-body').textContent,/<script>bad\(\)<\/script>/);assert.ok(view.cls('structure-inspector-body').textContent.length<2400);assert.equal(elements(view.host,node=>node.tagName==='iframe'||node.tagName==='script'||node.tagName==='img').length,0);view.canvas.dispose();
});

test('invalid edges are omitted and containment views never acquire inferred dataflow',async()=>{
  const view=fixture({initial:page({edges:[{source:'@root',target:'model'},{source:'missing',target:'final_norm'},{source:'model',target:'model'}]})});await view.canvas.ready;const connectors=view.cls('structure-connectors');assert.equal(connectors.children.filter(node=>node.tagName==='path').length,1);assert.match(connectors.textContent,/Contains/);assert.equal(elements(view.host,node=>node.tagName==='marker').length,0);view.canvas.dispose();
});

test('metadata errors remain literal and produce an actionable empty view',async()=>{
  const view=fixture({load:async()=>{throw Error('<b>Registered file changed</b>');}});await assert.rejects(view.canvas.ready,/Registered file changed/);assert.equal(view.messages.at(-1)[1],'error');assert.equal(view.cls('structure-empty').textContent,'<b>Registered file changed</b>');assert.equal(view.cls('structure-empty').hidden,false);view.canvas.dispose();
});

test('dispose aborts pending loads, releases all handlers and never mounts a late response',async()=>{
  const pending=deferred(),view=fixture({load:()=>pending.promise}),viewport=view.cls('structure-viewport');assert.equal(viewport.listeners.size,6);view.canvas.dispose();assert.equal(view.calls[0].signal.aborted,true);assert.equal(viewport.listeners.size,0);assert.equal(view.host.children.length,0);pending.resolve(page());await view.canvas.ready;assert.equal(view.host.children.length,0);view.canvas.zoomIn();view.canvas.find();view.canvas.showModelProperties();view.canvas.dispose();assert.equal(view.host.children.length,0);
});
