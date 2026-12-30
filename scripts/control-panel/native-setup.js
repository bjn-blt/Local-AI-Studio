(function(root){
  'use strict';
  let active=null;
  const completedOperations=new Set();
  const terminal=new Set(['completed','complete','installed','succeeded','failed','cancelled','canceled','interrupted','idle']);
  const node=(tag,cls,text)=>{const value=document.createElement(tag);if(cls)value.className=cls;if(text!==undefined)value.textContent=text;return value;};
  const bytes=value=>{const count=Number(value);if(!Number.isFinite(count)||count<0)return 'Not provided';const unit=count>=1024**3?(count/1024**3).toFixed(2)+' GiB':count>=1024**2?(count/1024**2).toFixed(1)+' MiB':count+' bytes';return count.toLocaleString()+' bytes'+(count>=1024**2?' ('+unit+')':'');};
  const friendly=value=>String(value||'').replaceAll('-',' ').replace(/^./,letter=>letter.toUpperCase());
  function destroy(){active?.dispose();active=null;}
  function mount(parent,{onInstalled=async()=>{}}={}){
    destroy();
    const fold=node('details','native-setup'),heading=node('summary','','Install engines and models');
    const body=node('div','native-setup-body'),lead=node('p','hint','Add only what you need. Review download sizes, compatibility and licenses before anything is installed.');
    const label=node('label','','Engine or model'),select=node('select'),actions=node('div','platform-actions');
    const review=node('button','secondary','Review installation'),refresh=node('button','secondary','Refresh');review.type=refresh.type='button';review.disabled=true;
    const platform=node('p','hint'),message=node('p','native-setup-message');message.setAttribute('role','status');message.setAttribute('aria-live','polite');
    const note=node('p','hint','Models and optional runtimes stay in this installation. Existing applications and saved tasks are preserved.');
    label.append(select);actions.append(review,refresh);body.append(lead,platform,label,actions,message,note);fold.append(heading,body);parent.append(fold);
    let disposed=false,working=false,pending=false,generation=0,timer=null,operation=null,plan=null,dialog=null;
    const requests=new Set(),listeners=[];
    function listen(target,event,callback){target.addEventListener(event,callback);listeners.push(()=>target.removeEventListener(event,callback));}
    function shown(){return !disposed&&fold.open&&document.visibilityState!=='hidden';}
    function tell(text,tone=''){message.textContent=text;message.className='native-setup-message'+(tone?' is-'+tone:'');message.hidden=!text;}
    function lock(){select.disabled=pending||working;review.disabled=pending||working||!select.value||select.selectedOptions?.[0]?.dataset.installed==='true';refresh.disabled=pending;}
    function chosen(){const separator=select.value.indexOf(':');return separator<0?null:{type:select.value.slice(0,separator),id:select.value.slice(separator+1)};}
    async function api(url,data){
      const controller=new AbortController();requests.add(controller);
      try{const response=await fetch(url,data===undefined?{signal:controller.signal}:{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data),signal:controller.signal});const result=await response.json();if(!response.ok)throw Error(result.error||'The setup request could not be completed.');return result;}
      finally{requests.delete(controller);}
    }
    function schedule(){clearTimeout(timer);timer=null;if(shown()&&working)timer=setTimeout(()=>load(false),2000);}
    function updateChoices(data){
      const previous=select.value;select.replaceChildren();
      for(const [type,title,items] of [['runtime','Engines',data.runtimes],['model','Models',data.packs]]){
        const group=node('optgroup');group.label=title;
        for(const item of Array.isArray(items)?items:[]){
          if(!item||typeof item.id!=='string')continue;
          const installed=item.installed===true||item.status==='installed',supported=item.supported!==false&&item.available!==false;
          const caption=item.name||item.title||friendly(item.id),option=node('option','',caption+(installed?' · Installed':!supported?' · Not supported on this computer':''));
          option.value=type+':'+item.id;option.disabled=!supported;option.dataset.installed=String(installed);if(item.reason)option.title=item.reason;group.append(option);
        }
        if(group.children.length)select.append(group);
      }
      const options=[...(select.options||[])];
      const retained=options.find(option=>option.value===previous&&!option.disabled);
      select.value=(retained||options.find(option=>!option.disabled&&option.dataset.installed!=='true')||options.find(option=>!option.disabled))?.value||'';
      if(!options.length){const empty=node('option','','No compatible optional packs');empty.value='';select.append(empty);}
    }
    async function showOperation(value){
      operation=value&&typeof value==='object'?value:null;
      const status=String(operation?.status||'idle'),identifier=String(operation?.id||'');
      working=!!operation&&!terminal.has(status);
      if(working)tell(operation.detail||operation.message||'Installation is running. You can close this panel; it continues locally.','working');
      else if(['completed','complete','installed','succeeded'].includes(status)){
        tell('Installation completed. Model choices are ready to refresh.','success');
        if(identifier&&!completedOperations.has(identifier)){completedOperations.add(identifier);if(completedOperations.size>32)completedOperations.delete(completedOperations.values().next().value);try{await onInstalled();}catch(error){if(!disposed)tell('Installation completed. Reopen the model library to refresh its choices.','success');}}
      }else if(['failed','interrupted'].includes(status))tell(operation.error||operation.detail||'Installation stopped. Review the message before retrying.','error');
      else if(['cancelled','canceled'].includes(status))tell('Installation was cancelled. Existing models and files were preserved.');
      lock();schedule();
    }
    async function load(explicit=true){
      if(disposed||(!explicit&&!shown()))return;
      const token=++generation;if(explicit)tell('Checking local setup…');
      try{const result=await api('/native/setup');if(disposed||token!==generation)return;updateChoices(result);const name=result.platform?.name||result.platform?.id||result.platform||'';platform.textContent=typeof name==='string'&&name?'This computer: '+name.replaceAll('-',' '):'Compatibility is checked on this computer.';await showOperation(result.operation);if(!result.operation&&explicit)tell('Choose an optional engine or model to review its installation.');}
      catch(error){if(disposed||token!==generation||error.name==='AbortError')return;tell(error.message,'error');}
      finally{if(!disposed&&token===generation){lock();schedule();}}
    }
    function closeReview(){if(dialog){if(dialog.open)dialog.close();dialog.remove();dialog=null;}plan=null;}
    function fact(list,title,value){if(value===undefined||value===null||value==='')return;list.append(node('dt','',title),node('dd','',String(value)));}
    function reviewPlan(value,selection){
      closeReview();plan={...value,selection};dialog=node('dialog','native-install-dialog');dialog.setAttribute('aria-label','Review installation');
      const title=node('h3','',value.name||value.title||friendly(value.id||selection.id)),description=node('p','hint',value.description||'Review this optional download before it changes the local installation.');
      const details=node('dl','native-install-facts');
      const amount=value.download_bytes??value.total_download_bytes??value.bytes;
      fact(details,value.download_is_upper_bound?'Download (up to)':'Download',bytes(amount));fact(details,'Files',value.files_count??(Array.isArray(value.files)?value.files.length:undefined));
      const licenseName=typeof value.license==='string'?value.license:value.license?.name||value.license?.license||value.license?.id;
      fact(details,'License',licenseName||(Array.isArray(value.licenses)?value.licenses.map(item=>typeof item==='string'?item:item.name||item.license).filter(Boolean).join(', '):'See the included model notices'));
      fact(details,'Runtime',value.runtime||value.runtime_name);fact(details,'Location',value.destination||value.location);
      const restrictions=node('p','hint',[value.reason,value.restrictions,value.note,value.runtime_note,value.notes?.join?.(' ')].filter(Boolean).join(' ')||'A 75 GiB free-disk reserve is retained. Models are not run during installation.');
      const links=node('div','native-install-links');
      const urls=[value.license_url,value.license?.url,...(Array.isArray(value.licenses)?value.licenses.map(item=>typeof item==='object'?item.url||item.license_url:null):[])].filter(Boolean);
      for(const [index,url] of [...new Set(urls)].entries()){try{if(new URL(url).protocol!=='https:')continue;}catch(error){continue;}const link=node('a','','Read license'+(urls.length>1?' '+(index+1):''));link.href=url;link.target='_blank';link.rel='noopener noreferrer';links.append(link);}
      const provenance=typeof value.provenance==='string'?value.provenance:value.provenance?.url;
      if(provenance){try{if(new URL(provenance).protocol==='https:'){const link=node('a','','Official source and notices');link.href=provenance;link.target='_blank';link.rel='noopener noreferrer';links.append(link);}}catch(error){/* Non-web provenance stays data only. */}}
      const consent=node('label','checkbox-label'),checkbox=node('input');checkbox.type='checkbox';consent.append(checkbox,node('span','','I have reviewed the download plan and license conditions'));
      const buttons=node('div','platform-actions'),cancel=node('button','secondary','Cancel'),install=node('button','','Install');cancel.type=install.type='button';install.disabled=true;
      const hash=value.plan_sha256||value.sha256;const supported=value.supported!==false&&value.available!==false;
      checkbox.onchange=()=>install.disabled=!checkbox.checked||!supported||!(/^[a-f0-9]{64}$/).test(hash||'');
      cancel.onclick=closeReview;dialog.addEventListener('cancel',event=>{if(pending)event.preventDefault();});
      install.onclick=async()=>{
        if(pending||!checkbox.checked||!supported||!(/^[a-f0-9]{64}$/).test(hash||''))return;
        pending=true;lock();install.disabled=true;cancel.disabled=true;checkbox.disabled=true;
        try{const result=await api('/native/install',{...selection,accept:true,plan_sha256:hash});if(disposed)return;closeReview();await showOperation(result.operation||result);await load(false);}
        catch(error){if(disposed||error.name==='AbortError')return;closeReview();tell('The installation request could not be confirmed. Refresh setup to check its state before trying again. '+error.message,'error');await load(false);}
        finally{if(!disposed){pending=false;lock();}}
      };
      buttons.append(cancel,install);dialog.append(title,description,details,restrictions,links);if(value.license_text){const notice=node('details','native-license'),summary=node('summary','','Read included license'),text=node('pre','',String(value.license_text));notice.append(summary,text);dialog.append(notice)}dialog.append(consent,buttons);body.append(dialog);dialog.showModal();
      if(!supported||!(/^[a-f0-9]{64}$/).test(hash||''))restrictions.textContent=value.reason||'This plan cannot be installed on this computer. Refresh setup and review compatibility.';
    }
    listen(review,'click',async()=>{const selection=chosen();if(!selection||pending||working)return;const token=++generation;pending=true;lock();tell('Preparing a download plan…');try{const result=await api('/native/plan',selection);if(!disposed&&token===generation&&shown()){reviewPlan(result.plan?{...result.plan,plan_sha256:result.plan_sha256||result.plan.plan_sha256}:result,selection);tell('Review the plan before choosing Install.');}}catch(error){if(!disposed&&token===generation&&error.name!=='AbortError')tell(error.message,'error');}finally{if(!disposed){pending=false;lock();}}});
    listen(refresh,'click',()=>load(true));listen(select,'change',()=>{tell('Review the selected pack before installing.');lock();});
    listen(fold,'toggle',()=>{if(fold.open)load(true);else{generation++;clearTimeout(timer);closeReview();for(const request of requests)request.abort();}});
    listen(document,'visibilitychange',()=>{clearTimeout(timer);if(shown())load(false);});
    active={dispose(){if(disposed)return;disposed=true;generation++;clearTimeout(timer);for(const request of requests)request.abort();requests.clear();for(const remove of listeners)remove();closeReview();fold.remove();}};
    return active;
  }
  root.StudioNativeSetup={mount,destroy};
})(typeof globalThis!=='undefined'?globalThis:this);
