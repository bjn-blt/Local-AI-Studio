const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

// Plain source-level event targets. No browser, native picker, real HTTP call,
// model upload, model runtime or persistent application state is used.
class Element {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.value = '';
    this.disabled = false; this.className = ''; this.files = []; this.listeners = new Map(); this._text = '';
    this.classList = {
      add: value => { this.className += ' ' + value; },
      remove: value => { this.className = this.className.split(/\s+/).filter(item => item !== value).join(' '); },
    };
  }
  append(...nodes) { for (const item of nodes) { item.parentNode = this; this.children.push(item); } }
  replaceChildren(...nodes) { this.children = []; this._text = ''; this.append(...nodes); }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(item => item.textContent).join(''); }
  setAttribute(name, value) { this[name] = value; }
  addEventListener(type, callback) { if (!this.listeners.has(type)) this.listeners.set(type, new Set()); this.listeners.get(type).add(callback); }
  removeEventListener(type, callback) { this.listeners.get(type)?.delete(callback); }
  dispatchEvent(event) { for (const callback of this.listeners.get(event.type) || []) callback(event); }
  querySelectorAll(selector) {
    const tags = selector.split(',').map(value => value.trim().toUpperCase());
    return this.children.flatMap(child => [...(tags.includes(child.tagName) ? [child] : []), ...child.querySelectorAll(selector)]);
  }
}
const records = [
  { id: 'qwen-preset', name: 'Existing text preset', adapter: 'ollama', architecture: 'qwen35-vision', kinds: ['text'], enabled: false },
  { id: 'sdxl-preset', name: 'Existing image preset', adapter: 'comfy_image', architecture: 'sdxl', kinds: ['image'] },
  { id: 'my-model', name: 'Already here', adapter: 'kokoro', kinds: ['tts'] },
  { id: 'my-model-2', name: 'Also here', adapter: 'whisper', kinds: ['asr'] },
];
const sessionId = 'a'.repeat(32);
const response = (value, ok = true) => ({ ok, json: async () => value });
const settle = () => new Promise(resolve => setImmediate(resolve));
function deferred() { let resolve, reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no; }); return { promise, resolve, reject }; }

function fixture(route = () => undefined, extra = {}) {
  const nodes = new Map();
  const document = {
    createElement: tag => new Element(tag),
    querySelector(selector) { if (!nodes.has(selector)) nodes.set(selector, new Element(selector === '#model-dialog' ? 'dialog' : 'div')); return nodes.get(selector); },
  };
  const tabs = document.querySelector('#model-dialog-tabs');
  tabs.append(new Element('button'), new Element('button'), new Element('button'));
  document.querySelector('#model-dialog-close').disabled = false;
  const calls = [], registered = [];
  const context = vm.createContext({ document, URLSearchParams,
    fetch: async (url, options) => {
      calls.push({ url, options });
      const result = await route(url, options);
      if (result !== undefined) return result;
      if (url === '/models/import/prepare') {
        const image = JSON.parse(options.body).template_id === 'sdxl-preset';
        return response({ id: sessionId, roles: [{ role: image ? 'checkpoint' : 'model', extensions: [image ? '.safetensors' : '.gguf'], required: true }], max_file_bytes: 10000000000 });
      }
      return response({ id: 'registered-model', released: true });
    },
  });
  vm.runInContext(fs.readFileSync(path.resolve(__dirname, '../control-panel/model-import.js'), 'utf8'), context);
  const api = context.StudioModelImport;
  const body = new Element('div');
  const options = {
    catalog: { models: records, defaults: { text: 'qwen-preset', image: 'sdxl-preset' } },
    onRegistered: async () => { registered.push(true); }, isBusy: () => false, ...extra,
  };
  api.mount(body, options);
  const field = name => body.querySelectorAll('input,select,textarea').find(item => item.name === name);
  const button = () => body.querySelectorAll('button').find(item => item.textContent === 'Add model');
  const findClass = (name, start = body) => [start, ...start.children.flatMap(child => descendants(child))].find(item => item.className?.split(/\s+/).includes(name));
  const descendants = item => [item, ...item.children.flatMap(descendants)];
  const enter = (key, value) => { const input = field(key); input.value = value; input.oninput?.(); };
  const weight = (name = 'weights.gguf', size = 1024) => ({ name, size, text() { throw Error('Weight bytes must never be read in JavaScript'); }, arrayBuffer() { throw Error('Weight bytes must never be buffered'); } });
  const choose = file => { field('import_weights').files = [file]; field('import_weights').onchange(); };
  const fill = () => { enter('import_name', 'Fresh model'); enter('import_license', 'MIT'); const file = weight(); choose(file); return file; };
  const pack = async value => { field('import_manifest').files = [{ name: 'pack.json', size: 512, text: async () => JSON.stringify(value) }]; await field('import_manifest').onchange(); };
  return { api, body, calls, registered, nodes, document, options, field, button, findClass, enter, weight, choose, fill, pack };
}
const validPack = () => ({ template_id: 'qwen-preset', id: 'new-pack', name: 'My pack', license: 'Apache-2.0', files: [{ role: 'model', name: 'pack.gguf' }] });

