const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const display=require('../control-panel/dashboard-data.js');

// Small source-level DOM fixture: no browser, native dialog or real file IO.
class Element {
  constructor(tag){
    this.tagName=tag.toUpperCase();this.children=[];this.parentNode=null;this.dataset={};
    this.value='';this.name='';this.type='';this.checked=false;this.disabled=false;
    this.hidden=false;this.className='';this._text='';this.files=[];
    this.classList={add:name=>this.className=[...new Set([...this.className.split(' ').filter(Boolean),name])].join(' '),
      remove:name=>this.className=this.className.split(' ').filter(value=>value!==name).join(' ')};
  }
  append(...nodes){for(const node of nodes){node.parentNode=this;this.children.push(node)}}
  prepend(...nodes){for(const node of nodes)node.parentNode=this;this.children.unshift(...nodes)}
  replaceChildren(...nodes){for(const child of this.children)child.parentNode=null;this.children=[];this._text='';this.append(...nodes)}
  set textContent(value){this.replaceChildren();this._text=String(value)}
  get textContent(){return this._text+this.children.map(node=>node.textContent).join('')}
  set value(value){this._value=String(value)}
  get value(){return this._value}
  addEventListener(name,listener){this['on'+name]=listener}
  querySelectorAll(selector){
    const tags=selector.split(',').map(value=>value.trim().toUpperCase());
    return this.children.flatMap(child=>[...(tags.includes(child.tagName)?[child]:[]),...child.querySelectorAll(selector)]);
  }
}
const contracts={
  pipeline:{topic:['str',500],scenes:['int',1,4],preset:['enum',['fast','balanced','quality']],animate:['bool'],music:['bool'],style:['optional_str',300],resume:['file',false]},
  '3d':{image:['file',true],octree:['enum',[64,128,192,256]],seed:['int',0,2147483647],cleanup:['bool']},
  text:{prompt:['str',4000],context:['enum',[2048,4096]],max_tokens:['int',16,1024],json:['bool'],image:['file',true]},
  image:{prompt:['str',4000],width:['dim',512,1024,64],height:['dim',512,1024,64],seed:['int',0,2147483647],image:['file',true],mask:['file',true],denoise:['number',.1,1]},
  asr:{input:['file',false],language:['enum',['en','ru','kk']],model:['enum',['small','turbo']],device:['enum',['cpu','cuda']],task:['enum',['transcribe','translate','translate_via_text']]},
  decision:{state:['str',8000],question:['str',600],decision_type:['enum',['choice','noul','score']],options:['optional_str',1500],max_length:['enum',[512,1024]]},
  ncm:{article:['str',5000],seed:['int',0,2147483647]},
  search:{query:['str',1000],index:['file',false]},
};
const required={pipeline:['topic'],'3d':['image'],text:['prompt'],image:['prompt'],asr:['input'],decision:['state','question'],ncm:['article'],search:['query']};
const rules={text:{image:['.png','.jpg','.jpeg','.webp']},image:{image:['.png','.jpg','.jpeg','.webp'],mask:['.png']},asr:{input:['.wav','.mp3','.mp4']},search:{index:['.json']}};
function response(data,ok=true){return {ok,statusText:ok?'OK':'Bad request',json:async()=>data}}
async function fixture({kind='text',route=()=>undefined,filePolicy={},reading=async()=>({health:{},resources:{},jobs:{jobs:[]},errors:[]})}={}){
  const nodes=new Map(),listeners=new Map();
  const document={querySelector:selector=>{
    if(!nodes.has(selector))nodes.set(selector,new Element('div'));
    return nodes.get(selector);
  },createElement:tag=>new Element(tag),addEventListener(name,callback){listeners.set(name,callback)},dispatchEvent(event){listeners.get(event.type)?.(event)}};
  document.querySelector('#kind').value=kind;
  document.querySelector('#queue-filter').value='all';
  const calls=[],reads=[],updates=[];let jobActions;
  const context=vm.createContext({document,URLSearchParams,setInterval(){},setTimeout(){return 1},clearTimeout(){},DashboardData:{...display,
    createJobList:(_container,options)=>{jobActions=options;return {update(jobs,calendar){updates.push({jobs,calendar});jobActions.onChange({total:jobs.length,visible:jobs.length,active:0,calendar})},setFilter(){},collapseAll(){}}},metrics:()=>[],memoryConsumers:()=>[],memoryWarning:()=>'',
    read:async(request,options)=>{reads.push(options);return reading(options)}},
    fetch:async(url,options={})=>{
      const call={url,options,body:options.headers?.['Content-Type']==='application/json'?JSON.parse(options.body):options.body};
      calls.push(call);
      if(url==='/models')return response({input_contracts:contracts,upload_rules:rules,required_inputs:required,file_policy:filePolicy,backends:{text:'Qwen'}});
      const result=await route(call);
      if(result!==undefined)return result;
      if(url==='/storage/default')return response({id:'default-folder',location:'C:\\AI\\outputs\\Task'});
      if(url==='/jobs')return response({id:'queued-job'});
      throw Error('Unexpected request: '+url);
    }});
  vm.runInContext(fs.readFileSync(path.resolve(__dirname,'../control-panel/app.js'),'utf8'),context);
  await new Promise(resolve=>setImmediate(resolve));
  const node=selector=>document.querySelector(selector);
  const field=name=>node('#fields').querySelectorAll('input,select,textarea').find(item=>item.name===name);
  return {context,calls,reads,updates,node,field,
    evaluate:code=>vm.runInContext(code,context),
    change(next){node('#kind').value=next;vm.runInContext('form()',context)},
    attach(slot,file={name:'photo.png',size:16}){
      const inputs=node('#fields').querySelectorAll('input').filter(item=>item.type==='file');
      const input=inputs.find(item=>item.ariaLabel?.toLowerCase().startsWith(slot==='input'?'audio':slot));
      assert.ok(input,'file input for '+slot);input.files=[file];input.onchange();return file;
    },
    submit:()=>node('#job-form').onsubmit({preventDefault(){}}),
    save:job=>jobActions.onSave(job),
    requeue:job=>jobActions.onRequeue(job),
    restore:(job,values)=>jobActions.onRestore(job,values)};
}
function requestTo(view,url){return view.calls.filter(call=>call.url===url)}
function uploads(view){return view.calls.filter(call=>call.url.startsWith('/files/upload?'))}

