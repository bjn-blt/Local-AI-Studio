(function (root) {
  'use strict';
  const $ = id => document.getElementById(id);
  const modelSelect = $('graph-model'), componentSelect = $('graph-component');
  const workspace = $('graph-workspace'), host = $('graph-frame-host');
  const commands = [...document.querySelectorAll('[data-graph-command]')];
  const methods = { 'zoom-in': 'zoomIn', 'zoom-out': 'zoomOut', 'actual-size': 'resetZoom', find: 'find', properties: 'showModelProperties' };
  let models = [], frame = null, structure = null, controller = null, catalogController = null;
  let monitor = null, generation = 0, loading = false, loaded = false, renderer = '';

  function status(message, tone = '') {
    $('graph-status').textContent = message;
    $('graph-status').className = tone;
  }
  function mode(label) { const badge = $('graph-kind'); if (badge) badge.textContent = label; }
  function empty(title, detail) {
    $('graph-empty').hidden = false;
    $('graph-empty-title').textContent = title;
    $('graph-empty-detail').textContent = detail;
  }
  function item() { return models.find(value => value.id === modelSelect.value); }
  function parts(value = item()) { return (value?.components || []).filter(part => typeof part.role === 'string'); }
  function selectedPart() { return parts().find(part => part.role === componentSelect.value); }
  function nativeGraph(part) {
    return typeof part?.path === 'string' && part.path.toLowerCase().endsWith('.onnx') &&
      Number.isFinite(part.bytes) && part.bytes <= 384 * 1024 ** 2;
  }
  function controls(ready = false) {
    for (const button of commands) button.disabled = !ready;
    modelSelect.disabled = !models.length;
    componentSelect.disabled = !item();
    $('graph-load').disabled = loading || !item();
    $('graph-unload').disabled = !frame && !structure && !loading;
  }
  function view() {
    if (renderer === 'structure') return loaded ? structure : null;
    try {
      const value = frame?.contentWindow?.__view__, body = frame?.contentDocument?.body;
      return value?.model && value?.target && body?.classList.contains('default') &&
        !body.classList.contains('alert') && !body.classList.contains('message') ? value : null;
    } catch { return null; }
  }
  function clearGraph() {
    generation++;
    controller?.abort(); controller = null;
    if (monitor !== null) { clearInterval(monitor); monitor = null; }
    structure?.dispose(); structure = null;
    if (frame) {
      frame.onload = null;
      try { frame.contentWindow?.__view__?.dispose(); } catch { /* An incomplete frame may have no worker yet. */ }
      frame.removeAttribute('src'); frame.remove(); frame = null;
    }
    loading = false; loaded = false; renderer = '';
    mode('No view loaded'); controls();
  }
  function updateComponents(role = '') {
    componentSelect.replaceChildren();
    const all = document.createElement('option'); all.value = ''; all.textContent = 'All components';
    componentSelect.append(all);
    for (const part of parts()) {
      const option = document.createElement('option'); option.value = part.role;
      option.textContent = part.role + (Number.isFinite(part.bytes) ? ' · ' + (part.bytes / 1024 ** 2).toFixed(1) + ' MiB' : '');
      componentSelect.append(option);
    }
    componentSelect.value = parts().some(part => part.role === role) ? role : '';
    controls();
  }
  async function json(path, signal) {
    const response = await fetch(path, { signal }), value = await response.json();
    if (!response.ok) throw Error(value.error || 'The graph could not be opened.');
    return value;
  }
  function remember(model, role, parent = '') {
    const query = new URLSearchParams({ model: model.id });
    if (role) query.set('component', role);
    if (parent) query.set('parent', parent);
    root.history?.replaceState(null, '', '/model-graph?' + query);
  }
  function navigate(target) {
    if (!target || typeof target.modelId !== 'string') return;
    const model = models.find(value => value.id === target.modelId);
    const role = typeof target.role === 'string' ? target.role : '';
    if (!model || role && !parts(model).some(part => part.role === role)) {
      status('That registered component is not installed. Choose another model above.', 'error'); return;
    }
    modelSelect.value = model.id; updateComponents(role);
    load(typeof target.parent === 'string' ? target.parent : '');
  }
  async function load(parent = '') {
    if (loading) return;
    clearGraph();
    const serial = generation, model = item(), role = componentSelect.value;
    if (!model || role && !parts(model).some(part => part.role === role)) return;
    loading = true; controls(); controller = new AbortController();
    $('graph-title').textContent = model.name + (role ? ' · ' + role : '');
    empty('Preparing the view', 'Reading registered metadata. No Studio task or model inference is started.');
    try {
      if (nativeGraph(selectedPart())) {
        renderer = 'netron'; mode('ONNX execution graph');
        status('Checking the registered file and available RAM…');
        const info = await json('/models/' + encodeURIComponent(model.id) + '/viewer?' + new URLSearchParams({ role }), controller.signal);
        if (serial !== generation) return;
        const expected = '/model-viewer/' + encodeURIComponent(model.id) + '/' + encodeURIComponent(role) + '/';
        if (info.url !== expected) throw Error('The viewer returned an unexpected local address.');
        const next = document.createElement('iframe');
        next.className = 'graph-frame'; next.title = model.name + ' · Netron graph';
        next.setAttribute('sandbox', 'allow-scripts allow-same-origin'); next.setAttribute('allow', 'fullscreen');
        next.allowFullscreen = true; next.referrerPolicy = 'no-referrer'; frame = next;
        const started = Date.now();
        function observe() {
          if (serial !== generation || frame !== next) return;
          const ready = !!view(); controls(ready);
          if (ready) { loading = false; loaded = true; status('Ready · Click an operator to inspect it.', 'ready'); controls(true); return; }
          try {
            const body = next.contentDocument?.body;
            if (body?.classList.contains('alert') || body?.classList.contains('welcome') && body?.classList.contains('message')) {
              loading = false;
              const detail = next.contentDocument.getElementById('message-text')?.textContent?.trim().slice(0, 350);
              status(detail || 'Netron could not display this graph. Unload it and try another component.', 'error'); controls(false); return;
            }
          } catch { /* The frame may still be navigating. */ }
          if (Date.now() - started > 300000 && !loaded) {
            loading = false; status('Layout is taking longer than expected. You can unload this graph to release its viewer.', 'error'); controls(false);
          } else status(loaded ? 'Updating graph layout…' : 'Netron is reading the model and arranging its operators…');
        }
        next.onload = observe; next.src = expected; host.append(next); $('graph-empty').hidden = true;
        remember(model, role); monitor = setInterval(observe, 400); observe();
      } else {
        if (!root.StudioStructureCanvas) throw Error('The structure canvas could not load. Reload this page and try again.');
        renderer = 'structure'; mode(role ? 'Registered component structure' : 'Model components');
        status('Reading the registered component structure…');
        const ownerSignal = controller.signal;
        structure = root.StudioStructureCanvas.mount(host, {
          modelId: model.id, role, initialParent: parent,
          load: async ({ parent: group = parent, offset = 0, limit = 48, query = '', signal } = {}) => {
            if (serial !== generation || ownerSignal.aborted) { const error = Error('View closed'); error.name = 'AbortError'; throw error; }
            const params = new URLSearchParams({ offset, limit });
            if (role) params.set('role', role);
            if (group) params.set('parent', group);
            if (query) params.set('query', query);
            if (signal?.aborted) { const error = Error('View closed'); error.name = 'AbortError'; throw error; }
            const value = await json('/models/' + encodeURIComponent(model.id) + '/canvas?' + params, signal || ownerSignal);
            if (serial !== generation || ownerSignal.aborted) { const error = Error('View closed'); error.name = 'AbortError'; throw error; }
            mode(value.kind === 'containment' ? 'Tensor containment · not execution order' : value.kind === 'pipeline' ? 'Configured pipeline components' : 'Registered component map');
            remember(model, role, group); return value;
          },
          onStatus: (message, tone) => { if (serial === generation) status(message, tone); },
          onNavigate: target => { if (serial === generation) navigate(target); },
        });
        const current = structure;
        const ready = await current.ready;
        if (serial !== generation || structure !== current) return;
        if (ready === false) throw Error('The component metadata could not be read. Try another component.');
        loading = false; loaded = true; $('graph-empty').hidden = true;
        controls(true); status('Ready · Select a node to inspect it; open groups to explore deeper.', 'ready');
      }
    } catch (error) {
      if (serial === generation && error.name !== 'AbortError') {
        structure?.dispose(); structure = null; loading = false; loaded = false;
        status(error.message, 'error'); empty('The graph is not open', error.message); controls();
      }
    }
  }
  function unload() {
    clearGraph(); $('graph-title').textContent = 'No graph loaded';
    empty('Graph unloaded', 'Choose any installed model and load it when you are ready.');
    status('Graph unloaded. Browser memory reclamation may take a moment.');
  }
  function selectionChanged() {
    clearGraph(); $('graph-title').textContent = 'No graph loaded';
    empty('Ready to load the selected model', 'Open its components, stored tensor structure or recorded ONNX graph. No Studio task is submitted.');
    status('Click Load graph to continue.');
  }
  function run(command) {
    const current = view(), method = methods[command];
    if (!current || !method) { status('Wait for the graph layout to finish before using its controls.'); return; }
    try {
      const result = current[method]();
      if (result?.catch) result.catch(() => status('The viewer could not complete this action.', 'error'));
    } catch { status('The viewer could not complete this action.', 'error'); }
  }
  function focus() {
    const enabled = document.documentElement.classList.toggle('graph-focus');
    $('graph-focus').textContent = enabled ? 'Exit focus mode' : 'Focus mode'; $('graph-focus').ariaPressed = String(enabled);
  }
  async function fullscreen() {
    try {
      if (document.fullscreenElement === workspace) await document.exitFullscreen();
      else if (workspace.requestFullscreen) await workspace.requestFullscreen();
      else throw Error('Fullscreen unavailable');
    } catch {
      if (!document.documentElement.classList.contains('graph-focus')) focus();
      status('Browser fullscreen is unavailable here. Focus mode fills this window; F11 can expand the browser.');
    }
  }
  function fullscreenChanged() { $('graph-fullscreen').textContent = document.fullscreenElement === workspace ? 'Exit fullscreen' : 'Fullscreen'; }
  async function initialize() {
    catalogController = new AbortController();
    try {
      const catalog = await json('/model-catalog', catalogController.signal);
      if (catalogController.signal.aborted) return;
      models = (catalog.models || []).filter(model => typeof model.id === 'string' && !model.id.startsWith('import-validation-') && model.installed !== false);
      modelSelect.replaceChildren();
      for (const model of models) {
        const option = document.createElement('option'); option.value = model.id;
        option.textContent = model.name + (model.enabled === false ? ' · disabled for generation' : ''); modelSelect.append(option);
      }
      modelSelect.value = models[0]?.id || '';
      const query = new URLSearchParams(root.location.search), id = query.get('model'), role = query.get('component') || '', parent = query.get('parent') || '';
      const validQuery = [...query.keys()].every(key => ['model', 'component', 'parent'].includes(key)) &&
        ['model', 'component', 'parent'].every(key => query.getAll(key).length <= 1) && parent.length <= 2048;
      const selected = models.find(model => model.id === id);
      if (selected) modelSelect.value = selected.id;
      updateComponents(role);
      if (!models.length) { empty('No installed models are available', 'Register or install a compatible model in Studio first.'); status('No registered installed models.'); return; }
      if ((id || role || parent) && (!validQuery || !selected || role && !parts(selected).some(part => part.role === role) || parent && !role)) {
        status('This link does not select an available registered component. Choose one above.', 'error'); return;
      }
      status('Choose a model, then click Load graph.');
      if (id && validQuery) load(parent);
    } catch (error) {
      if (error.name !== 'AbortError') { empty('Model list unavailable', error.message); status(error.message, 'error'); }
    }
  }
  modelSelect.onchange = () => { selectionChanged(); updateComponents(); };
  componentSelect.onchange = selectionChanged;
  $('graph-load').onclick = () => load(); $('graph-unload').onclick = unload;
  $('graph-focus').onclick = focus; $('graph-fullscreen').onclick = fullscreen;
  for (const button of commands) button.onclick = () => run(button.dataset.graphCommand);
  document.addEventListener('fullscreenchange', fullscreenChanged);
  root.addEventListener('pagehide', () => { catalogController?.abort(); clearGraph(); });
  root.addEventListener('pageshow', event => { if (event.persisted) unload(); });
  initialize();
})(typeof globalThis !== 'undefined' ? globalThis : this);
