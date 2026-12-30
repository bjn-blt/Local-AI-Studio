(function (root) {
  const GiB = 2 ** 30;
  const labels={decision:'Decision · Laya',ncm:'Summary · NCM',state:'State / context',question:'Question',decision_type:'Decision type',max_length:'Token budget',options:'Options or scale levels',article:'Article',choice:'Choose an option',noul:'Yes/no',score:'Rate on a scale',text:'Text and vision',image:'Image',video:'Video',music:'Music',pipeline:'Complete video',tts:'Speech',asr:'Transcription',
    '3d':'3D object',upscale:'Image upscaling',mesh_cleanup:'Mesh cleanup',search:'Semantic search',recolor:'Image recolor',
    max_tokens:'Maximum output tokens',context:'Context length',octree:'Mesh resolution',lang:'Voice language',language:'Language',
    vocal_language:'Vocal language',denoise:'Denoise strength',input:'Input file',resume:'Saved story',index:'Search index',json:'JSON output',
    af_heart:'Heart · American English',bf_emma:'Emma · British English','en-us':'American English','en-gb':'British English',
    en:'English',ru:'Russian',kk:'Kazakh',es:'Spanish',fr:'French',de:'German',it:'Italian',pt:'Portuguese',ja:'Japanese',ko:'Korean',zh:'Chinese',ms:'Malay',tr:'Turkish',uk:'Ukrainian',
    cuda:'GPU · CUDA',cpu:'CPU',small:'Whisper small',turbo:'Whisper turbo',transcribe:'Transcribe',translate:'Translate to English',translate_via_text:'Transcribe then translate'};
  function label(value){const text=String(value).replaceAll('_',' ');return labels[value] || text.charAt(0).toUpperCase()+text.slice(1)}
  function inlineLabel(value){const text=label(value);return /^(?:[A-Z]{2,}\b|3D\b)/.test(text)?text:text.charAt(0).toLowerCase()+text.slice(1)}
  // These are generated display labels, never prompts, filenames or saved values.
  const presetLabels={'Frames Per Second':'Frames per second','Time Signature':'Time signature','Mesh Method':'Mesh method'};
  const presetValues={'SGM Uniform':'SGM uniform','C Major':'C major','Voxel Surface Cleanup':'Voxel surface cleanup','Exact Mask Color Replacement':'Exact mask color replacement'};
  const resultLabels={'Image':'image','Video':'video','Music':'music','Audio':'audio','3D Model':'3D model',
    'Text':'text','Subtitles':'subtitles','Settings':'settings','Result':'result','Landscape Video':'landscape video',
    'Portrait Video':'portrait video','Resume Data':'resume data','Story Plan':'story plan','English Translation':'English translation',
    'Summary':'summary','Decision':'decision','Concept refinements':'concept refinements','Answer':'answer','Transcript':'transcript','Search Results':'search results'};
  function taskName(job,titles={}){
    const name=titles[job.kind] || label(job.kind);
    const date=new Date(job.created);
    return name+(Number.isNaN(date.getTime())?'':' · '+date.toLocaleString('en-GB',{day:'numeric',month:'short',hour:'numeric',minute:'2-digit',hour12:true}).replace(/\b(am|pm)\b/g,part=>part.toUpperCase()));
  }
  function parameterRows(job){
    const settings=job.settings || {values:job.input || {}};
    const files=new Set(['image','mask','input','resume','index']);
    const rows=Object.entries(settings.values || job.input || {}).filter(([key])=>!['tuning','stage_models','stage_tuning'].includes(key)).map(([key,value])=>[label(key),
      files.has(key)?'Attached':typeof value==='boolean'?(value?'Yes':'No'):
        key==='model_id'?(settings.model?.name || label(value)):typeof value==='number'?String(value):typeof value==='object'?JSON.stringify(value,null,2):(['prompt','topic','text','query','lyrics','style','color','state','question','options','article'].includes(key)?value:label(value))]);
    for(const [kind,model] of Object.entries(settings.stage_models || {})){rows.push([label(kind)+' model',model.name]);for(const [key,value] of Object.entries(model.tuning||{}))rows.push([label(kind)+' · '+inlineLabel(key),String(value)])}
    for(const [key,value] of Object.entries(settings.presets || {}))rows.push([presetLabels[key] || key,presetValues[value] || String(value)]);
    const music=settings.music_conditioning;
    if(music){rows.push(['Arrangement',music.mode]);if(music.adjustments?.length)rows.push(['Prompt adjustment',music.adjustments.map(value=>value==='Instrumental-Only Instructions Removed Because Lyrics Were Supplied'?'Instrumental-only instructions removed because lyrics were supplied':value).join('. ')]);rows.push(['Effective music prompt',music.effective_prompt],['Effective lyrics',music.effective_lyrics]);if(music.vocal_language!==settings.values?.vocal_language)rows.push(['Effective vocal language',label(music.vocal_language)]);}
    const folder=job.result?.save_folder || settings.save_folder;
    if(folder)rows.push(['Save folder',folder]);
    return rows;
  }

  function estimateText(value){
    const low=value?.low_seconds,high=value?.high_seconds;
    if(!Number.isFinite(low)||!Number.isFinite(high)||low<0||high<low)return '';
    const bound=(seconds,upper)=>seconds>=120?{value:(upper?Math.ceil(seconds/30):Math.floor(seconds/30))/2,unit:'min'}:{value:Math.max(1,(upper?Math.ceil(seconds/5):Math.floor(seconds/5))*5),unit:'s'};
    const lower=bound(low,false),upper=bound(high,true);
    const range=lower.unit===upper.unit?(lower.value===upper.value?lower.value:lower.value+'–'+upper.value)+' '+upper.unit:lower.value+' '+lower.unit+'–'+upper.value+' '+upper.unit;
    return 'Estimated run: '+range;
  }

  async function read(request, {period='all',offset=0}={}) {
    if(!['all','today','yesterday'].includes(period) || !Number.isInteger(offset) || offset<0 || offset>1000000 || (period==='all' && offset))throw Error('Invalid queue period or page.');
    const jobsPath=period==='all'?'/jobs':'/jobs?period='+period+'&offset='+offset;
    const results = await Promise.allSettled([
      request('/health'), request('/system/resources'), request(jobsPath),
    ]);
    const errors = [];
    function value(index, label) {
      const result = results[index];
      if (result.status === 'fulfilled') return result.value;
      errors.push(label + ': ' + result.reason.message);
      return null;
    }
    return {
      health: value(0, 'Service unavailable'),
      resources: value(1, 'Resource readings unavailable'),
      jobs: value(2, 'Job list unavailable'),
      errors,
    };
  }

  function metrics(resources) {
    const gpu = resources?.gpus?.[0];
    const legacy = (resources?.gpu_csv || '').split(',').map(Number);
    const used = gpu ? gpu.memory_used_mib : legacy[0];
    const total = gpu ? gpu.memory_total_mib : legacy[1];
    const utilization = gpu ? gpu.utilization_percent : legacy[2];
    const valid = Number.isFinite(used) && Number.isFinite(total) && total > 0;
    let state = resources?.queue_wait_reason ? 'Waiting for RAM' :
      (resources?.active_job ? (used > 0 ? 'Job active' : 'Preparing job') :
        (used > 0 ? 'GPU memory allocated' : 'Idle · models unloaded'));
    const detail = valid ? [(gpu?.name || 'NVIDIA GPU').replace('NVIDIA GeForce ', ''),
      Number.isFinite(utilization) ? utilization + '% compute' : 'Compute unavailable',
      ...(Number.isFinite(gpu?.temperature_c) ? [gpu.temperature_c + '°C'] : []), state].join(' · ') : '';
    const ram = resources?.ram_available_bytes;
    const disk = resources?.disk_free_bytes;
    const ramDetail = resources?.active_memory_wait ? 'Job retained · resumes after 2.25 GiB stays free.' : Number.isFinite(ram) ? (ram < 2 * GiB ?
      'Free ' + (Math.ceil((2 * GiB - ram) / GiB * 10) / 10).toFixed(1) + ' GiB more for model loading.' :
      'Model loading needs at least 2 GiB free.') : '';
    const diskDetail = Number.isFinite(disk) ? (disk >= 75 * GiB ?
      Math.floor((disk - 75 * GiB) / GiB) + ' GiB above the 75 GiB reserve' :
      'Below the 75 GiB reserve · Free space before downloading.') : '';
    return [
      ['Available RAM', Number.isFinite(ram) ? (ram / GiB).toFixed(1) + ' GiB' : 'Unavailable', ramDetail],
      [resources?.platform==='macos'?'Compute memory':'NVIDIA GPU memory', valid ? used + ' / ' + total + ' MiB' : resources?.platform==='macos'?'Shared RAM':resources?.compute_backend==='auto'?'No NVIDIA reading':'Unavailable', detail || (resources?.platform==='macos'?'GPU and CPU share system memory. Task details report the selected backend.':resources?.compute_backend==='auto'?'Compatible accelerator preferred; supported tasks can use CPU.':'')],
      ['Free SSD', Number.isFinite(disk) ? (disk / GiB).toFixed(0) + ' GiB' : 'Unavailable', diskDetail],
    ];
  }

  function memoryConsumers(resources) {
    const names = {'firefox.exe':'Firefox','chrome.exe':'Chrome','msedge.exe':'Edge',
      'chatgpt.exe':'ChatGPT','codex.exe':'Codex','node.exe':'Node.js','python.exe':'Python',
      'svchost.exe':'Windows services','memcompression':'Memory compression',
      'vmmemwsl':'WSL virtual machine','msmpeng.exe':'Microsoft Defender',
      'com.docker.backend.exe':'Docker backend','explorer.exe':'Windows Explorer'};
    return (resources?.top_memory_processes || [])
      .filter(item => typeof item.name === 'string' && Number.isFinite(item.rss_bytes) && item.rss_bytes > 0)
      .slice(0, 3).map(item => ({
        name: names[item.name.toLowerCase()] || item.name,
        memory: item.rss_bytes >= GiB ? (item.rss_bytes / GiB).toFixed(1) + ' GiB' :
          Math.round(item.rss_bytes / 2 ** 20) + ' MiB',
        detail: item.name + ' · ' + item.processes + (item.processes === 1 ? ' process' : ' processes') +
          ' · Estimated working set; shared pages may overlap.',
      }));
  }

  function memoryWarning(resources) {
    if(resources?.active_memory_wait)return resources.queue_wait_reason || 'Waiting for RAM; close unused apps to resume this job.';
    if (!Number.isFinite(resources?.ram_available_bytes) || resources.ram_available_bytes >= 2 * GiB) return '';
    return 'Low memory: ' + (resources.ram_available_bytes / GiB).toFixed(1) +
      ' GiB available. Model jobs need at least 2 GiB free RAM. Queued model jobs wait until memory is available; close unused applications to continue. Existing failed jobs remain in the history.';
  }

  function executedInPeriod(job,period,calendar=null,reference=new Date()) {
    if(!['today','yesterday'].includes(period))return true;
    if(typeof job?.started!=='string' || !job.started.trim())return false;
    const started=new Date(job.started).getTime();
    if(!Number.isFinite(started))return false;
    const localToday=new Date(reference.getFullYear(),reference.getMonth(),reference.getDate());
    const today=new Date(calendar?.today_start || localToday).getTime();
    const yesterday=new Date(calendar?.yesterday_start || new Date(reference.getFullYear(),reference.getMonth(),reference.getDate()-1)).getTime();
    const tomorrow=new Date(calendar?.tomorrow_start || new Date(reference.getFullYear(),reference.getMonth(),reference.getDate()+1)).getTime();
    return period==='today'?started>=today && started<tomorrow:started>=yesterday && started<today;
  }

  function createJobList(container, { titles = {}, onCancel = async () => {}, onSave = async () => {}, onRequeue = async () => {}, onRestore = () => {}, onChange = () => {} } = {}) {
    const document = container.ownerDocument;
    const cards = new Map();
    const active = new Set(['queued', 'running', 'cancelling']);
    let filter = { status: 'all', query: '' };
    let recent = [];
    let calendar = null;
    function element(tag, className = '') {
      const node = document.createElement(tag);
      node.className = className;
      return node;
    }
    function text(node, value) {
      value = value || '';
      if (node.textContent !== value) node.textContent = value;
      node.hidden = !value;
    }
    function hasPlaybackState(media) {
      return media && ['AUDIO', 'VIDEO'].includes(media.tagName) &&
        !media.ended && (!media.paused || media.currentTime > 0);
    }
    const empty = element('p', 'hint');
    empty.textContent = 'Add a task to get started.';
    // Initialization only. Polling never clears the job list or detaches players.
    container.replaceChildren(empty);

    function retained(entry) {
      return [...entry.artifacts.values()].some(item => hasPlaybackState(item.media));
    }
    function applyFilter() {
      let visible = 0;
      let playingOutsideFilter = 0;
      const query = filter.query.trim().toLowerCase();
      for (const entry of cards.values()) {
        const job = entry.job;
        const statusMatches = ['today','yesterday'].includes(filter.status) ? executedInPeriod(job,filter.status,calendar) : filter.status === 'all' ||
          (filter.status === 'active' ? active.has(job.status) : job.status === filter.status);
      const searchable = [taskName(job,titles),job.id, job.kind, titles[job.kind], job.input?.topic,
          job.input?.prompt, job.input?.text, job.input?.query, job.input?.question, job.input?.article, job.input?.state, job.error].filter(Boolean).join(' ').toLowerCase();
        const matches = statusMatches && (!query || searchable.includes(query));
        const keepPlaying = !matches && retained(entry);
        entry.card.hidden = !matches && !keepPlaying;
        if (!entry.card.hidden) visible++;
        if (keepPlaying) playingOutsideFilter++;
      }
      empty.hidden = visible > 0;
      empty.textContent = cards.size ? 'No jobs match your search or filter.' : 'Create a task to get started.';
      onChange({ total: recent.length, visible,
        active: recent.filter(job => active.has(job.status)).length, playingOutsideFilter,
        today:calendar?.today ?? recent.filter(job=>executedInPeriod(job,'today',calendar)).length,
        yesterday:calendar?.yesterday ?? recent.filter(job=>executedInPeriod(job,'yesterday',calendar)).length,
        allActive:calendar?.active ?? recent.filter(job=>active.has(job.status)).length,calendar });
    }

    function createCard(job) {
      const card = element('details', 'job');
      card.open = false;
      const top = element('summary', 'job-top');
      const overview = element('div', 'job-overview');
      const title = element('span', 'job-name');
      const preview = element('span', 'job-preview');
      const stateGroup = element('div', 'job-state');
      const status = element('span', 'state');
      const metadata = element('span', 'job-meta');
      const estimate = element('span', 'job-estimate');
      const chevron = element('span', 'job-chevron');
      chevron.textContent = '›';
      chevron.ariaHidden = 'true';
      const body = element('div', 'job-body');
      const detail = element('p');
      const warning = element('p', 'error');
      const error = element('p', 'error');
      const cancel = element('button', 'secondary');
      const answer = element('pre', 'answer');
      const files = element('div', 'results');
      const parameters=element('dl','task-parameters');
      const settingsTitle=element('h3','settings-title');settingsTitle.textContent='Task settings';
      const save=element('button','secondary');save.type='button';save.textContent='Save results…';
      const retry=element('button','secondary');retry.type='button';retry.textContent='Requeue';retry.title='Create a new task with the original settings and verified files';
      const restore=element('button','secondary');restore.type='button';restore.textContent='Restore form';restore.hidden=true;
      overview.append(title, preview);
      stateGroup.append(status, metadata, estimate);
      top.append(overview, stateGroup, chevron);
      body.append(detail, warning, error, cancel, save, retry, restore, settingsTitle, parameters, answer, files);
      card.append(top, body);
      const entry = { card, title, preview, status, metadata, estimate, detail, warning, error, cancel, save, retry, restore, actionError:'', restoreInput:null, parameters,parameterNodes:new Map(), answer, files, artifacts: new Map(), job };
      retry.onclick=async()=>{if(retry.disabled)return;retry.disabled=true;entry.actionError='';restore.hidden=true;try{await onRequeue(entry.job)}catch(failure){entry.actionError=failure.message;entry.restoreInput=failure.details?.retry_input||null;restore.hidden=!entry.restoreInput;text(error,[entry.job.error,entry.actionError].filter(Boolean).join('\n'))}finally{retry.disabled=false}};
      restore.onclick=()=>{try{onRestore(entry.job,entry.restoreInput)}catch(failure){entry.actionError=failure.message;text(error,entry.actionError)}};
      save.onclick=async()=>{save.disabled=true;try{await onSave(entry.job)}catch(failure){text(error,failure.message)}finally{save.disabled=false}};
      cancel.type = 'button';
      cancel.textContent = 'Cancel';
      cancel.onclick = async () => {
        cancel.disabled = true;
        try { await onCancel(job.id); }
        catch (failure) { text(error, 'Cancel failed: ' + failure.message); }
        finally { cancel.disabled = false; }
      };
      return entry;
    }

    function updateFiles(entry, files) {
      const present = new Set();
      for (const file of files) {
        if (!file.url || !/^\/(?:artifacts\/|files\/artifacts\/)/.test(file.url) || (!file.path && !file.extension)) continue;
        const key = JSON.stringify([file.url, file.sha256 || null]);
        present.add(key);
        if (entry.artifacts.has(key)) continue;
        const wrapper = element('div', 'result-file');
        const link = element('a');
        link.href = file.url;
        link.target = '_blank';
        link.rel = 'noopener';
        const extension=(file.extension || '.'+file.path.split('.').pop()).replace(/^\./,'').toLowerCase();
        const type={mp4:'Video',wav:'Audio',flac:'Music',png:'Image',jpg:'Image',jpeg:'Image',webp:'Image',glb:'3D Model',obj:'3D Model',srt:'Subtitles',txt:'Text',json:'Settings'}[extension] || 'Result';
        link.textContent='Open '+(resultLabels[file.label || type] || file.label || inlineLabel(type));
        wrapper.append(link);
        let media = null;
        if (['mp4', 'wav', 'flac', 'png', 'jpg', 'jpeg', 'webp'].includes(extension)) {
          media = element(extension === 'mp4' ? 'video' :
            (['wav', 'flac'].includes(extension) ? 'audio' : 'img'));
          if (['AUDIO', 'VIDEO'].includes(media.tagName)) {
            media.controls = true;
            media.preload = 'none';
          } else media.loading = 'lazy';
          // Set src only when a genuinely new artifact arrives, never on a poll.
          media.src = file.url + (file.sha256 ?
            (file.url.includes('?') ? '&' : '?') + 'v=' + encodeURIComponent(file.sha256) : '');
          wrapper.append(media);
        }
        entry.files.append(wrapper);
        entry.artifacts.set(key, { wrapper, media });
      }
      for (const [key, artifact] of entry.artifacts) {
        if (!present.has(key) && !hasPlaybackState(artifact.media)) {
          artifact.wrapper.remove();
          entry.artifacts.delete(key);
        }
      }
    }

    function update(jobs,metadata=null) {
      recent = jobs;
      calendar=metadata;
      const present = new Set();
      let anchor = container.firstChild;
      for (const job of jobs) {
        present.add(job.id);
        let entry = cards.get(job.id);
        if (!entry) {
          entry = createCard(job);
          cards.set(job.id, entry);
          container.insertBefore(entry.card, anchor);
        }
        // Existing cards are never reinserted: even moving a player can reset it.
        anchor = entry.card.nextSibling;
        entry.job = job;
        text(entry.title, taskName(job,titles));
        const waiting=job.status!=='cancelling' && active.has(job.status) && job.progress?.stage==='waiting_memory';
        text(entry.status, waiting ? 'Waiting for RAM' : label(job.status));
        entry.status.className = 'state ' + job.status;
        entry.status.dataset.status=waiting?'waiting_memory':job.status;
        text(entry.estimate,estimateText(job.estimate));
        entry.estimate.title=job.estimate?.note || 'Rough runtime; excludes queue and RAM waits.';
        const description = job.progress?.detail || job.progress?.stage ||
          job.input?.topic || job.input?.prompt || job.input?.text || job.input?.query || job.input?.question || job.input?.article;
        const prompt = job.input?.topic || job.input?.prompt || job.input?.text ||
          job.input?.query || job.input?.question || job.input?.article || (job.input?.image?'Image attached':job.input?.input?'File attached':null);
        text(entry.preview, active.has(job.status) ? description : (job.error || prompt || description));
        text(entry.detail, prompt || description);
        const rows=parameterRows(job);const rowKeys=new Set();
        for(const [key,value] of rows){rowKeys.add(key);let row=entry.parameterNodes.get(key);if(!row){const term=element('dt');const definition=element('dd');term.textContent=key;entry.parameters.append(term,definition);row={term,definition};entry.parameterNodes.set(key,row)}text(row.definition,String(value))}
        for(const [key,row] of entry.parameterNodes)if(!rowKeys.has(key)){row.term.remove();row.definition.remove();entry.parameterNodes.delete(key)}
        const count = job.result?.artifacts?.length || 0;
        const peaks = Object.values(job.gpu?.devices || {}).map(device => device.peak_sampled_vram_mib).filter(Number.isFinite);
        const peak = peaks.length ? Math.max(...peaks) : 0;
        text(entry.metadata, [count ? count + (count === 1 ? ' result' : ' results') : '',
          peak > 0 ? 'GPU peak ' + peak + ' MiB' : ''].filter(Boolean).join(' · '));
        text(entry.warning, job.result?.warning);
        text(entry.error, [job.error,entry.actionError].filter(Boolean).join('\n'));
        entry.cancel.hidden = !active.has(job.status);
        entry.save.hidden=job.status!=='completed' || !count;
        entry.retry.hidden=!['failed','cancelled','interrupted'].includes(job.status);
        if(entry.retry.hidden)entry.restore.hidden=true;
        text(entry.answer, job.result?.text || job.result?.message ||
          (job.result?.matches ? JSON.stringify(job.result.matches, null, 2) : ''));
        if (Array.isArray(job.result?.artifacts)) updateFiles(entry, job.result.artifacts);
      }
      for (const [id, entry] of cards) {
        // Keep playing/paused media when its job falls outside the API's last 40.
        if (!present.has(id) && !retained(entry)) {
          entry.card.remove();
          cards.delete(id);
        }
      }
      applyFilter();
    }
    return { update,
      setFilter(value) { filter = { ...filter, ...value }; applyFilter(); },
      collapseAll() { for (const entry of cards.values()) entry.card.open = false; }
    };
  }

  const api = { read, metrics, memoryConsumers, memoryWarning, createJobList, executedInPeriod, label,inlineLabel,taskName,parameterRows,estimateText };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.DashboardData = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
