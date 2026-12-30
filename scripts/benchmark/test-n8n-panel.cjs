const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
// Source-level DOM and HTTP fixtures; no browser, native dialog or real n8n.
class Element{
 constructor(tag='div'){this.tagName=tag.toUpperCase();this.children=[];this.dataset={};this.value='';this.checked=false;this.open=false;this.hidden=false;this.disabled=false;this.textContent='';this.listeners={};}
 append(...nodes){for(const node of nodes){node.parentNode=this;this.children.push(node);}}
 remove(){if(this.parentNode)this.parentNode.children=this.parentNode.children.filter(node=>node!==this);this.parentNode=null;}
 removeAttribute(name){this[name]='';}addEventListener(name,listener){(this.listeners[name]||=[]).push(listener);}
 emit(name,event={}){for(const listener of this.listeners[name]||[])listener(event);}
 click(){this.clicked=true;this.onclick?.();}scrollIntoView(){}
 querySelectorAll(selector){const match=node=>selector==='[data-n8n-mode]'?!!node.dataset.n8nMode:selector.split(',').map(tag=>tag.toUpperCase()).includes(node.tagName);return this.children.flatMap(node=>[...(match(node)?[node]:[]),...node.querySelectorAll(selector)]);}
}
const tick=()=>new Promise(resolve=>setImmediate(resolve)),deferred=()=>{let resolve;const promise=new Promise(done=>resolve=done);return {promise,resolve};};
async function fixture({route=()=>undefined,draft=()=>({kind:'text',label:'Text / image understanding',input:{prompt:'Keep MY prompt.',model_id:'chosen-model',tuning:{temperature:.2}}})}={}){
 const nodes=new Map(),get=id=>{if(!nodes.has(id))nodes.set(id,new Element());return nodes.get(id);},panel=get('platform-controls'),fold=get('platform-automations'),wizard=get('n8n-controls'),body=new Element('body'),calls=[],timers=[],intervals=[],downloads=[];panel.append(fold);fold.append(wizard);
 const tags={};for(const id of ['n8n-refresh','n8n-start','n8n-stop','n8n-check','n8n-verify','n8n-download','n8n-import'])tags[id]='button';for(const id of ['n8n-url','n8n-key','n8n-remote'])tags[id]='input';tags['n8n-source']='select';
 for(const id of ['n8n-owned-state','n8n-owned-version','n8n-owned-detail','n8n-owned-link','n8n-note','n8n-owned-panel','n8n-external-panel','n8n-api-target','n8n-workflow-link','n8n-message','n8n-external-state','n8n-external-detail','n8n-external-link','n8n-preview-summary','n8n-preview','n8n-source-detail','n8n-api-controls',...Object.keys(tags)]){const node=get(id);if(tags[id])node.tagName=tags[id].toUpperCase();wizard.append(node);}
 for(const mode of ['owned','external']){const node=new Element('button');node.dataset.n8nMode=mode;wizard.append(node);}
 get('n8n-source').value='blank';get('n8n-url').value='http://127.0.0.1:5678';
 const document={body,hidden:false,listeners:{},addEventListener(name,listener){(this.listeners[name]||=[]).push(listener);},emit(name){for(const listener of this.listeners[name]||[])listener();},querySelector:selector=>get(selector.slice(1)),createElement:tag=>new Element(tag)};
 class BrowserURL extends URL{static createObjectURL(blob){downloads.push(blob);return 'blob:fixture';}static revokeObjectURL(){}}
 const ready={owned:{state:'ready',label:'Ready',message:'Open editor.',runtime_version:'2.43.5',running:true,can_start:false,can_stop:true,can_open:true,active_executions:0},license:{note:'Separate runtime'}};
 const context=vm.createContext({document,URL:BrowserURL,Blob,AbortController,StudioAutomationDraft:draft,setInterval(fn,delay){intervals.push({fn,delay});},setTimeout(fn,delay){const timer={fn,delay};timers.push(timer);return timer;},clearTimeout(timer){if(timer)timer.cancelled=true;},fetch:async(url,options={})=>{const call={url,options,body:options.body?JSON.parse(options.body):undefined};calls.push(call);const value=await route(call);return {ok:value?.ok!==false,json:async()=>value?.data??value??(url==='/n8n/dashboard'?ready:url==='/n8n/template'?{name:'Workflow',active:false,nodes:[]}:{})};}});
 vm.runInContext(fs.readFileSync(path.resolve(__dirname,'../control-panel/n8n-panel.js'),'utf8'),context);await tick();
 return {context,document,timers,intervals,api:context.StudioN8n,node:get,calls,downloads,panel,fold,async current(){get('n8n-source').value='current';get('n8n-source').emit('change');await tick();},async open(){panel.open=true;fold.open=true;panel.emit('toggle');await tick();},call:url=>calls.filter(call=>call.url===url)};
}
test('initial load does not start, stop, probe existing n8n or import anything; opening checks owned state only',async()=>{
 const view=await fixture();assert.equal(view.calls.length,0);await view.open();assert.deepEqual(view.calls.map(call=>call.url),['/n8n/dashboard']);assert.equal(view.node('n8n-owned-state').textContent,'Ready');assert.equal(view.node('n8n-stop').disabled,false);assert.equal(view.node('n8n-start').disabled,true);
});
test('blank/current workflow downloads are explicit, contain actual selected controls and never contain the API key',async()=>{
 const original={prompt:'My exact text',model_id:'model-two',tuning:{seed:72}};
 const view=await fixture({draft:()=>({kind:'image',label:'Image',input:original}),route:call=>call.url==='/n8n/template'?{name:'Captured',active:false,input:call.body.input}:undefined});
 await view.current();view.node('n8n-key').value='PRIVATE KEY';await view.node('n8n-download').onclick();assert.equal(view.downloads.length,1);const workflow=JSON.parse(await view.downloads[0].text());assert.deepEqual(workflow.input,original);assert.ok(!JSON.stringify(workflow).includes('PRIVATE KEY'));assert.deepEqual(view.call('/n8n/template')[0].body,{source:'current',kind:'image',input:original});assert.equal(original.prompt,'My exact text');assert.equal(view.call('/jobs').length,0);
});
test('required or optional file attachments block current-task handoff instead of silently dropping files',async()=>{
 const view=await fixture({draft:()=>{throw Error('This task has file inputs that a workflow cannot carry.');}});await view.current();assert.equal(view.node('n8n-download').disabled,true);await view.node('n8n-download').onclick();assert.equal(view.calls.length,0);assert.match(view.node('n8n-preview-summary').textContent,/file inputs/);
 view.node('n8n-source').value='blank';view.node('n8n-source').emit('change');assert.equal(view.node('n8n-download').disabled,false);
});
test('direct import targets the explicitly selected instance and clears the key after success or failure',async()=>{
 let fail=false;const view=await fixture({route:call=>call.url==='/n8n/import'?(fail?{ok:false,data:{error:'Rejected'}}:{id:'new-one',active:false}):undefined});await view.open();view.api.setMode('external');view.node('n8n-key').value='TRANSIENT';await view.node('n8n-import').onclick();assert.equal(view.call('/n8n/import')[0].body.url,'http://127.0.0.1:5678');assert.equal(view.node('n8n-key').value,'');assert.equal(view.node('n8n-workflow-link').href,'http://127.0.0.1:5678/workflow/new-one');assert.match(view.node('n8n-message').textContent,/inactive/);
 fail=true;view.node('n8n-key').value='ANOTHER';await view.node('n8n-import').onclick();assert.equal(view.node('n8n-key').value,'');assert.match(view.node('n8n-message').textContent,/Rejected/);assert.equal(view.node('n8n-workflow-link').hidden,true);
});

