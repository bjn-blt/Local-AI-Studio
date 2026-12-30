(function(root){
  'use strict';
  // Only metadata supplied by the registered-model loader reaches this view.
  // This renderer never fetches files, evaluates model code or invents dataflow.
  const NS='http://www.w3.org/2000/svg',MAX_NODES=80,PAGE_SIZE=48;
  const literal=(value,limit=2048)=>String(value??'').slice(0,limit);
  const element=(tag,cls,text)=>{const node=document.createElement(tag);if(cls)node.className=cls;if(text!==undefined)node.textContent=literal(text);return node;};
  const svgElement=(tag,attributes={})=>{const node=document.createElementNS(NS,tag);for(const [key,value]of Object.entries(attributes))node.setAttribute(key,literal(value));return node;};
  const control=(title,action,cls='')=>{const node=element('button',cls,title);node.type='button';node.onclick=action;return node;};
  const count=value=>Number.isFinite(Number(value))?Number(value).toLocaleString():'Unknown';
  const bytes=value=>{if(value===null||value===undefined||!Number.isFinite(Number(value)))return 'Unknown';let found=Number(value);for(const unit of ['B','KiB','MiB','GiB','TiB']){if(found<1024||unit==='TiB')return found.toLocaleString(undefined,{maximumFractionDigits:1})+' '+unit;found/=1024;}};
  function bounded(value,depth=0){
    if(depth>5)return '[Further metadata omitted]';
    if(value===null||typeof value==='boolean'||typeof value==='number')return value;
    if(typeof value==='string')return literal(value);
    if(Array.isArray(value))return value.slice(0,40).map(item=>bounded(item,depth+1));
    if(value&&typeof value==='object')return Object.fromEntries(Object.entries(value).slice(0,40).map(([key,item])=>[literal(key,100),bounded(item,depth+1)]));
    return literal(value);
  }
  function mount(host,{load,onStatus,onNavigate,initial,initialParent=''}={}){
    if(!host||typeof load!=='function')throw Error('The structure canvas needs a host and a registered metadata loader.');
    const state={dead:false,serial:0,controller:null,page:null,parent:literal(initialParent),offset:0,query:'',scale:1,x:0,y:0,drag:null,moved:false};
    const shell=element('section','structure-canvas'),toolbar=element('div','structure-navigation'),crumbs=element('nav','structure-breadcrumbs'),kind=element('span','structure-kind'),pager=element('div','structure-pager'),previous=control('Previous',()=>navigate({offset:Math.max(0,state.offset-PAGE_SIZE)})),next=control('Next',()=>navigate({offset:state.offset+PAGE_SIZE})),pageLabel=element('span');
    crumbs.ariaLabel='Model structure location';pager.append(pageLabel,previous,next);toolbar.append(crumbs,kind,pager);
    const stage=element('div','structure-stage'),viewport=element('div','structure-viewport'),svg=svgElement('svg',{viewBox:'0 0 1000 720',preserveAspectRatio:'xMidYMin meet','aria-label':'Interactive registered model structure',role:'group'}),drawing=svgElement('g'),empty=element('p','structure-empty','Reading registered metadata…'),note=element('p','structure-note');
    viewport.tabIndex=0;viewport.setAttribute('role','region');viewport.ariaLabel='Model structure canvas. Arrow keys pan, plus and minus zoom, zero resets the view.';svg.append(drawing);viewport.append(svg,empty);stage.append(viewport);
    const inspector=element('aside','structure-inspector'),inspectorHeading=element('div','structure-panel-heading'),inspectorTitle=element('h2'),closeInspector=control('Close',()=>{inspector.hidden=true;viewport.focus();}),inspectorBody=element('div','structure-inspector-body');closeInspector.ariaLabel='Close model details';inspectorHeading.append(inspectorTitle,closeInspector);inspector.append(inspectorHeading,inspectorBody);inspector.hidden=true;stage.append(inspector);
    const search=element('section','structure-find'),searchHeader=element('div','structure-panel-heading'),searchTitle=element('h2','','Find in model'),searchClose=control('Close',()=>{search.hidden=true;viewport.focus();}),searchForm=element('form','structure-find-form'),searchLabel=element('label','','Name, shape or data type'),searchInput=element('input'),searchRun=control('Find',()=>{}),searchClear=control('Clear search',()=>{searchInput.value='';navigate({query:'',offset:0});}),searchNote=element('p','structure-note','Search reads registered metadata only. Results stay bounded to one page.');
    searchInput.type='search';searchInput.maxLength=200;searchInput.placeholder='For example, encoder or F16';searchInput.ariaLabel='Find in registered model metadata';searchRun.type='submit';searchClose.ariaLabel='Close model search';searchLabel.append(searchInput);searchHeader.append(searchTitle,searchClose);searchForm.append(searchLabel,searchRun,searchClear);search.append(searchHeader,searchForm,searchNote);search.hidden=true;stage.append(search);shell.append(toolbar,stage,note);host.append(shell);
    function report(message,tone=''){if(!state.dead)onStatus?.(literal(message,500),tone);}
    function transform(){drawing.setAttribute('transform',`translate(${state.x} ${state.y}) scale(${state.scale})`);}
    function zoom(factor,at={x:500,y:300}){if(state.dead)return;const old=state.scale,scale=Math.max(.12,Math.min(3,old*factor));state.x=at.x-(at.x-state.x)*scale/old;state.y=at.y-(at.y-state.y)*scale/old;state.scale=scale;transform();}
    function resetZoom(){if(state.dead)return;state.scale=1;state.x=0;state.y=0;transform();}
    function targetAction(target){if(!state.dead&&target&&typeof target.modelId==='string')onNavigate?.(bounded(target));}
    function go(node){if(node.target)targetAction(node.target);else if(node.expandable)navigate({parent:literal(node.id),offset:0,query:''});}
    function metadataRows(container,metadata){
      const list=element('dl','structure-metadata');
      for(const [key,value]of Object.entries(metadata||{}).slice(0,36)){
        if(value===undefined||value===null)continue;
        const label=key.replace(/_/g,' '),title=label.charAt(0).toUpperCase()+label.slice(1),term=element('dt','',title),description=element('dd');
        description.textContent=typeof value==='object'?JSON.stringify(bounded(value),null,2):literal(value);list.append(term,description);
      }
      container.append(list);
    }
    function inspect(node){
      if(state.dead)return;search.hidden=true;inspector.hidden=false;inspectorTitle.textContent=literal(node.label||node.id,300);inspectorBody.replaceChildren();
      if(node.kind)inspectorBody.append(element('p','structure-kind',node.kind.charAt(0).toUpperCase()+node.kind.slice(1)));
      if(node.expandable||node.target)inspectorBody.append(control(node.kind==='group'?'Open group':'Open component',()=>go(node),'structure-open'));
      metadataRows(inspectorBody,node.metadata||{});
      if(!Object.keys(node.metadata||{}).length)inspectorBody.append(element('p','structure-note','No additional metadata is available for this entry.'));
      closeInspector.focus();
    }
    function showModelProperties(){
      if(!state.page||state.dead)return;inspect({label:state.page.title||'Model details',kind:state.page.kind==='containment'?'Stored tensor hierarchy':'Registered model details',metadata:{...state.page.details,description:state.page.description,scope:state.page.note||state.page.scope}});
    }
    function find(){if(state.dead)return;inspector.hidden=true;search.hidden=false;searchInput.value=state.query;searchInput.focus();}
    function nodeText(group,x,y,value,cls){const line=svgElement('text',{x,y,class:cls});line.textContent=literal(value,100);group.append(line);return line;}
    function renderNode(node,x,y,isRoot=false){
      const group=svgElement('g',{transform:`translate(${x} ${y})`,class:'structure-node'+(isRoot?' is-root':''),tabindex:'0',role:'button','aria-label':literal(node.label||node.id,500)+'. '+(node.expandable?'Open group or inspect details.':'Inspect details.')});
      group.append(svgElement('rect',{width:300,height:100,rx:8}));
      const title=svgElement('title');title.textContent=literal(node.label||node.id);group.append(title);
      const label=literal(node.label||node.id,80);nodeText(group,16,27,label.length>37?label.slice(0,35)+'…':label,'structure-node-title');
      const metadata=node.metadata||{},type=literal(node.kind||'Entry',24);nodeText(group,16,48,type.charAt(0).toUpperCase()+type.slice(1)+(node.expandable?' · Open to explore':''),'structure-node-kind');
      const details=[];if(metadata.tensor_count!=null)details.push(count(metadata.tensor_count)+' tensors');if(metadata.dtype)details.push(literal(metadata.dtype,35));if(Array.isArray(metadata.shape))details.push('['+metadata.shape.join(' × ')+']');
      if(!details.length&&metadata.format)details.push(literal(metadata.format,50));if(!details.length&&metadata.parameters!=null)details.push(count(metadata.parameters)+' stored parameters');
      nodeText(group,16,69,details.join(' · ').slice(0,62),'structure-node-detail');
      if(metadata.bytes!=null||metadata.stored_tensor_bytes!=null)nodeText(group,16,87,bytes(metadata.bytes??metadata.stored_tensor_bytes),'structure-node-detail');
      group.onclick=()=>{if(!state.moved)inspect(node);};group.ondblclick=()=>{if(node.expandable||node.target)go(node);};group.onkeydown=event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();inspect(node);}else if(event.key==='ArrowRight'&&(node.expandable||node.target)){event.preventDefault();event.stopPropagation();go(node);}};drawing.append(group);
    }
    function render(page){
      if(!page||typeof page!=='object'||!Array.isArray(page.nodes))throw Error('The model structure response is incomplete.');
      state.page=page;drawing.replaceChildren();crumbs.replaceChildren();const nodes=Array.isArray(page.nodes)?page.nodes.slice(0,MAX_NODES):[],kindNames={containment:'Stored tensor hierarchy',manifest:'Registered components',pipeline:'Declared pipeline components'};
      kind.textContent=kindNames[page.kind]||'Registered model structure';note.textContent=literal(page.description||page.note||'Connections describe containment or registered composition, not a live execution trace.');
      const breadcrumbs=Array.isArray(page.breadcrumbs)?page.breadcrumbs.slice(0,20):[{id:'',label:'All groups'}];
      for(const crumb of breadcrumbs){const action=control(literal(crumb.label||'Model',120),()=>crumb.target?targetAction(crumb.target):navigate({parent:literal(crumb.id),offset:0,query:''}));crumbs.append(action);}
      if(state.query)crumbs.append(element('span','structure-search-label','Search: '+state.query));
      state.offset=Number.isSafeInteger(page.offset)&&page.offset>=0?page.offset:state.offset;const limit=Number.isSafeInteger(page.limit)?page.limit:PAGE_SIZE,total=Number.isSafeInteger(page.total)&&page.total>=0?page.total:nodes.length;
      pageLabel.textContent=total?count(state.offset+1)+'–'+count(Math.min(state.offset+nodes.length,total))+' of '+count(total):'No entries';previous.disabled=state.offset<=0;next.disabled=state.offset+limit>=total;
      empty.hidden=nodes.length>0;empty.textContent=state.query?'No registered metadata entries match this search.':'No child entries are available. Model details may explain this component.';
      const rootNode={id:'@root',label:page.title||'Registered model',kind:page.kind==='containment'?'Component':'Model',metadata:page.details||{}},locations=new Map([['@root',{x:350,y:30}]]);
      nodes.forEach((node,index)=>locations.set(literal(node.id),{x:index%2?660:40,y:200+Math.floor(index/2)*135}));
      const connectors=svgElement('g',{class:'structure-connectors','aria-hidden':'true'});drawing.append(connectors);
      const declared=Array.isArray(page.edges)?page.edges.slice(0,MAX_NODES*2):nodes.map(node=>({source:'@root',target:node.id,label:'Contains'}));
      for(const edge of declared){const source=locations.get(literal(edge.source)),target=locations.get(literal(edge.target));if(!source||!target||edge.source===edge.target)continue;const rootEdge=edge.source==='@root',from={x:source.x+150,y:source.y+100},to={x:target.x+(target.x<350?300:0),y:target.y+50};let d;
        if(rootEdge)d=`M ${from.x} ${from.y} V ${to.y} H ${to.x}`;else d=`M ${source.x+150} ${source.y+100} V ${target.y-20} H ${target.x+150} V ${target.y}`;
        connectors.append(svgElement('path',{d}));
        if(rootEdge&&connectors.children.length===1){const label=svgElement('text',{x:510,y:158});label.textContent=page.kind==='containment'?'Contains':'Registered composition';connectors.append(label);}
      }
      renderNode(rootNode,350,30,true);for(const node of nodes){const position=locations.get(literal(node.id));renderNode(node,position.x,position.y);}
      resetZoom();report(kind.textContent+' · '+count(total)+' '+(state.query?'matching entries':'entries')+'. Pan or zoom to explore.','ready');
    }
    async function navigate(change={},admission=false){
      if(state.dead)return;state.controller?.abort();const controller=new AbortController(),serial=++state.serial;state.controller=controller;state.parent=change.parent??state.parent;state.offset=change.offset??state.offset;state.query=literal(change.query??state.query,200);inspector.hidden=true;previous.disabled=true;next.disabled=true;report('Reading registered model metadata…');
      try{
        const page=await load({parent:state.parent,offset:state.offset,limit:PAGE_SIZE,query:state.query,signal:controller.signal});
        if(state.dead||serial!==state.serial||controller.signal.aborted)return;
        if(!page||typeof page!=='object'||!Array.isArray(page.nodes))throw Error('The model structure response is incomplete.');
        render(page);return page;
      }catch(error){if(state.dead||serial!==state.serial||controller.signal.aborted)return;report(error?.message||'Model metadata could not be read.','error');empty.hidden=false;empty.textContent=literal(error?.message||'Model metadata could not be read.',500);if(admission)throw error;}
    }
    searchForm.onsubmit=event=>{event.preventDefault();search.hidden=true;navigate({query:searchInput.value,offset:0});};
    function coordinates(event){const box=svg.getBoundingClientRect(),scale=Math.max(.001,Math.min(box.width/1000,box.height/720)),left=box.left+(box.width-1000*scale)/2;return {x:(event.clientX-left)/scale,y:(event.clientY-box.top)/scale};}
    function pointerDown(event){if(state.dead||event.button!==0||event.target?.closest?.('.structure-node'))return;const point=coordinates(event);state.drag={id:event.pointerId,x:point.x,y:point.y,originX:state.x,originY:state.y};state.moved=false;try{viewport.setPointerCapture(event.pointerId);}catch{/* Keyboard and wheel panning remain available. */}viewport.classList.add('is-panning');}
    function pointerMove(event){if(!state.drag||state.drag.id!==event.pointerId)return;const point=coordinates(event),dx=point.x-state.drag.x,dy=point.y-state.drag.y;if(Math.abs(dx)+Math.abs(dy)>3)state.moved=true;state.x=state.drag.originX+dx;state.y=state.drag.originY+dy;transform();}
    function pointerUp(event){if(state.drag?.id!==event.pointerId)return;try{viewport.releasePointerCapture(event.pointerId);}catch{/* The pointer may already have been cancelled. */}state.drag=null;state.moved=false;viewport.classList.remove('is-panning');}
    function wheel(event){if(state.dead)return;event.preventDefault();if(event.ctrlKey||event.metaKey||event.shiftKey)zoom((event.deltaY||event.deltaX||0)<0?1.12:1/1.12,coordinates(event));else{state.x-=Math.max(-200,Math.min(200,event.deltaX||0));state.y-=Math.max(-200,Math.min(200,event.deltaY||0));transform();}}
    function keyboard(event){if(state.dead||event.target!==viewport)return;const delta={ArrowLeft:[50,0],ArrowRight:[-50,0],ArrowUp:[0,50],ArrowDown:[0,-50]}[event.key];if(delta){event.preventDefault();state.x+=delta[0];state.y+=delta[1];transform();}else if(event.key==='+'||event.key==='='){event.preventDefault();zoom(1.2);}else if(event.key==='-'){event.preventDefault();zoom(1/1.2);}else if(event.key==='0'){event.preventDefault();resetZoom();}else if(event.key==='Escape'){inspector.hidden=true;search.hidden=true;}}
    viewport.addEventListener('pointerdown',pointerDown);viewport.addEventListener('pointermove',pointerMove);viewport.addEventListener('pointerup',pointerUp);viewport.addEventListener('pointercancel',pointerUp);viewport.addEventListener('wheel',wheel,{passive:false});viewport.addEventListener('keydown',keyboard);
    function dispose(){if(state.dead)return;state.dead=true;++state.serial;state.controller?.abort();state.drag=null;for(const [name,handler]of [['pointerdown',pointerDown],['pointermove',pointerMove],['pointerup',pointerUp],['pointercancel',pointerUp],['wheel',wheel],['keydown',keyboard]])viewport.removeEventListener(name,handler);shell.remove();state.page=null;}
    const ready=initial?Promise.resolve().then(()=>{if(!state.dead){state.parent=literal(initial.parent||'');state.query=literal(initial.details?.query||'',200);render(initial);}}):navigate({},true);
    return {ready,zoomIn:()=>zoom(1.2),zoomOut:()=>zoom(1/1.2),resetZoom,find,showModelProperties,dispose};
  }
  root.StudioStructureCanvas={mount};
})(typeof globalThis!=='undefined'?globalThis:this);
