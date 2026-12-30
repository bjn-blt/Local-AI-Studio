(function(root){
  'use strict';
  const $=selector=>document.querySelector(selector), el=(tag,cls,text)=>{const node=document.createElement(tag);if(cls)node.className=cls;if(text!==undefined)node.textContent=text;return node;};
  let catalog={models:[],by_kind:{},defaults:{}},kind='pipeline',selected='',tuning={},stageModels={},stageTuning={},busy=false,loaded=false,loadError='';
  const stages=[['text','Planning'],['image','Images'],['video','Animation'],['tts','Narration'],['asr','Subtitles'],['music','Music']];
  async function api(url,body){const response=await fetch(url,body===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});const value=await response.json();if(!response.ok)throw Error(value.error||response.statusText);return value;}
  const model=id=>catalog.models.find(item=>item.id===id);
  const choices=task=>(catalog.by_kind?.[task]||[]).map(item=>typeof item==='string'?model(item):item).filter(Boolean);
  const usable=item=>item&&item.enabled!==false&&item.installed!==false&&item.available!==false;
  const defaultId=task=>{const preferred=catalog.defaults?.[task];return (usable(model(preferred))&&preferred)||choices(task).find(usable)?.id||preferred||'';};
  const schema=item=>item?.tuning_schema?.properties||item?.tuning_schema||{};
  const defaults=item=>{const values={...item?.tuning_defaults};for(const [key,spec] of Object.entries(schema(item)))if(values[key]===undefined&&spec.default!==undefined)values[key]=spec.default;return values;};
  const changed=()=>$('#job-form')?.dispatchEvent(new Event('change',{bubbles:true}));
  const blocked=()=>busy||$('#submit')?.disabled===true;
  function applyLegacyLimits(){
    const item=model(selected),fields=[...($('#fields')?.querySelectorAll('input,select,textarea')||[])];
    const field=name=>fields.find(node=>node.name===name);
    const cap=field('max_length');if(cap){if(!cap.dataset.originalMax)cap.dataset.originalMax=cap.max||'1024';const maximum=item?.limits?.max_length||Number(cap.dataset.originalMax);cap.max=maximum;if(cap.options)for(const option of cap.options)option.disabled=Number(option.value)>maximum;if(Number(cap.value)>maximum)cap.value=maximum;}
    if(kind==='asr'){const old=field('model');if(old){old.closest('label').hidden=true;old.value=item?.execution?.model_key||'turbo';}const task=field('task');if(task){for(const option of task.options)if(option.value==='translate')option.disabled=item?.limits?.supports_translate===false;if(item?.limits?.supports_translate===false&&task.value==='translate')task.value='transcribe';}}
    if(kind==='tts'){const fixed=item&&item.adapter!=='kokoro';for(const key of ['voice','lang']){const control=field(key);if(control){control.closest('label').hidden=!!fixed;if(key==='lang'&&fixed)control.value='en-us';}}}
  }
  function modelSelect(task,id,onChange){
    const select=el('select');select.ariaLabel=task==='pipeline'?'Pipeline model':task+' model';select.disabled=busy;
    if(id&&!choices(task).some(item=>item.id===id)){const option=el('option','',id+' · unavailable');option.value=id;option.disabled=true;select.append(option);}
    for(const item of choices(task)){const option=el('option','',item.name+(!usable(item)?' · '+(item.reason||'Unavailable'):''));option.value=item.id;option.disabled=!usable(item);select.append(option);}
    select.value=id;select.addEventListener('change',()=>{if(blocked())return;onChange(select.value);changed();});return select;
  }
  function tuningFields(item,values,onChange){
    const holder=el('div','model-tuning-grid');
    for(const [key,spec] of Object.entries(schema(item))){
      if(!spec||typeof spec!=='object')continue;
      const label=el('label','',spec.label||key.replaceAll('_',' ').replace(/^./,part=>part.toUpperCase()));let field;
      const options=spec.values||spec.enum;
      if(options){field=el('select');for(const value of options){const option=el('option','',String(value));option.value=String(value);field.append(option);}}
      else{field=el('input');if(spec.type==='bool'||spec.type==='boolean')field.type='checkbox';else if(['int','integer','number'].includes(spec.type)){field.type='number';field.min=spec.min??spec.minimum;field.max=spec.max??spec.maximum;field.step=spec.type==='int'||spec.type==='integer'?'1':String(spec.step||.05);}else{field.type='text';field.maxLength=spec.max_length||spec.maxLength||1000;}}
      field.name='model_tuning_'+key;field.disabled=busy;
      if(field.type==='checkbox')field.checked=values[key]===true;else if(values[key]!==undefined)field.value=values[key];
      if(spec.description)field.title=spec.description;
      field.addEventListener('input',()=>{if(blocked())return;let value=field.type==='checkbox'?field.checked:field.value;if(['int','integer','number'].includes(spec.type)||options&&typeof options[0]==='number')value=value===''?undefined:Number(value);if(value===undefined)delete values[key];else values[key]=value;onChange(values);});
      if(field.type==='checkbox'){const caption=el('span','',label.textContent);label.textContent='';label.className='checkbox-label';label.append(field,caption);}else label.append(field);holder.append(label);
    }
    return holder;
  }
  function render(){
    const container=$('#model-controls');if(!container)return;container.replaceChildren();container.hidden=false;
    if(!loaded){container.append(el('p','hint',loadError||'Loading model choices…'));return;}
    applyLegacyLimits();
    if(kind==='pipeline'){
      const details=el('details','model-stage-settings'),summary=el('summary','','Models and generation settings');details.append(summary,el('p','hint','Choose each pipeline stage. Animation and music selections apply when those stages are enabled.'));
      let available=0;
      for(const [task,title] of stages){if(!choices(task).length)continue;available++;const group=el('section','stage-model');const label=el('label','',title);
        label.append(modelSelect(task,stageModels[task],value=>{stageModels[task]=value;stageTuning[task]=defaults(model(value));render();}));group.append(label);
        const advanced=el('details','stage-tuning');advanced.append(el('summary','','Generation settings'),tuningFields(model(stageModels[task]),stageTuning[task]||{},value=>stageTuning[task]=value));group.append(advanced);details.append(group);
      }
      if(available)container.append(details);else container.hidden=true;return;
    }
    if(!choices(kind).length&&!selected){container.hidden=true;return;}
    const label=el('label','','Model');label.append(modelSelect(kind,selected,value=>{selected=value;tuning=defaults(model(value));render();}));container.append(label);
    const item=model(selected),overview=el('div','model-overview');overview.append(el('span','hint',item?.description||item?.reason||'Choose an available model.'));
    const learn=el('button','secondary','Architecture and weights');learn.type='button';learn.disabled=!item;learn.onclick=()=>openDialog('architecture',selected);overview.append(learn);container.append(overview);
    if(!usable(item))container.append(el('p','hint error',item?.reason||'This model is not available. Select another model.'));
    if(Object.keys(schema(item)).length){const advanced=el('details','model-stage-settings');advanced.append(el('summary','','Generation settings'),el('p','hint','Inference controls only. These settings do not train or rewrite the model weights.'),tuningFields(item,tuning,value=>tuning=value));container.append(advanced);}
  }
  function setKind(value){kind=value;selected=defaultId(kind);tuning=defaults(model(selected));stageModels={};stageTuning={};for(const [task] of stages){const id=defaultId(task);if(id){stageModels[task]=id;stageTuning[task]=defaults(model(id));}}render();}
  function getInput(){if(!loaded)return {};if(kind==='pipeline')return {stage_models:{...stageModels},stage_tuning:Object.fromEntries(Object.entries(stageTuning).map(([key,value])=>[key,{...value}]))};if(!selected)return {};const value={model_id:selected,tuning:{...tuning}},item=model(selected);if(kind==='decision'&&item?.limits?.max_length){const field=[...($('#fields')?.querySelectorAll('input,select,textarea')||[])].find(node=>node.name==='max_length');value.max_length=Math.min(Number(field?.value)||item.limits.max_length,item.limits.max_length);}if(kind==='asr'&&item?.execution?.model_key)value.model=item.execution.model_key;if(kind==='tts'&&item&&item.adapter!=='kokoro'){value.voice=undefined;value.lang='en-us';}return value;}
  function restore(values={}){if(values.model_id){selected=values.model_id;tuning={...defaults(model(selected)),...values.tuning};}if(values.stage_models)stageModels={...stageModels,...values.stage_models};if(values.stage_tuning)for(const [task,value] of Object.entries(values.stage_tuning))stageTuning[task]={...defaults(model(stageModels[task])),...value};render();changed();}
  function setBusy(value){busy=!!value;for(const node of $('#model-controls')?.querySelectorAll('input,select,button')||[])node.disabled=busy;}
  async function reload(){const value=await api('/model-catalog');catalog={models:[],by_kind:{},defaults:{},...value};loaded=true;loadError='';if(!selected&&kind!=='pipeline')selected=defaultId(kind);if(kind==='pipeline'&&!Object.keys(stageModels).length){for(const [task] of stages){const id=defaultId(task);if(id){stageModels[task]=id;stageTuning[task]=defaults(model(id));}}}render();if(typeof CustomEvent==='function'&&typeof document.dispatchEvent==='function')document.dispatchEvent(new CustomEvent('studio-model-catalog',{detail:catalog}));return catalog;}

  let dialogView='library',dialogModel='';
  function openDialog(view='library',id=selected){if(root.StudioModelImport?.isBusy())return;dialogView=view==='architecture'?'explorer':view;dialogModel=id;renderDialog();const dialog=$('#model-dialog');if(!dialog.open)dialog.showModal();}
  function renderDialog(){
    if(root.StudioModelImport?.isBusy())return;root.StudioModelImport?.destroy();root.StudioExplorer?.destroy();root.StudioNativeSetup?.destroy();const body=$('#model-dialog-body');body.replaceChildren();for(const button of $('#model-dialog-tabs').querySelectorAll('button'))button.ariaSelected=String(button.dataset.view===dialogView);
    $('#model-graph-entry').hidden=dialogView!=='explorer';
    if(dialogView==='library')renderLibrary(body);else if(dialogView==='explorer')renderExploration(body);else renderImport(body);
  }
  function renderLibrary(body){
    root.StudioNativeSetup?.mount(body,{onInstalled:async()=>{await reload();if(dialogView==='library'&&$('#model-dialog').open)renderDialog();changed();}});
    body.append(el('p','hint','Enable or disable registered choices. Disabling a choice does not delete its weights or change saved tasks.'));
    for(const item of catalog.models){const row=el('section','model-library-row'),description=el('div');description.append(el('h3','',item.name),el('p','hint',item.reason||item.description||item.adapter||''));const actions=el('div','model-actions');const learn=el('button','secondary','Inspect');learn.type='button';learn.onclick=()=>{dialogView='explorer';dialogModel=item.id;renderDialog();};const toggle=el('button','secondary',item.enabled===false?'Enable':'Disable');toggle.type='button';toggle.disabled=busy;toggle.onclick=async()=>{if(blocked())return;toggle.disabled=true;try{await api('/models/enabled',{id:item.id,enabled:item.enabled===false});await reload();renderDialog();changed();}catch(error){description.append(el('p','error',error.message));toggle.disabled=false;}};actions.append(learn,toggle);row.append(description,actions);body.append(row);}
  }
  function describe(value){return typeof value==='string'?value:JSON.stringify(value,null,2);}
  function renderExploration(body){
    const overview=el('details','architecture-section');
    root.StudioExplorer?.mount(body,{catalog,modelId:dialogModel,overview,onModelChange:id=>{dialogModel=id;renderArchitecture(overview,id);},onComponentChange:role=>renderArchitecture(overview,dialogModel,role)});
  }
  function renderArchitecture(body,id,role=''){
    body.replaceChildren(el('summary','','Architecture overview'));const item=model(id);if(!item){body.append(el('p','hint','Select a registered model to view its architecture.'));return;}
    body.append(el('h3','',item.name),el('p','hint',item.description||''),el('p','learning-note','Weights are the pretrained numerical values stored in model files. Generation settings control inference; they do not train or rewrite those values. This overview describes registered component roles, not a live activation trace.'));
    const flow=el('div','architecture-flow'),detail=el('div','architecture-detail');
    const blocks=[{role:'Input',description:'Your prompt or uploaded media is validated, tokenized or encoded before the model runs.'},...(item.components||[]),{role:'Output',description:'The runtime decodes the result and returns it to the persistent Studio queue.'}];
    let selectedComponent;
    for(const component of blocks){const button=el('button','architecture-node',component.role||'Component');button.type='button';button.onclick=()=>{for(const sibling of flow.children)sibling.ariaPressed=String(sibling===button);detail.replaceChildren(el('h4','',component.role||'Component'));for(const [key,value] of Object.entries(component)){if(value===undefined||key==='role')continue;detail.append(el('div','component-field',key.replaceAll('_',' ')+': '+describe(value)));}};if(component.role===role)selectedComponent=button;flow.append(button);}
    body.append(flow,detail);(selectedComponent||flow.firstChild)?.click();
    for(const [title,value] of [['Architecture',item.architecture],['Execution',item.execution],['Resources',item.resources],['Limits',item.limits],['License',item.license],['Provenance',item.provenance]])if(value){const section=el('details','architecture-section');section.append(el('summary','',title),el('pre','technical-value',describe(value)));body.append(section);}
    body.append(el('p','hint','Use the layer map and tensor table below for actual stored structure. Only ONNX supplies recorded computation edges. File hashes identify registered files; they do not certify output quality.'));
  }
  function renderImport(body){
    if(!root.StudioModelImport){body.append(el('p','hint error','The import form could not load. Reload Studio and try again.'));return;}
    root.StudioModelImport.mount(body,{catalog,isBusy:blocked,onRegistered:async()=>{await reload();changed();}});
  }

  function initialize(){
    $('#open-model-library').onclick=()=>openDialog('library');$('#open-model-learning').onclick=()=>openDialog('explorer');$('#open-model-import').onclick=()=>openDialog('import');$('#model-dialog-close').onclick=()=>$('#model-dialog').close();$('#model-dialog').addEventListener('close',()=>{root.StudioExplorer?.destroy();root.StudioModelImport?.destroy();root.StudioNativeSetup?.destroy();});
    $('#open-model-graph').onclick=()=>$('#model-dialog').close();
    for(const button of $('#model-dialog-tabs').querySelectorAll('button'))button.onclick=()=>{if(root.StudioModelImport?.isBusy())return;dialogView=button.dataset.view;renderDialog();};
    reload().then(()=>{if(!selected&&kind!=='pipeline')setKind(kind);changed();}).catch(error=>{loadError='Model catalog unavailable: '+error.message;render();});
  }
  root.StudioModels={setKind,getInput,restore,setBusy,reload,open:openDialog,selectionLabel:()=>kind==='pipeline'?'Stage-specific model choices':model(selected)?.name||'Default model'};
  initialize();
})(typeof globalThis!=='undefined'?globalThis:this);