test('automation draft copies actual scalar settings without changing the form or queue',async()=>{
  const view=await fixture();view.field('prompt').value='Keep My draft.';view.field('context').value='4096';
  const value=view.context.StudioAutomationDraft();assert.equal(value.input.prompt,'Keep My draft.');assert.equal(value.input.context,4096);
  value.input.prompt='Changed copy';assert.equal(view.field('prompt').value,'Keep My draft.');assert.equal(requestTo(view,'/jobs').length,0);
});
test('automation draft refuses required files, optional attachments, restored files and incomplete drafts',async()=>{
  const view=await fixture();assert.throws(()=>view.context.StudioAutomationDraft(),/required fields/);
  view.field('prompt').value='Describe this';view.attach('image');assert.throws(()=>view.context.StudioAutomationDraft(),/file inputs/);
  view.change('text');view.field('prompt').value='Keep';view.evaluate("restoredFiles.add('image')");assert.throws(()=>view.context.StudioAutomationDraft(),/file inputs/);
  view.change('asr');assert.throws(()=>view.context.StudioAutomationDraft(),/file inputs/);
});

test('readable answers queue without a save dialog and reset text and settings only after success',async()=>{
  const view=await fixture();
  view.field('prompt').value='Explain this in my own WORDS.';
  view.field('context').value='4096';view.field('max_tokens').value='900';view.field('json').checked=true;
  const oldPrompt=view.field('prompt');
  await view.submit();
  assert.deepEqual(requestTo(view,'/jobs')[0].body,{kind:'text',input:{prompt:'Explain this in my own WORDS.',context:4096,max_tokens:900,json:true}});
  assert.equal(requestTo(view,'/storage/choose').length,0);
  assert.equal(requestTo(view,'/files/prepare').length,0);
  assert.equal(uploads(view).length,0);
  assert.notEqual(view.field('prompt'),oldPrompt);
  assert.equal(view.field('prompt').value,'');assert.equal(Number(view.field('context').value),2048);
  assert.equal(Number(view.field('max_tokens').value),256);assert.equal(view.field('json').checked,false);
  assert.equal(view.evaluate('attachments.size'),0);assert.equal(view.evaluate('storage'),null);
  assert.match(view.node('#message').textContent,/added to queue\.$/);
  assert.match(view.node('#message').className,/\bsuccess\b/);
  assert.equal(view.node('#submit').disabled,false);
});