test('a lost import response warns about possible creation and clears the key without retrying',async()=>{
 const view=await fixture({route:call=>{if(call.url==='/n8n/import')throw new TypeError('Fixture lost response');}});
 await view.open();view.api.setMode('external');view.node('n8n-key').value='TRANSIENT';
 await view.node('n8n-import').onclick();
 assert.match(view.node('n8n-message').textContent,/may already have created it/);
 assert.match(view.node('n8n-message').textContent,/before importing again/);
 assert.equal(view.call('/n8n/import').length,1);assert.equal(view.node('n8n-key').value,'');assert.equal(view.node('n8n-workflow-link').hidden,true);
});

test('an incomplete import response cannot display false success or an unsafe workflow link',async()=>{
 const view=await fixture({route:call=>call.url==='/n8n/import'?{id:'../wrong',active:false}:undefined});
 await view.open();view.api.setMode('external');view.node('n8n-key').value='TRANSIENT';
 await view.node('n8n-import').onclick();assert.match(view.node('n8n-message').textContent,/could not be verified/);
 assert.equal(view.node('n8n-workflow-link').hidden,true);assert.equal(view.node('n8n-key').value,'');
});
test('late external health responses cannot replace a changed address and actions stay locked',async()=>{
 const pending=deferred();const view=await fixture({route:call=>call.url==='/n8n/status'?pending.promise:undefined});view.api.setMode('external');const action=view.node('n8n-check').onclick();assert.equal(view.node('n8n-download').disabled,true);assert.equal(view.node('n8n-url').disabled,true);view.node('n8n-url').value='http://127.0.0.1:9999';view.node('n8n-url').emit('input');pending.resolve({reachable:true,message:'STALE',api_authenticated:false});await action;assert.notEqual(view.node('n8n-external-detail').textContent,'STALE');assert.equal(view.node('n8n-external-link').hidden,true);assert.equal(view.node('n8n-url').disabled,false);
});
test('mode changes and collapse discard keys; remote addresses require explicit HTTPS and do not become unsafe links',async()=>{
 const view=await fixture();view.node('n8n-key').value='PRIVATE';view.api.setMode('external');assert.equal(view.node('n8n-key').value,'');view.node('n8n-url').value='https://remote.example';await view.node('n8n-check').onclick();assert.equal(view.call('/n8n/status').length,0);view.node('n8n-remote').checked=true;view.node('n8n-remote').emit('change');await view.node('n8n-check').onclick();assert.equal(view.call('/n8n/status').length,1);view.node('n8n-key').value='PRIVATE';view.panel.open=false;view.panel.emit('toggle');assert.equal(view.node('n8n-key').value,'');
});
test('owned startup is explicit and displays readable state instead of raw PowerShell output',async()=>{
 const view=await fixture({route:call=>call.url==='/n8n/dashboard'?{owned:{state:'stopped',label:'Stopped',can_start:true,can_stop:false,can_open:false,running:false}}:call.url==='/n8n/owned'?{dashboard:{owned:{state:'ready',label:'Ready',can_open:true,can_start:false,can_stop:true,running:true}}}:undefined});await view.open();await view.node('n8n-start').onclick();assert.deepEqual(view.call('/n8n/owned').map(call=>call.body),[{action:'start'}]);assert.match(view.node('n8n-message').textContent,/ready/);assert.ok(!view.node('n8n-message').textContent.includes('{'));
});

