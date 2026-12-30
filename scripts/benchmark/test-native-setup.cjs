const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm'),path=require('node:path');
// Source-level DOM and HTTP fixtures; no native dialog, download or inference.
class Element{
  constructor(tag){this.tagName=tag.toUpperCase();this.children=[];this.dataset={};this.listeners=new Map();this.value='';this._text='';this.open=false;this.disabled=false;this.hidden=false;this.checked=false;}
  append(...nodes){for(const node of nodes){node.parentNode=this;this.children.push(node);}}
  replaceChildren(...nodes){this.children=[];this._text='';this.append(...nodes);}
  set textContent(value){this._text=String(value);this.children=[];}get textContent(){return this._text+this.children.map(node=>node.textContent).join('');}
  setAttribute(name,value){this[name]=value;}
  addEventListener(name,callback){if(!this.listeners.has(name))this.listeners.set(name,new Set());this.listeners.get(name).add(callback);}
  removeEventListener(name,callback){this.listeners.get(name)?.delete(callback);}
  async dispatchEvent(event){await Promise.all([...(this.listeners.get(event.type)||[])].map(callback=>callback(event)));}
  get options(){return this.tagName==='SELECT'?this.children.flatMap(child=>child.tagName==='OPTGROUP'?child.children:[child]):undefined;}
  get selectedOptions(){return this.options?.filter(option=>option.value===this.value);}
  querySelectorAll(selector){const tags=selector.split(',').map(value=>value.trim().toUpperCase());return this.children.flatMap(child=>[...(tags.includes(child.tagName)?[child]:[]),...child.querySelectorAll(selector)]);}
  remove(){if(this.parentNode){this.parentNode.children=this.parentNode.children.filter(child=>child!==this);this.parentNode=null;}}
  showModal(){this.open=true;}close(){this.open=false;}
}
const response=value=>({ok:true,json:async()=>value});
const setup={platform:'macos',runtimes:[{id:'ollama',name:'Ollama',installed:false,supported:true}],packs:[{id:'qwen',name:'Qwen',installed:false,supported:true},{id:'laya',name:'Laya',supported:false,reason:'CUDA required'}],operation:null};
const pin='a'.repeat(64),plan={id:'ollama',name:'Ollama',download_bytes:174459907,license:'MIT',license_url:'https://example.org/license',plan_sha256:pin};
const settle=()=>new Promise(resolve=>setImmediate(resolve));
function deferred(){let resolve;const promise=new Promise(yes=>resolve=yes);return{promise,resolve};}
function fixture(route=()=>undefined){
  const document=new Element('document');document.visibilityState='visible';document.createElement=tag=>new Element(tag);
  const calls=[],completed=[],timers=new Map();let nextTimer=1;
  const context=vm.createContext({document,URL,AbortController,setTimeout:callback=>{const id=nextTimer++;timers.set(id,callback);return id;},clearTimeout:id=>timers.delete(id),fetch:async(url,options={})=>{calls.push({url,options});return await route(url,options)||response(url==='/native/setup'?setup:url==='/native/plan'?plan:{id:'new',status:'running'});}});
  vm.runInContext(fs.readFileSync(path.resolve(__dirname,'../control-panel/native-setup.js'),'utf8'),context);
  const parent=new Element('div');const api=context.StudioNativeSetup;api.mount(parent,{onInstalled:async()=>completed.push(true)});
  const fold=()=>parent.children[0],all=tag=>parent.querySelectorAll(tag),button=text=>all('button').find(node=>node.textContent===text);
  async function open(){fold().open=true;await fold().dispatchEvent({type:'toggle'});await settle();}
  async function review(){await button('Review installation').dispatchEvent({type:'click'});await settle();}
  return{api,parent,document,calls,completed,timers,fold,all,button,open,review,context};
}
test('closed setup is read-only and opening it fetches readiness without installing',async()=>{
  const view=fixture();assert.equal(view.calls.length,0);await view.open();assert.deepEqual(view.calls.map(item=>item.url),['/native/setup']);
  assert.ok(view.all('option').some(item=>item.textContent.includes('Laya')&&item.disabled));assert.equal(view.button('Review installation').disabled,false);
});
test('review shows exact bytes and license and requires explicit acceptance before installation',async()=>{
  const view=fixture();await view.open();await view.review();const dialog=view.all('dialog')[0];assert.equal(dialog.open,true);assert.match(dialog.textContent,/174,459,907 bytes/);assert.match(dialog.textContent,/MIT/);
  const install=view.button('Install');assert.equal(install.disabled,true);assert.equal(view.calls.some(item=>item.url==='/native/install'),false);
  const checkbox=view.all('input')[0];checkbox.checked=true;checkbox.onchange();assert.equal(install.disabled,false);await install.onclick();
  const call=view.calls.find(item=>item.url==='/native/install');assert.deepEqual(JSON.parse(call.options.body),{type:'runtime',id:'ollama',accept:true,plan_sha256:pin});view.api.destroy();
});
test('invalid plan hashes and unsupported plans cannot install',async()=>{
  const view=fixture(url=>url==='/native/plan'?response({...plan,plan_sha256:'wrong'}):undefined);await view.open();await view.review();const checkbox=view.all('input')[0];checkbox.checked=true;checkbox.onchange();assert.equal(view.button('Install').disabled,true);await view.button('Install').onclick();assert.equal(view.calls.some(item=>item.url==='/native/install'),false);
});
test('upper bounds and weight-only runtime notes are clearly disclosed',async()=>{
  const view=fixture(url=>url==='/native/plan'?response({...plan,download_is_upper_bound:true,note:'Weights only.',runtime_note:'Install the speech engine separately.'}):undefined);await view.open();await view.review();assert.match(view.all('dialog')[0].textContent,/Download \(up to\)/);assert.match(view.all('dialog')[0].textContent,/Weights only.*speech engine separately/);
});
test('closing the fold aborts requests and stale plans never reopen a dialog',async()=>{
  const wait=deferred(),view=fixture(url=>url==='/native/plan'?wait.promise:undefined);await view.open();const pending=view.button('Review installation').dispatchEvent({type:'click'});await settle();view.fold().open=false;await view.fold().dispatchEvent({type:'toggle'});assert.equal(view.calls.at(-1).options.signal.aborted,true);wait.resolve(response(plan));await pending;await settle();assert.equal(view.all('dialog').length,0);
});
test('running setup polls only while its panel is open and visible',async()=>{
  const view=fixture(url=>url==='/native/setup'?response({...setup,operation:{id:'active',status:'running',detail:'Downloading'}}):undefined);await view.open();assert.equal(view.timers.size,1);view.document.visibilityState='hidden';await view.document.dispatchEvent({type:'visibilitychange'});assert.equal(view.timers.size,0);view.document.visibilityState='visible';await view.document.dispatchEvent({type:'visibilitychange'});await settle();assert.equal(view.timers.size,1);view.fold().open=false;await view.fold().dispatchEvent({type:'toggle'});assert.equal(view.timers.size,0);view.api.destroy();
});
test('completion refreshes catalog once even when the model library remounts',async()=>{
  const view=fixture(url=>url==='/native/setup'?response({...setup,operation:{id:'done',status:'completed'}}):undefined);await view.open();assert.equal(view.completed.length,1);view.api.mount(view.parent,{onInstalled:async()=>view.completed.push(true)});await view.open();assert.equal(view.completed.length,1);view.api.destroy();
});
test('disposal during accepted install does not trigger a retry or callback',async()=>{
  const wait=deferred(),view=fixture(url=>url==='/native/install'?wait.promise:undefined);await view.open();await view.review();const checkbox=view.all('input')[0];checkbox.checked=true;checkbox.onchange();const pending=view.button('Install').onclick();await settle();view.api.destroy();wait.resolve(response({id:'accepted',status:'running'}));await pending;assert.equal(view.calls.filter(item=>item.url==='/native/install').length,1);assert.equal(view.completed.length,0);assert.equal(view.parent.children.length,0);
});