test('a failed submission preserves the text and selected settings',async()=>{
  const view=await fixture({route:call=>call.url==='/jobs'?response({error:'Queue is busy'},false):undefined});
  view.field('prompt').value='Keep this draft';view.field('context').value='4096';
  const oldPrompt=view.field('prompt');
  await view.submit();
  assert.equal(view.field('prompt'),oldPrompt);assert.equal(view.field('prompt').value,'Keep this draft');
  assert.equal(view.field('context').value,'4096');assert.equal(view.node('#message').textContent,'Queue is busy');
  assert.doesNotMatch(view.node('#message').className,/\bsuccess\b/);
  assert.equal(view.field('prompt').disabled,false);assert.equal(view.node('#submit').disabled,false);
});

test('cancelling the media folder chooser preserves the draft and attachments',async()=>{
  const view=await fixture({kind:'image',route:call=>call.url==='/storage/choose'?response({cancelled:true}):undefined});
  view.field('prompt').value='My image';view.field('width').value='1024';const file=view.attach('image');
  const oldPrompt=view.field('prompt');
  await view.node('#choose-storage').onclick();
  assert.equal(requestTo(view,'/storage/choose').length,1);assert.equal(requestTo(view,'/jobs').length,0);
  assert.equal(uploads(view).length,0);assert.equal(view.field('prompt'),oldPrompt);
  assert.equal(view.field('prompt').value,'My image');assert.equal(view.field('width').value,'1024');
  assert.equal(view.evaluate('attachments.get("image")'),file);assert.equal(view.node('#submit').disabled,false);
  assert.match(view.node('#message').textContent,/cancelled/i);
});

test('media jobs select an output folder and reset attachments and numeric presets after queuing',async()=>{
  const view=await fixture({kind:'image',route:call=>{
    if(call.url==='/storage/choose')return response({id:'chosen-folder',location:'Selected folder'});
    if(call.url.startsWith('/files/upload?'))return response({token:'upload:media-image'});
  }});
  view.field('prompt').value='My image';view.field('width').value='1024';view.field('seed').value='77';view.attach('image');
  await view.node('#choose-storage').onclick();await view.submit();
  assert.equal(requestTo(view,'/storage/choose').length,1);
  assert.equal(new URLSearchParams(uploads(view)[0].url.split('?')[1]).get('destination'),'chosen-folder');
  const queued=requestTo(view,'/jobs')[0].body;
  assert.equal(queued.destination,'chosen-folder');assert.equal(queued.input.image,'upload:media-image');
  assert.equal(queued.input.width,1024);assert.equal(queued.input.seed,77);
  assert.equal(view.field('prompt').value,'');assert.equal(Number(view.field('width').value),768);
  assert.equal(Number(view.field('seed').value),42);assert.equal(view.evaluate('attachments.size'),0);
  assert.equal(view.evaluate('storage'),null);assert.match(view.node('#message').className,/\bsuccess\b/);
});