test('owned polling requires both open folds and a visible page and never probes an existing instance',async()=>{
 const view=await fixture();assert.equal(view.intervals[0].delay,20000);
 view.intervals[0].fn();await tick();assert.equal(view.calls.length,0);
 view.panel.open=true;view.panel.emit('toggle');view.intervals[0].fn();await tick();assert.equal(view.calls.length,0);
 await view.open();assert.equal(view.call('/n8n/dashboard').length,1);
 view.intervals[0].fn();await tick();assert.equal(view.call('/n8n/dashboard').length,2);
 view.document.hidden=true;view.document.emit('visibilitychange');view.intervals[0].fn();await tick();assert.equal(view.call('/n8n/dashboard').length,2);
 view.document.hidden=false;view.document.emit('visibilitychange');await tick();assert.equal(view.call('/n8n/dashboard').length,3);
 view.api.setMode('external');view.intervals[0].fn();await tick();assert.equal(view.call('/n8n/status').length,0);assert.equal(view.call('/n8n/dashboard').length,3);
 view.panel.open=false;view.panel.emit('toggle');view.intervals[0].fn();await tick();assert.equal(view.calls.length,3);
});

test('closing the parent aborts in-flight reads, clears secrets and rejects late results',async()=>{
 const pending=deferred();const view=await fixture({route:call=>call.url==='/n8n/status'?pending.promise:undefined});await view.open();view.api.setMode('external');
 view.node('n8n-key').value='PRIVATE';const action=view.node('n8n-verify').onclick();const request=view.call('/n8n/status')[0];
 view.panel.open=false;view.panel.emit('toggle');assert.equal(view.node('n8n-key').value,'');assert.equal(request.options.signal.aborted,true);
 pending.resolve({reachable:true,api_authenticated:true,message:'STALE PRIVATE RESULT'});await action;
 assert.notEqual(view.node('n8n-external-detail').textContent,'STALE PRIVATE RESULT');assert.equal(view.node('n8n-workflow-link').hidden,true);assert.equal(view.node('n8n-message').textContent,'');
});

test('a draft update scheduled while open is discarded when the parent closes',async()=>{
 let prompt='Original';const view=await fixture({draft:()=>({kind:'text',label:'Text',input:{prompt}})});await view.open();await view.current();
 prompt='Changed after close';view.api.draftChanged();const timer=view.timers.find(timer=>timer.delay===120);assert.ok(timer);
 view.panel.open=false;view.panel.emit('toggle');assert.equal(timer.cancelled,true);timer.fn();assert.match(view.node('n8n-preview').textContent,/Original/);assert.doesNotMatch(view.node('n8n-preview').textContent,/Changed after close/);
});


test('closing only Automations aborts pending requests and clears secrets without closing Models',async()=>{
 const pending=deferred();const view=await fixture({route:call=>call.url==='/n8n/status'?pending.promise:undefined});await view.open();view.api.setMode('external');
 view.node('n8n-key').value='TRANSIENT';const action=view.node('n8n-verify').onclick();const request=view.call('/n8n/status')[0];
 view.fold.open=false;view.fold.emit('toggle');assert.equal(view.panel.open,true);assert.equal(view.node('n8n-key').value,'');assert.equal(request.options.signal.aborted,true);
 pending.resolve({reachable:true,api_authenticated:true,message:'LATE'});await action;
 assert.equal(view.node('n8n-message').textContent,'');assert.notEqual(view.node('n8n-external-detail').textContent,'LATE');
 view.intervals[0].fn();await tick();assert.equal(view.call('/n8n/dashboard').length,1);
});

test('page hide clears transient keys and aborts pending reads with both folds open',async()=>{
 const pending=deferred();const view=await fixture({route:call=>call.url==='/n8n/status'?pending.promise:undefined});await view.open();view.api.setMode('external');
 view.node('n8n-key').value='TRANSIENT';const action=view.node('n8n-verify').onclick();const request=view.call('/n8n/status')[0];
 view.document.hidden=true;view.document.emit('visibilitychange');assert.equal(view.node('n8n-key').value,'');assert.equal(request.options.signal.aborted,true);
 pending.resolve({reachable:true,api_authenticated:true,message:'LATE'});await action;assert.equal(view.node('n8n-message').textContent,'');
});