test('initial guided import is read-only, blank and explains pretrained weights and limited compatibility', () => {
  const view = fixture();
  assert.equal(view.calls.length, 0); assert.equal(view.field('import_name').value, ''); assert.equal(view.field('import_license').value, '');
  assert.equal(view.button().disabled, true); assert.match(view.body.textContent, /pretrained numbers/); assert.match(view.body.textContent, /not download, train or convert/);
  assert.match(view.body.textContent, /6B stored parameters/); assert.match(view.body.textContent, /reviewed adapter/);
  assert.deepEqual(view.field('import_template').children.map(item => item.value), ['qwen-preset']);
});

test('guided upload uses disabled compatible presets, raw File body and fixed role with metadata-only commit', async () => {
  const view = fixture(), file = view.fill(); await view.button().onclick();
  assert.deepEqual(JSON.parse(view.calls[0].options.body), { template_id: 'qwen-preset' });
  const upload = view.calls.find(item => item.url.startsWith('/model-files/upload?'));
  assert.equal(upload.options.body, file); assert.equal(upload.options.headers['Content-Type'], 'application/octet-stream');
  assert.match(upload.url, /role=model/); assert.match(upload.url, /session=aaaaaaaa/);
  const commit = JSON.parse(view.calls.find(item => item.url === '/models/import/commit').options.body);
  assert.deepEqual(commit, { session: sessionId, id: 'fresh-model', name: 'Fresh model', license: 'MIT', description: '' });
  assert.equal(view.registered.length, 1); assert.match(view.findClass('model-import-status').textContent, /Model added/); assert.equal(view.button().disabled, true);
});

test('generated IDs avoid collisions while an explicit duplicate is rejected before prepare', async () => {
  const view = fixture(); view.enter('import_name', 'My model'); view.enter('import_license', 'MIT'); view.choose(view.weight());
  assert.equal(view.field('import_id').value, 'my-model-3');
  view.enter('import_id', 'my-model'); await view.button().onclick(); assert.equal(view.calls.length, 0);
  assert.match(view.findClass('model-import-status').textContent, /already exists/);
});

test('unsupported formats, multiple files and size caps cannot start an import', async () => {
  const view = fixture(); view.enter('import_name', 'Fresh'); view.enter('import_license', 'MIT');
  for (const file of [view.weight('unsafe.pth'), view.weight('weights.gguf', 31), view.weight('weights.gguf', 10000000001)]) {
    view.choose(file); assert.equal(view.button().disabled, true); await view.button().onclick();
  }
  view.field('import_weights').files = [view.weight(), view.weight('other.gguf')]; view.field('import_weights').onchange();
  assert.match(view.findClass('model-import-status').textContent, /exactly one/); assert.equal(view.calls.length, 0);
});

test('drag/drop passes a single image checkpoint through the same validation and role contract', async () => {
  const view = fixture(); view.field('import_family').value = 'image'; view.field('import_family').onchange();
  assert.equal(view.field('import_weights').accept, '.safetensors'); assert.match(view.body.textContent, /LoRA, UNet-only/);
  view.enter('import_name', 'Own SDXL'); view.enter('import_license', 'Publisher terms');
  const file = view.weight('checkpoint.safetensors'), event = { dataTransfer: { files: [file] }, preventDefault() {}, stopPropagation() {} };
  view.findClass('model-import-dropzone').ondrop(event); await view.button().onclick();
  assert.equal(JSON.parse(view.calls[0].options.body).template_id, 'sdxl-preset');
  assert.match(view.calls.find(item => item.url.startsWith('/model-files/upload?')).url, /role=checkpoint/);
});

test('advanced data pack pre-fills supported identity without paths or execution fields', async () => {
  const view = fixture(); await view.pack(validPack());
  assert.equal(view.field('import_name').value, 'My pack'); assert.equal(view.field('import_id').value, 'new-pack');
  view.choose(view.weight('wrong.gguf')); assert.equal(view.button().disabled, true);
  view.choose(view.weight('pack.gguf')); await view.button().onclick();
  assert.equal(JSON.parse(view.calls.find(item => item.url === '/models/import/commit').options.body).id, 'new-pack');
});

test('advanced packs reject unsupported templates, roles, multiple files, commands, path names and invalid IDs before prefill', async () => {
  const variants = [
    { template_id: 'my-model' }, { files: [{ role: 'checkpoint', name: 'pack.gguf' }] },
    { files: [...validPack().files, { role: 'model', name: 'another.gguf' }] },
    { command: 'cmd.exe' }, { files: [{ role: 'model', name: '../pack.gguf' }] }, { id: undefined },
  ];
  for (const invalid of variants) {
    const view = fixture(); await view.pack({ ...validPack(), ...invalid });
    assert.equal(view.field('import_name').value, ''); assert.equal(view.calls.length, 0); assert.equal(view.button().disabled, true);
    assert.match(view.findClass('model-import-status').className, /error/);
  }
});