test('readable jobs with an attachment use a private upload session without choosing an output folder',async()=>{
  const view=await fixture({route:call=>{
    if(call.url==='/files/prepare')return response({id:'input-session'});
    if(call.url.startsWith('/files/upload?'))return response({token:'upload:private-image'});
  }});
  view.field('prompt').value='Describe the attached image';view.attach('image');
  await view.submit();
  assert.deepEqual(requestTo(view,'/files/prepare')[0].body,{kind:'text'});
  const query=new URLSearchParams(uploads(view)[0].url.split('?')[1]);
  assert.equal(query.get('destination'),'input-session');assert.equal(query.get('kind'),'text');assert.equal(query.get('slot'),'image');
  assert.equal(requestTo(view,'/storage/choose').length,0);
  const queued=requestTo(view,'/jobs')[0].body;
  assert.equal(queued.upload_session,'input-session');assert.equal(queued.input.image,'upload:private-image');
  assert.equal('destination' in queued,false);assert.equal(requestTo(view,'/files/release').length,0);
  assert.equal(view.evaluate('attachments.size'),0);
});

test('failed attachment submission releases its unbound private session and keeps the form for correction',async()=>{
  const view=await fixture({route:call=>{
    if(call.url==='/files/prepare')return response({id:'unbound-session'});
    if(call.url.startsWith('/files/upload?'))return response({token:'upload:private-image'});
    if(call.url==='/jobs')return response({error:'Fix this request'},false);
    if(call.url==='/files/release')return response({released:true});
  }});
  view.field('prompt').value='Keep this image request';view.field('max_tokens').value='600';const file=view.attach('image');
  await view.submit();
  assert.deepEqual(requestTo(view,'/files/release')[0].body,{upload_session:'unbound-session'});
  assert.equal(requestTo(view,'/storage/choose').length,0);assert.equal(view.field('prompt').value,'Keep this image request');
  assert.equal(view.field('max_tokens').value,'600');assert.equal(view.evaluate('attachments.get("image")'),file);
  assert.equal(view.node('#message').textContent,'Fix this request');assert.equal(view.node('#submit').disabled,false);
});

test('readable kinds hide save controls, and optional upload fields require an explicit disclosure',async()=>{
  const view=await fixture();
  assert.equal(view.node('#storage-control').hidden,true);
  const imageInput=view.node('#fields').querySelectorAll('input').find(item=>item.type==='file');
  const ancestors=[];for(let parent=imageInput.parentNode;parent;parent=parent.parentNode)ancestors.push(parent);
  const disclosure=ancestors.find(node=>node.tagName==='DETAILS');
  assert.ok(disclosure);assert.equal(disclosure.open===true,false);assert.ok(disclosure.querySelectorAll('summary').length);
  for(const kind of ['decision','ncm']){
    view.change(kind);assert.equal(view.node('#storage-control').hidden,true,kind);
    assert.equal(view.node('#fields').querySelectorAll('input').some(item=>item.type==='file'),false,kind+' has no irrelevant file input');
  }
  view.change('asr');assert.equal(view.node('#storage-control').hidden,true);
  const audio=view.node('#fields').querySelectorAll('input').find(item=>item.type==='file');
  assert.ok(audio);for(let parent=audio.parentNode;parent;parent=parent.parentNode)assert.notEqual(parent.tagName,'DETAILS','required upload is immediately visible');
  view.change('image');assert.equal(view.node('#storage-control').hidden,false);
});

test('the backend file policy overrides the readable fallback',async()=>{
  const view=await fixture({filePolicy:{text:{save_required:true,readable_result:true},music:{save_required:false,readable_result:false}}});
  assert.equal(view.evaluate('needsSaveFolder("text")'),true);
  assert.equal(view.evaluate('needsSaveFolder("music")'),false);
  assert.equal(view.node('#storage-control').hidden,false);
});

test('pending submissions reject duplicates and preserve the draft until acceptance',async()=>{
  let finish;
  const gate=new Promise(resolve=>{finish=resolve});
  const view=await fixture({route:call=>call.url==='/jobs'?gate:undefined});
  view.field('prompt').value='Keep this request while it is queued';
  const pending=view.submit();
  try{
    await view.submit();
    assert.equal(requestTo(view,'/jobs').length,1);
    assert.equal(view.node('#kind').value,'text');
    assert.equal(view.field('prompt').value,'Keep this request while it is queued');
  }finally{finish(response({id:'queued-job'}));await pending}
});

