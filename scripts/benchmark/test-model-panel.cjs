const test=require('node:test'),assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs'),path=require('node:path');
// Source-level DOM fixture only; no browser, dialogs or model jobs.
class Element{
  constructor(tag){this.tagName=tag.toUpperCase();this.children=[];this.dataset={};this.style={};this.attributes=new Map();this.value='';this.name='';this.disabled=false;this.hidden=false;this.checked=false;this._text='';}
  append(...nodes){for(const node of nodes){node.parentNode=this;this.children.push(node);}}
  replaceChildren(...nodes){this.children=[];this._text='';this.append(...nodes);}
  set textContent(value){this._text=String(value);this.children=[];}get textContent(){return this._text+this.children.map(node=>node.textContent).join('');}
  get options(){return this.tagName==='SELECT'?this.children:undefined;}get firstChild(){return this.children[0]||null;}
  addEventListener(name,callback){this['on'+name]=callback;}dispatchEvent(event){this['on'+event.type]?.(event);}
  setAttribute(name,value){this.attributes.set(name,String(value));}removeAttribute(name){this.attributes.delete(name);if(name==='src')this.src='';}
  remove(){if(this.parentNode){this.parentNode.children.splice(this.parentNode.children.indexOf(this),1);this.parentNode=null;}}
  closest(tag){let node=this;while(node&&node.tagName!==tag.toUpperCase())node=node.parentNode;return node;}
  querySelectorAll(selector){const tags=selector.split(',').map(value=>value.trim().toUpperCase());return this.children.flatMap(node=>[...(tags.includes(node.tagName)?[node]:[]),...node.querySelectorAll(selector)]);}
  click(){this.onclick?.();}showModal(){this.open=true;}close(){this.open=false;this.dispatchEvent({type:'close'});}
}
const records=[
  {id:'laya-multilingual',name:'Laya multilingual',kinds:['decision'],adapter:'research_laya',limits:{max_length:1024},tuning_schema:{},tuning_defaults:{}},
  {id:'laya-english',name:'Laya English',kinds:['decision'],adapter:'research_laya',limits:{max_length:512},tuning_schema:{},tuning_defaults:{}},
  {id:'kokoro',name:'Kokoro',kinds:['tts'],adapter:'kokoro',components:[{role:'model',description:'Kokoro registered decoder'}],architecture:{family:'StyleTTS'},license:'Apache-2.0',tuning_schema:{normalize:{type:'bool',label:'Normalize'}},tuning_defaults:{normalize:true}},
  {id:'kitten',name:'Kitten',kinds:['tts'],adapter:'kitten',components:[{role:'encoder',description:'Kitten registered encoder'},{role:'decoder',description:'Kitten registered decoder'}],architecture:{family:'Kitten'},license:'Apache-2.0',tuning_schema:{voice:{type:'enum',values:['Jasper','Bella']},volume:{type:'number',min:.1,max:2}},tuning_defaults:{voice:'Jasper',volume:1}},
  {id:'whisper-turbo',name:'Turbo',kinds:['asr'],adapter:'whisper',execution:{model_key:'turbo'},limits:{supports_translate:false}},
  {id:'whisper-small',name:'Small',kinds:['asr'],adapter:'whisper',execution:{model_key:'small'},limits:{supports_translate:true}},
];
async function fixture(route=()=>undefined,realExplorer=false){
  const nodes=new Map(),document={createElement:tag=>new Element(tag),querySelector:selector=>{if(!nodes.has(selector))nodes.set(selector,new Element('div'));return nodes.get(selector);},dispatchEvent(){}};
  for(const view of ['library','explorer','import']){const button=new Element('button');button.dataset.view=view;document.querySelector('#model-dialog-tabs').append(button);}
  const calls=[],catalog={models:records,by_kind:{decision:['laya-multilingual','laya-english'],tts:['kokoro','kitten'],asr:['whisper-turbo','whisper-small']},defaults:{decision:'laya-multilingual',tts:'kokoro',asr:'whisper-turbo'}};
  const explorer={mounts:[],destroyed:0,mount(body,options){this.mounts.push({body,options});if(options.overview)body.append(options.overview);options.onModelChange?.(options.modelId||catalog.models[0]?.id);},destroy(){this.destroyed++;}};
  const importer={mounts:[],destroyed:0,busy:false,mount(body,options){this.mounts.push({body,options});},destroy(){this.destroyed++;},isBusy(){return this.busy;}};
  const context=vm.createContext({document,StudioExplorer:explorer,StudioModelImport:importer,Event:class{constructor(type){this.type=type;}},CustomEvent:class{constructor(type,options){this.type=type;Object.assign(this,options);}},URLSearchParams,AbortController,setTimeout,clearTimeout,fetch:async(url,options)=>{calls.push({url,options});const supplied=await route(url,options);return {ok:true,json:async()=>supplied===undefined?(url==='/model-catalog'?catalog:{}):supplied};}});
  if(realExplorer)vm.runInContext(fs.readFileSync(path.resolve(__dirname,'../control-panel/model-explorer.js'),'utf8'),context);
  vm.runInContext(fs.readFileSync(path.resolve(__dirname,'../control-panel/model-panel.js'),'utf8'),context);await new Promise(resolve=>setImmediate(resolve));
  const node=selector=>document.querySelector(selector);
  function fields(spec){node('#fields').replaceChildren();for(const [name,value,options]of spec){const label=new Element('label'),field=new Element(options?'select':'input');field.name=name;field.value=value;field.max='1024';if(options)for(const value of options){const option=new Element('option');option.value=String(value);field.append(option);}label.append(field);node('#fields').append(label);}}
  return {api:context.StudioModels,node,fields,calls,explorer,importer,field:name=>node('#fields').querySelectorAll('input,select,textarea').find(item=>item.name===name)};
}
test('Laya token limit is visible, selectable and preserved in the submitted model overrides',async()=>{
  const view=await fixture();view.fields([['max_length','1024',[512,1024]]]);view.api.setKind('decision');view.api.restore({model_id:'laya-english'});
  assert.equal(Number(view.field('max_length').value),512);assert.equal(view.field('max_length').options[1].disabled,true);assert.equal(view.api.getInput().max_length,512);
  view.api.restore({model_id:'laya-multilingual'});assert.equal(view.field('max_length').options[1].disabled,false);
});
test('Whisper selection controls the hidden legacy model and actual translation compatibility',async()=>{
  const view=await fixture();view.fields([['model','small',['small','turbo']],['task','translate',['transcribe','translate','translate_via_text']]]);view.api.setKind('asr');
  assert.equal(view.field('model').value,'turbo');assert.equal(view.field('model').closest('label').hidden,true);assert.equal(view.field('task').value,'transcribe');
  assert.equal(view.api.getInput().model,'turbo');view.api.restore({model_id:'whisper-small'});assert.equal(view.api.getInput().model,'small');assert.equal(view.field('task').options[1].disabled,false);
});
test('Kitten uses its own tuning voice and hides irrelevant Kokoro controls without touching text',async()=>{
  const view=await fixture();view.fields([['voice','af_heart',['af_heart']],['lang','en-gb',['en-us','en-gb']],['text','Keep MY words unchanged.']]);view.api.setKind('tts');view.api.restore({model_id:'kitten',tuning:{voice:'Bella',volume:1.2}});
  assert.equal(view.field('voice').closest('label').hidden,true);assert.equal(view.field('lang').value,'en-us');assert.equal(view.field('text').value,'Keep MY words unchanged.');
  assert.equal(view.api.getInput().tuning.voice,'Bella');assert.equal(view.api.getInput().voice,undefined);view.api.restore({model_id:'kokoro'});assert.equal(view.field('voice').closest('label').hidden,false);
});
test('initial load is read-only and the busy hook disables model controls',async()=>{
  const view=await fixture();assert.ok(view.calls.every(call=>!call.options?.method));view.api.setKind('decision');view.api.setBusy(true);
  assert.ok(view.node('#model-controls').querySelectorAll('input,select,button').every(node=>node.disabled));view.api.setBusy(false);
  assert.equal(view.api.getInput().model_id,'laya-multilingual');
});
test('the three Models actions open their matching tabs without changing the creation draft',async()=>{
  const view=await fixture();view.fields([['text','Keep MY task words.']]);view.api.setKind('tts');
  view.api.restore({model_id:'kitten',tuning:{voice:'Bella',volume:1.2}});
  const before=JSON.stringify(view.api.getInput());
  for(const [id,tab] of [['open-model-library','library'],['open-model-learning','explorer'],['open-model-import','import']]){
    assert.equal(typeof view.node('#'+id).onclick,'function',`${id} is an active entry point`);
    view.node('#'+id).onclick();
    assert.equal(view.node('#model-dialog').open,true);
    for(const button of view.node('#model-dialog-tabs').querySelectorAll('button'))assert.equal(button.ariaSelected,String(button.dataset.view===tab));
    assert.equal(view.node('#model-graph-entry').hidden,tab!=='explorer');
    assert.equal(JSON.stringify(view.api.getInput()),before);
    assert.equal(view.field('text').value,'Keep MY task words.');
  }
  assert.equal(view.explorer.mounts.length,1);assert.equal(view.importer.mounts.length,1);
  assert.ok(view.calls.every(call=>!call.options?.method),'navigation never changes model registrations or starts model work');
});
test('Import weights opens the guided importer with reviewed catalog choices and preserves the task draft',async()=>{
  const view=await fixture();view.fields([['text','My original words.']]);view.api.setKind('tts');
  view.api.open('import');const current=view.importer.mounts.at(-1);
  assert.equal(current.body,view.node('#model-dialog-body'));
  assert.ok(current.options.catalog.models.some(item=>item.id==='kitten'));
  assert.equal(current.options.isBusy(),false);
  await current.options.onRegistered();
  assert.equal(view.api.getInput().model_id,'kokoro');assert.equal(view.field('text').value,'My original words.');
  assert.ok(view.calls.every(call=>!call.options?.method),'opening and refreshing the form never imports files');
  const before=view.importer.destroyed;view.node('#model-dialog').close();assert.equal(view.importer.destroyed,before+1);
});
test('active model imports cannot be displaced by a competing model tab or entry point',async()=>{
  const view=await fixture();view.api.open('import');view.importer.busy=true;
  const before=view.importer.mounts.length,disposed=view.importer.destroyed;
  view.api.open('library');
  for(const id of ['open-model-library','open-model-learning','open-model-import'])view.node('#'+id).onclick();
  view.node('#model-dialog-tabs').querySelectorAll('button').find(button=>button.dataset.view==='explorer').onclick();
  assert.equal(view.importer.mounts.length,before);assert.equal(view.importer.destroyed,disposed);
  assert.equal(view.explorer.mounts.length,0);
  view.importer.busy=false;view.api.open('library');assert.ok(view.importer.destroyed>disposed);
});