test('all import and dialog controls lock while active, duplicate clicks and Escape cannot interrupt', async () => {
  const gate = deferred(), view = fixture(url => url === '/models/import/prepare' ? gate.promise : undefined); view.fill();
  const operation = view.button().onclick(); await settle(); assert.equal(view.api.isBusy(), true);
  assert.ok(view.body.querySelectorAll('input,select,textarea,button').every(item => item.disabled));
  assert.ok(view.document.querySelector('#model-dialog-tabs').querySelectorAll('button').every(item => item.disabled));
  assert.equal(view.document.querySelector('#model-dialog-close').disabled, true);
  let prevented = false; view.document.querySelector('#model-dialog').dispatchEvent({ type: 'cancel', preventDefault() { prevented = true; } });
  assert.equal(prevented, true); await view.button().onclick(); assert.equal(view.calls.length, 1);
  gate.resolve(response({ id: sessionId, roles: [{ role: 'model', extensions: ['.gguf'], required: true }], max_file_bytes: 10000000000 }));
  await operation; assert.equal(view.api.isBusy(), false); assert.equal(view.document.querySelector('#model-dialog-close').disabled, false);
});

test('failed upload releases its prepared session while retaining the original failure', async () => {
  const view = fixture(url => url.startsWith('/model-files/upload?') ? response({ error: 'Upload interrupted' }, false) : url === '/models/import/release' ? response({ error: 'Cleanup also failed' }, false) : undefined);
  view.fill(); await view.button().onclick();
  assert.ok(view.calls.some(item => item.url === '/models/import/release'));
  assert.ok(!view.calls.some(item => item.url === '/models/import/commit'));
  assert.match(view.findClass('model-import-status').textContent, /^Upload interrupted$/);
});

test('changed prepare role or cap is rejected and its prepared session released before uploading', async () => {
  for (const patch of [{ roles: [{ role: 'checkpoint', extensions: ['.gguf'], required: true }] }, { max_file_bytes: 64 }]) {
    const view = fixture(url => url === '/models/import/prepare' ? response({ id: sessionId, roles: [{ role: 'model', extensions: ['.gguf'], required: true }], max_file_bytes: 10000000000, ...patch }) : undefined);
    view.fill(); await view.button().onclick(); assert.equal(view.calls.filter(item => item.url.startsWith('/model-files/upload?')).length, 0);
    assert.ok(view.calls.some(item => item.url === '/models/import/release'));
  }
});

test('uncertain commit does not release, retry or claim rollback and asks users to check the library', async () => {
  const view = fixture(url => url === '/models/import/commit' ? response({ error: 'Registration connection lost' }, false) : undefined);
  view.fill(); await view.button().onclick(); const before = view.calls.length; await view.button().onclick();
  assert.equal(view.calls.length, before); assert.ok(!view.calls.some(item => item.url === '/models/import/release'));
  assert.match(view.findClass('model-import-status').textContent, /Check Model library/);
  assert.match(view.findClass('model-import-status').textContent, /retained for safe recovery/);
});

test('successful commit remains successful if the library refresh fails', async () => {
  const view = fixture(undefined, { onRegistered: async () => { throw Error('Refresh failed'); } });
  view.fill(); await view.button().onclick(); assert.match(view.findClass('model-import-status').className, /success/);
  assert.match(view.findClass('model-import-status').textContent, /Model added, but the library could not refresh/);
  assert.ok(!view.calls.some(item => item.url === '/models/import/release'));
});

test('late manifest reads cannot repaint after destroy or a model type change', async () => {
  for (const action of ['destroy', 'change']) {
    const gate = deferred(), view = fixture(); view.field('import_manifest').files = [{ name: 'pack.json', size: 512, text: () => gate.promise }];
    const loading = view.field('import_manifest').onchange();
    if (action === 'destroy') view.api.destroy(); else { view.field('import_family').value = 'image'; view.field('import_family').onchange(); }
    gate.resolve(JSON.stringify(validPack())); await loading;
    assert.equal(view.field('import_name').value, ''); assert.equal(view.calls.length, 0);
    if (action === 'change') assert.equal(view.field('import_family').value, 'image');
    else assert.equal(view.document.querySelector('#model-dialog').listeners.get('cancel').size, 0);
  }
});

test('destroy does not abort or repaint an accepted commit; the creation draft is never consulted or changed', async () => {
  const gate = deferred(), view = fixture(url => url === '/models/import/commit' ? gate.promise : undefined);
  const draft = view.document.querySelector('#job-form'); draft.value = 'Untouched user draft';
  view.fill(); const operation = view.button().onclick(); await settle();
  assert.ok(view.calls.some(item => item.url === '/models/import/commit')); const message = view.findClass('model-import-status').textContent;
  view.api.destroy(); gate.resolve(response({ id: 'fresh-model' })); await operation;
  assert.equal(view.findClass('model-import-status').textContent, message); assert.equal(view.api.isBusy(), false);
  assert.equal(draft.value, 'Untouched user draft'); assert.equal(view.registered.length, 1);
  assert.ok(!view.calls.some(item => item.url === '/models/import/release'));
});