test('expanded Save results cannot start or reuse a folder chooser while another action is pending',async()=>{
  let finishSubmission;
  const submissionGate=new Promise(resolve=>{finishSubmission=resolve});
  const submittingView=await fixture({route:call=>call.url==='/jobs'?submissionGate:undefined});
  submittingView.field('prompt').value='Submit this answer';
  const pendingSubmission=submittingView.submit();
  try{
    await submittingView.save({id:'previous',kind:'image'});
    assert.equal(requestTo(submittingView,'/storage/choose').length,0);
    assert.equal(requestTo(submittingView,'/jobs/previous/save').length,0);
  }finally{finishSubmission(response({id:'queued-job'}));await pendingSubmission}

  let finishChooser;
  const chooserGate=new Promise(resolve=>{finishChooser=resolve});
  const choosingView=await fixture({kind:'image',route:call=>{
    if(call.url==='/storage/choose')return chooserGate;
    if(call.url==='/jobs/previous/save')return response({saved:true});
  }});
  const pendingChooser=choosingView.node('#choose-storage').onclick();
  const saveAttempt=choosingView.save({id:'previous',kind:'text'});
  finishChooser(response({id:'draft-folder',location:'New task folder'}));
  await Promise.all([pendingChooser,saveAttempt]);
  assert.equal(requestTo(choosingView,'/storage/choose').length,1);
  assert.equal(requestTo(choosingView,'/jobs/previous/save').length,0,'the old result must not consume the draft folder grant');
  assert.equal(choosingView.evaluate('storage.id'),'draft-folder');
});

test('Restore form preserves scalar settings and requires every prior attachment before submission',async()=>{
  const view=await fixture({route:call=>{
    if(call.url==='/storage/choose')return response({id:'restored-folder',location:'New output folder'});
    if(call.url.startsWith('/files/upload?'))return response({token:'upload:new-'+new URLSearchParams(call.url.split('?')[1]).get('slot')});
  }});
  const original={kind:'image',input:{prompt:'Original case PRESERVED',width:1024,height:512,seed:189732,denoise:.4,image:'upload:old-image',mask:'upload:old-mask'}};
  original.settings={values:{...original.input}};
  const saved=JSON.stringify(original);
  const retryInput={prompt:original.input.prompt,width:1024,height:512,seed:189732,denoise:.4};
  view.restore(original,retryInput);
  assert.equal(view.node('#kind').value,'image');assert.equal(view.field('prompt').value,original.input.prompt);
  for(const key of ['width','height','seed','denoise'])assert.equal(Number(view.field(key).value),retryInput[key],key);
  assert.ok(view.node('#fields').querySelectorAll('details').every(node=>node.open));
  await view.submit();assert.match(view.node('#message').textContent,/Choose image/);
  view.attach('image');await view.submit();assert.match(view.node('#message').textContent,/Choose mask/);
  assert.equal(requestTo(view,'/storage/choose').length,0);assert.equal(requestTo(view,'/jobs').length,0);
  view.attach('mask');await view.node('#choose-storage').onclick();await view.submit();
  const queued=requestTo(view,'/jobs')[0].body;
  assert.deepEqual(queued.input,{...retryInput,image:'upload:new-image',mask:'upload:new-mask'});
  assert.equal(queued.destination,'restored-folder');assert.equal(JSON.stringify(original),saved,'restoring must never modify the recorded task');
});