test('tuning checkboxes use the shared spaced label while retaining their boolean binding',async()=>{
  const view=await fixture();view.fields([['text','Keep this draft.']]);view.api.setKind('tts');
  const checkbox=view.node('#model-controls').querySelectorAll('input').find(field=>field.type==='checkbox');
  assert.ok(checkbox);assert.equal(checkbox.checked,true);assert.match(checkbox.parentNode.className,/\bcheckbox-label\b/);
  assert.equal(checkbox.parentNode.children[0],checkbox);assert.equal(checkbox.parentNode.children[1].textContent,'Normalize');
  checkbox.checked=false;checkbox.oninput();assert.equal(view.api.getInput().tuning.normalize,false);
  assert.equal(view.field('text').value,'Keep this draft.');
});

test('the combined architecture tab follows the explored model and releases its view on navigation or close',async()=>{
  const view=await fixture();view.fields([['text','My independent draft.']]);view.api.setKind('tts');
  view.node('#open-model-learning').onclick();
  assert.equal(view.node('#model-dialog').open,true);assert.equal(view.explorer.mounts.length,1);
  const first=view.explorer.mounts[0];assert.equal(first.body,view.node('#model-dialog-body'));assert.equal(view.node('#model-graph-entry').hidden,false);
  assert.equal(first.options.modelId,'kokoro');assert.ok(first.options.catalog.models.some(item=>item.id==='kitten'));
  first.options.onModelChange('kitten');
  assert.equal(view.api.getInput().model_id,'kokoro','exploring a model must not change the active create-form selection');
  first.options.onComponentChange('decoder');
  assert.match(view.node('#model-dialog-body').textContent,/Kitten registered decoder/,'the architecture overview follows the explorer');
  assert.equal(view.node('#model-dialog-body').querySelectorAll('select').length,0,'architecture must not add its own model selector');
  const beforeTab=view.explorer.destroyed;
  view.node('#model-dialog-tabs').querySelectorAll('button').find(button=>button.dataset.view==='library').onclick();
  assert.ok(view.explorer.destroyed>beforeTab);assert.equal(view.field('text').value,'My independent draft.');assert.equal(view.node('#model-graph-entry').hidden,true);
  view.api.open('architecture','kitten');
  assert.equal(view.explorer.mounts.at(-1).options.modelId,'kitten','legacy architecture links use the combined explorer');
  assert.equal(view.node('#model-dialog-tabs').querySelectorAll('button').find(button=>button.dataset.view==='explorer').ariaSelected,'true');
  const beforeClose=view.explorer.destroyed;view.node('#model-dialog').close();assert.ok(view.explorer.destroyed>beforeClose);
});