test('Requeue creates a new attempt without modifying an unrelated draft',async()=>{
  const view=await fixture({route:call=>call.url==='/jobs/older/requeue'?response({id:'new-attempt'}):undefined});
  view.field('prompt').value='My unrelated draft';view.field('context').value='4096';view.field('json').checked=true;
  const file=view.attach('image');const prompt=view.field('prompt');
  await view.requeue({id:'older',kind:'ncm',status:'failed',input:{article:'Old article',seed:123}});
  assert.deepEqual(requestTo(view,'/jobs/older/requeue')[0].body,{});
  assert.equal(view.node('#kind').value,'text');assert.equal(view.field('prompt'),prompt);
  assert.equal(view.field('prompt').value,'My unrelated draft');assert.equal(view.field('context').value,'4096');
  assert.equal(view.field('json').checked,true);assert.equal(view.evaluate('attachments.get("image")'),file);
  assert.equal(requestTo(view,'/storage/choose').length,0);assert.equal(requestTo(view,'/jobs').length,0);
});

test('estimates accept incomplete inputs and late responses cannot replace the changed task estimate',async()=>{
  let finishOld;
  const oldEstimate=new Promise(resolve=>{finishOld=resolve});
  const view=await fixture({route:call=>{
    if(call.url==='/estimate'){
      if(call.body.kind==='text'&&!call.body.attachments)return oldEstimate;
      return call.body.kind==='text'?response({low_seconds:15,high_seconds:25}):response({low_seconds:125,high_seconds:245,note:'Experimental summary range',samples:2});
    }
  }});
  const pending=view.evaluate('refreshEstimate()');
  assert.deepEqual(requestTo(view,'/estimate')[0].body,{kind:'text',input:{context:2048,max_tokens:256,json:false}},'required prompt is not needed to estimate a partial form');
  const revision=view.evaluate('estimateRevision');view.attach('image');
  assert.ok(view.evaluate('estimateRevision')>revision,'file selection schedules a revised estimate');
  await view.evaluate('refreshEstimate()');
  assert.deepEqual(requestTo(view,'/estimate')[1].body,{kind:'text',input:{context:2048,max_tokens:256,json:false},attachments:['image']},'only attachment slot names are sent before an upload');
  assert.equal(view.calls.filter(call=>call.url.startsWith('/files/')).length,0);
  assert.equal(requestTo(view,'/storage/choose').length,0);
  view.change('ncm');await view.evaluate('refreshEstimate()');
  assert.equal(view.node('#task-estimate').textContent,'Estimated run: 2–4.5 min · excludes waits');
  finishOld(response({low_seconds:10,high_seconds:20,note:'Stale text estimate'}));await pending;
  assert.equal(view.node('#task-estimate').textContent,'Estimated run: 2–4.5 min · excludes waits');
  assert.match(view.node('#task-estimate').title,/Experimental summary range/);
  assert.equal(view.node('#kind').value,'ncm');assert.equal(view.field('article').value,'');
});

test('the selected task status filter exposes its semantic color marker',async()=>{
  const view=await fixture();
  for(const status of ['completed','failed','cancelled','interrupted','active','all']){
    view.node('#queue-filter').value=status;view.node('#queue-filter').onchange();
    assert.equal(view.node('#queue-filter').dataset.status,status);
  }
});

test('all legacy boolean controls have a spaced shared label without changing their values',async()=>{
  const view=await fixture();
  for(const [kind,key,caption,checked] of [['pipeline','animate','Animate',true],['pipeline','music','Music',true],['3d','cleanup','Cleanup',true],['text','json','JSON output',false]]){
    view.change(kind);const field=view.field(key),label=field.parentNode;
    assert.match(label.className,/\bcheckbox-label\b/);assert.equal(label.children[0],field);
    assert.equal(label.children[1].textContent,caption);assert.equal(field.checked,checked);
    field.checked=!checked;assert.equal(view.evaluate('readInputs()')[key],!checked,'the label must not alter checkbox binding');
  }
  const css=fs.readFileSync(path.resolve(__dirname,'../control-panel/style.css'),'utf8');
  assert.match(css,/label\.checkbox-label[^}]*display:\s*inline-flex[^}]*gap:\s*10px/s);
  assert.match(css,/\.checkbox-label > input\[type=checkbox\][^}]*margin:\s*0[^}]*padding:\s*0/s);
});

test('Available engines groups human names by task and omits disabled diagnostic duplicates',async()=>{
  const view=await fixture();
  view.context.engineFixture={models:[
    {id:'qwen-primary',name:'Qwen 3.5 4B',kinds:['text'],available:true,installed:true,enabled:true},
    {id:'sdxl-choice',name:'SDXL Lightning 8-step',kinds:['image'],available:false,installed:true,enabled:false},
    {id:'whisper-choice',name:'Whisper small',kinds:['asr'],available:false,installed:false,enabled:true},
    {id:'import-validation-qwen2b',name:'Duplicate import diagnostic',kinds:['text'],available:false,installed:true,enabled:false},
  ],by_kind:{text:['qwen-primary','import-validation-qwen2b'],image:['sdxl-choice'],asr:['whisper-choice']}};
  view.evaluate('renderEngineCatalog(engineFixture)');
  const groups=view.node('#models').children;
  assert.deepEqual(groups.map(group=>group.children[0].textContent),['Text and vision','Image generation','Transcription']);
  const text=view.node('#models').textContent;
  for(const value of ['Qwen 3.5 4B','Available','SDXL Lightning 8-step','Disabled','Whisper small','Not installed'])assert.ok(text.includes(value),value);
  for(const value of ['qwen-primary','sdxl-choice','whisper-choice','import-validation','Duplicate import diagnostic'])assert.ok(!text.includes(value),value);
});

test('catalog availability events refresh only the engine summary and preserve the current draft',async()=>{
  const view=await fixture();view.field('prompt').value='Keep MY draft';const field=view.field('prompt');const file=view.attach('image');
  view.context.engineEvent={type:'studio-model-catalog',detail:{models:[{id:'choice',name:'Current model',kinds:['text'],available:false,installed:true,enabled:false}],by_kind:{text:['choice']}}};
  view.evaluate('document.dispatchEvent(engineEvent)');assert.ok(view.node('#models').textContent.includes('Disabled'));
  view.context.engineEvent.detail.models[0]={...view.context.engineEvent.detail.models[0],enabled:true,available:true};
  view.evaluate('document.dispatchEvent(engineEvent)');assert.ok(view.node('#models').textContent.includes('Available'));
  assert.ok(!view.node('#models').textContent.includes('Disabled'));
  assert.equal(view.field('prompt'),field);assert.equal(field.value,'Keep MY draft');
  assert.equal(view.evaluate('attachments.get("image")'),file);
  assert.equal(requestTo(view,'/jobs').length,0);assert.equal(requestTo(view,'/storage/choose').length,0);
});