test('real explorer and architecture overview share model and component choices without editing the task',async()=>{
  const view=await fixture(url=>{
    if(url.endsWith('/structure')){const id=url.split('/')[2],item=records.find(item=>item.id===id);return {name:item.name,components:(item.components||[]).map(component=>({...component,format:'onnx',supported:true,tensor_count:1,stored_parameters:8,stored_tensor_bytes:32,dtypes:{F32:1}}))};}
    if(url.includes('/hierarchy?'))return {items:[],total:0,offset:0,limit:48};
  },true);
  view.fields([['text','Keep MY model draft.']]);view.api.setKind('tts');view.api.open('explorer');
  await new Promise(resolve=>setImmediate(resolve));
  const body=view.node('#model-dialog-body'),select=label=>body.querySelectorAll('select').find(node=>node.ariaLabel===label);
  const modelSelect=select('Model to explore'),componentSelect=select('Component to explore');assert.ok(modelSelect);assert.ok(componentSelect);
  assert.equal(body.querySelectorAll('select').length,3,'one model, one component and one optional comparison selector');
  assert.match(body.textContent,/Kokoro registered decoder/);assert.match(body.textContent,/StyleTTS/);
  const overview=body.querySelectorAll('details').find(node=>node.firstChild?.textContent==='Architecture overview');assert.ok(overview);assert.ok(!overview.open,'educational details start folded');overview.open=true;
  modelSelect.value='kitten';await modelSelect.onchange();await new Promise(resolve=>setImmediate(resolve));
  assert.match(overview.textContent,/Kitten registered encoder/);assert.ok(!overview.textContent.includes('StyleTTS'));assert.equal(overview.open,true,'selection preserves the open overview');
  componentSelect.value='decoder';componentSelect.onchange();
  const selectedRole=overview.querySelectorAll('button').find(node=>node.ariaPressed==='true');assert.equal(selectedRole.textContent,'decoder');
  assert.equal(view.api.getInput().model_id,'kokoro');assert.equal(view.field('text').value,'Keep MY model draft.');
  assert.ok(!view.calls.some(call=>call.options?.method),'exploration remains read-only');
  view.node('#model-dialog').close();
});

test('the explorer graph canvas entry releases its embedded viewer without editing the creation draft',async()=>{
  const view=await fixture();view.fields([['text','Keep this exact draft.']]);view.api.setKind('tts');
  view.node('#open-model-learning').onclick();const before=view.explorer.destroyed;
  view.node('#open-model-graph').onclick();
  assert.equal(view.node('#model-dialog').open,false);assert.equal(view.explorer.destroyed,before+1);
  assert.equal(view.field('text').value,'Keep this exact draft.');assert.equal(view.api.getInput().model_id,'kokoro');
});