test('system context distinguishes actual zero CPU, battery mode and unavailable readings',async()=>{
 const view=await fixture();
 const context=value=>JSON.parse(view.evaluate('JSON.stringify(runtimeContext('+JSON.stringify(value)+'))'));
 assert.equal(context({cpu_percent:0,power:{plugged_in:true,percent:84}})[0].value,'0%');
 assert.equal(context({cpu_percent:12.4,power:{plugged_in:true,percent:84}})[1].value,'Plugged in · 84%');
 assert.equal(context({cpu_percent:52,power:{plugged_in:false,percent:39}})[1].value,'Battery · 39%');
 assert.equal(context({cpu_percent:null,power:null})[0].value,'Unavailable');
 assert.equal(context({cpu_percent:105,power:{plugged_in:true,percent:500}})[1].value,'Plugged in');
 assert.equal(context({}).length,1);
});
function state(jobs=[],calendar={}){return {health:{},resources:{},jobs:{jobs,calendar},errors:[]};}
const tick=()=>new Promise(resolve=>setImmediate(resolve));
test('today counter uses all-history execution summary rather than the current page size',async()=>{
 const view=await fixture({reading:async()=>state([{id:'one'}],{today:103,active:2,matching:150,has_more:false})});
 assert.equal(view.node('#queue-count').textContent,'2 active · 103 today');
 assert.match(view.node('#queue-count').title,/started.*local calendar/);
 assert.equal(view.node('#queue-pages').hidden,true);
});
test('calendar pagination is bounded and previous/next request the selected day only',async()=>{
 const view=await fixture({reading:async options=>state([{id:'one'}],{today:83,active:0,matching:83,has_more:options.offset<80,limit:40})});
 view.node('#queue-filter').value='today';view.node('#queue-filter').onchange();await tick();
 assert.equal(view.reads.at(-1).period,'today');assert.equal(view.reads.at(-1).offset,0);
 assert.equal(view.node('#queue-pages').hidden,false);assert.equal(view.node('#queue-previous').disabled,true);
 view.node('#queue-next').onclick();await tick();assert.equal(view.reads.at(-1).offset,40);
 assert.equal(view.node('#queue-previous').disabled,false);
 view.node('#queue-previous').onclick();await tick();assert.equal(view.reads.at(-1).offset,0);
 view.node('#queue-filter').value='completed';view.node('#queue-filter').onchange();await tick();
 assert.equal(view.reads.at(-1).period,'all');assert.equal(view.node('#queue-pages').hidden,true);
});
test('a late date response cannot overwrite a newer date filter and the pending view is fetched',async()=>{
 let settleToday;
 const view=await fixture({reading:async options=>options.period==='today'?new Promise(resolve=>{settleToday=resolve}):state([{id:options.period}],{today:10,active:0,matching:1,limit:40,has_more:false})});
 view.node('#queue-filter').value='today';view.node('#queue-filter').onchange();
 view.node('#queue-filter').value='yesterday';view.node('#queue-filter').onchange();
 settleToday(state([{id:'stale-today'}],{today:999,active:0,matching:1,limit:40,has_more:false}));await tick();
 assert.equal(view.reads.at(-1).period,'yesterday');
 assert.equal(view.updates.at(-1).jobs[0].id,'yesterday');
 assert.ok(view.updates.every(update=>!update.jobs.some(job=>job.id==='stale-today')));
 assert.equal(view.node('#queue-count').textContent,'0 active · 10 today');
});


test('media submission defaults to Studio outputs without opening a folder dialog',async()=>{
 const view=await fixture({kind:'image',route:call=>call.url.startsWith('/files/upload?')?response({token:'upload:default-image'}):undefined});
 view.field('prompt').value='My task';view.attach('image');await view.submit();
 assert.equal(requestTo(view,'/storage/choose').length,0);
 assert.deepEqual(requestTo(view,'/storage/default')[0].body,{kind:'image'});
 assert.equal(requestTo(view,'/jobs')[0].body.destination,'default-folder');
 assert.equal(new URLSearchParams(uploads(view)[0].url.split('?')[1]).get('destination'),'default-folder');
 assert.match(view.node('#storage-location').textContent,/Default:.*output(?:s| folder)/);
});

test('a chosen folder can be reset to the fixed default without discarding the task draft',async()=>{
 const view=await fixture({kind:'image',route:call=>call.url==='/storage/choose'?response({id:'chosen',location:'Personal folder'}):undefined});
 view.field('prompt').value='Keep this draft';await view.node('#choose-storage').onclick();
 assert.equal(view.node('#reset-storage').hidden,false);view.node('#reset-storage').onclick();
 assert.equal(view.evaluate('storage'),null);assert.equal(view.field('prompt').value,'Keep this draft');
 await view.submit();assert.equal(requestTo(view,'/jobs')[0].body.destination,'default-folder');
});

test('default output failure keeps the draft and does not silently submit elsewhere',async()=>{
 const view=await fixture({kind:'image',route:call=>call.url==='/storage/default'?response({error:'Output folder unavailable'},false):undefined});
 view.field('prompt').value='Keep this task';await view.submit();
 assert.equal(requestTo(view,'/jobs').length,0);assert.equal(requestTo(view,'/storage/choose').length,0);
 assert.equal(view.field('prompt').value,'Keep this task');assert.match(view.node('#message').textContent,/unavailable/);
});
