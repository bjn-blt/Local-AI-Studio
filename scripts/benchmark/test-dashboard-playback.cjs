const { test } = require('node:test');
const assert = require('node:assert/strict');
const { createJobList, estimateText } = require('../control-panel/dashboard-data.js');

// Source-level DOM fixture only: no browser, network, codec or real media.
// Detaching a subtree or assigning src discards simulated playback state,
// making the original polling regression observable through player identity.
class Node {
  constructor(document, tag) {
    this.ownerDocument = document;
    this.dataset = {};
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.parentNode = null;
    this._text = '';
    this.currentTime = 0;
    this.paused = true;
    this.ended = false;
    this.volume = 1;
    this.playbackRate = 1;
    this.srcAssignments = 0;
    this.detachments = 0;
  }
  get isConnected() { return this.root || !!this.parentNode?.isConnected; }
  get firstChild() { return this.children[0] || null; }
  get nextSibling() {
    const siblings = this.parentNode?.children || [];
    return siblings[siblings.indexOf(this) + 1] || null;
  }
  set textContent(value) { this.replaceChildren(); this._text = String(value); }
  get textContent() { return this._text; }
  set src(value) { this._src = value; this.srcAssignments++; this.currentTime = 0; this.paused = true; }
  get src() { return this._src; }
  append(...nodes) { for (const node of nodes) this.insertBefore(node, null); }
  insertBefore(node, anchor) {
    if (node.parentNode) node.remove();
    const index = anchor ? this.children.indexOf(anchor) : this.children.length;
    assert.ok(index >= 0, 'valid insertion anchor');
    this.children.splice(index, 0, node);
    node.parentNode = this;
    return node;
  }
  disconnect() {
    this.detachments++;
    this.currentTime = 0;
    this.paused = true;
    if (this.ownerDocument.fullscreenElement === this) this.ownerDocument.fullscreenElement = null;
    for (const child of this.children) child.disconnect();
  }
  remove() {
    if (!this.parentNode) return;
    if (this.isConnected) this.disconnect();
    const parent = this.parentNode;
    parent.children.splice(parent.children.indexOf(this), 1);
    this.parentNode = null;
  }
  replaceChildren(...nodes) {
    for (const child of [...this.children]) child.remove();
    this.append(...nodes);
  }
}
function fixture(options) {
  const document = { createElement: tag => new Node(document, tag) };
  const container = document.createElement('div');
  container.root = true;
  return { document, container, view: createJobList(container, options) };
}
function nodes(root, tag) {
  return root.children.flatMap(child => [...(child.tagName === tag ? [child] : []), ...nodes(child, tag)]);
}
function job(id = 'original', artifacts = [file('demo.mp4')]) {
  return { id, kind: 'pipeline', status: 'completed', input: { topic: id }, result: { artifacts } };
}
function file(name, sha256 = 'verified-sha') {
  return { path: 'C:\\AI\\outputs\\' + name, url: '/artifacts/' + name, sha256 };
}

test('RAM wait keeps a running job cancellable and resumes its existing row', async () => {
  let cancelled;
  const {container,view}=fixture({onCancel:async id=>{cancelled=id}});
  const waiting={...job('memory-wait',[]),status:'running',progress:{stage:'waiting_memory',detail:'Close unused apps to resume.'}};
  view.update([waiting]);
  const card=nodes(container,'DETAILS')[0];
  const button=nodes(card,'BUTTON')[0];
  assert.equal(button.hidden,false);
  assert.equal(nodes(card,'SPAN').find(node=>node.className==='state running').textContent,'Waiting for RAM');
  assert.equal(nodes(card,'SPAN').find(node=>node.className==='state running').dataset.status,'waiting_memory');
  await button.onclick();assert.equal(cancelled,'memory-wait');
  view.update([{...waiting,progress:{stage:'generating'}}]);
  assert.equal(nodes(container,'DETAILS')[0],card);
  assert.equal(nodes(card,'SPAN').find(node=>node.className==='state running').textContent,'Running');
  assert.equal(nodes(card,'SPAN').find(node=>node.className==='state running').dataset.status,'running');
  view.update([{...waiting,status:'cancelling'}]);
  const cancelling=nodes(card,'SPAN').find(node=>node.className==='state cancelling');
  assert.equal(cancelling.textContent,'Cancelling');assert.equal(cancelling.dataset.status,'cancelling','cancellation takes precedence over a retained RAM-wait stage');
});

test('repeated polls retain video, WAV and FLAC players and their playback state', () => {
  const { document, container, view } = fixture();
  const snapshot = job('original', [file('demo.mp4'), file('speech.wav'), file('music.flac')]);
  view.update([snapshot]);
  const players = [...nodes(container, 'VIDEO'), ...nodes(container, 'AUDIO')];
  assert.equal(players.length, 3);
  for (const player of players) {
    player.currentTime = 3.25;
    player.paused = false;
    player.volume = .35;
    player.muted = true;
    player.playbackRate = 1.25;
  }
  document.fullscreenElement = players[0];
  for (let poll = 0; poll < 12; poll++) view.update(JSON.parse(JSON.stringify([snapshot])));
  assert.deepEqual([...nodes(container, 'VIDEO'), ...nodes(container, 'AUDIO')], players);
  assert.equal(document.fullscreenElement, players[0]);
  for (const player of players) {
    assert.equal(player.currentTime, 3.25);
    assert.equal(player.paused, false);
    assert.equal(player.volume, .35);
    assert.equal(player.muted, true);
    assert.equal(player.playbackRate, 1.25);
    assert.equal(player.srcAssignments, 1);
    assert.equal(player.detachments, 0);
    assert.equal(player.isConnected, true);
  }
});

test('new jobs, metadata and new result files do not detach an existing player', () => {
  const { container, view } = fixture();
  const old = job();
  view.update([old]);
  const player = nodes(container, 'VIDEO')[0];
  player.currentTime = 7;
  player.paused = false;
  const arriving = { ...job('new', []), status: 'running' };
  view.update([arriving, { ...old, progress: { detail: 'Saved results' }, result: { artifacts: [...old.result.artifacts, file('captions.srt')] } }]);
  assert.equal(nodes(container, 'DETAILS').length, 2);
  assert.equal(nodes(container, 'A').length, 2);
  assert.equal(nodes(container, 'VIDEO')[0], player);
  assert.equal(player.currentTime, 7);
  assert.equal(player.detachments, 0);
  assert.equal(player.srcAssignments, 1);
});

test('playing or paused media survives job-list window pruning until it ends', () => {
  const { container, view } = fixture();
  view.update([job()]);
  const player = nodes(container, 'VIDEO')[0];
  player.currentTime = 4;
  player.paused = false;
  view.update([job('new', [])]);
  assert.equal(player.isConnected, true);
  player.paused = true;
  view.update([job('new', [])]);
  assert.equal(player.currentTime, 4);
  assert.equal(player.isConnected, true);
  player.ended = true;
  view.update([job('new', [])]);
  assert.equal(player.isConnected, false);
});

test('late results create a player once; changed content creates a new player', () => {
  const { container, view } = fixture();
  view.update([{ ...job('original', []), status: 'running', result: null }]);
  assert.equal(nodes(container, 'VIDEO').length, 0);
  view.update([job()]);
  const player = nodes(container, 'VIDEO')[0];
  view.update([job()]);
  assert.equal(player.srcAssignments, 1);
  view.update([job('original', [file('demo.mp4', 'changed-sha')])]);
  const changed = nodes(container, 'VIDEO')[0];
  assert.notEqual(changed, player);
  assert.match(changed.src, /v=changed-sha$/);
});

test('in-place job updates retain functional cancellation control', async () => {
  const cancelled = [];
  const { container, view } = fixture({ onCancel: async id => cancelled.push(id) });
  view.update([{ ...job(), status: 'queued' }]);
  const button = nodes(container, 'BUTTON')[0];
  assert.equal(button.hidden, false);
  await button.onclick();
  assert.deepEqual(cancelled, ['original']);
  view.update([job()]);
  assert.equal(nodes(container, 'BUTTON')[0], button);
  assert.equal(button.hidden, true);
});

test('long history starts collapsed and manual expansion survives polling', () => {
  const { container, view } = fixture();
  const history = Array.from({ length: 40 }, (_, index) => job('task-' + index, []));
  view.update(history);
  const cards = nodes(container, 'DETAILS');
  assert.equal(cards.length, 40);
  assert.ok(cards.every(card => card.open === false));
  cards[2].open = true;
  container.scrollTop = 180;
  view.update(JSON.parse(JSON.stringify(history)));
  assert.equal(nodes(container, 'DETAILS')[2], cards[2]);
  assert.equal(cards[2].open, true);
  assert.equal(container.scrollTop, 180);
});

test('search and status filtering retain cards and report accurate counts', () => {
  let stats;
  const { container, view } = fixture({ onChange: value => { stats = value; } });
  view.update([
    { ...job('waiting', []), status: 'queued', input: { topic: 'Mountain lake' } },
    { ...job('finished', []), input: { topic: 'Orange robot' } },
    { ...job('failed', []), status: 'failed', error: 'Need memory' },
  ]);
  const cards = nodes(container, 'DETAILS');
  assert.equal(stats.active, 1);
  assert.equal(stats.total, 3);
  view.setFilter({ status: 'active', query: 'MOUNTAIN' });
  assert.deepEqual(cards.map(card => card.hidden), [false, true, true]);
  assert.equal(stats.visible, 1);
  view.setFilter({ status: 'all', query: 'does not exist' });
  assert.equal(stats.visible, 0);
  assert.ok(cards.every(card => card.hidden));
  const empty = container.children.find(node => node.tagName === 'P');
  assert.equal(empty.hidden, false);
  assert.match(empty.textContent, /No jobs match/);
  view.setFilter({ status: 'all', query: '' });
  assert.ok(cards.every(card => !card.hidden));
  assert.equal(nodes(container, 'DETAILS')[0], cards[0]);
});

test('filters preserve media in use and collapse-all never recreates players', () => {
  let stats;
  const { container, view } = fixture({ onChange: value => { stats = value; } });
  view.update([job()]);
  const card = nodes(container, 'DETAILS')[0];
  const player = nodes(container, 'VIDEO')[0];
  card.open = true;
  player.currentTime = 5;
  player.paused = false;
  view.setFilter({ status: 'failed', query: 'unmatched' });
  assert.equal(card.hidden, false);
  assert.equal(stats.playingOutsideFilter, 1);
  assert.equal(card.open, true);
  view.collapseAll();
  assert.equal(card.open, false);
  assert.equal(player.currentTime, 5);
  assert.equal(player.paused, false);
  assert.equal(player.detachments, 0);
  assert.equal(player.srcAssignments, 1);
  player.paused = true;
  player.ended = true;
  view.update([job()]);
  assert.equal(card.hidden, true);
  assert.equal(stats.visible, 0);
});

test('human task names and complete settings omit input and output filenames', () => {
  const {container,view}=fixture();
  const snapshot={...job('9d79208bdeadbeef', [file('private-input-name.wav')]),kind:'music',created:'2026-10-21T11:00:00Z',
    input:{prompt:'A gentle song',lyrics:'Morning light',seed:42,image:'C:\\Private\\secret.png'},
    settings:{values:{prompt:'A gentle song',lyrics:'Morning light',seed:42,image:'upload:private-token',seconds:30,vocal_language:'en'},presets:{Steps:8,Planner:'Qwen 1.7B','Time Signature':'4/4',Key:'C Major'}}};
  const original=JSON.stringify(snapshot);
  view.update([snapshot]);
  const title=nodes(container,'SPAN').find(node=>node.className==='job-name').textContent;
  assert.match(title,/Music/);assert.doesNotMatch(title,/9d79208b/);
  const values=nodes(container,'DD').map(node=>node.textContent);
  assert.ok(values.includes('Morning light'));assert.ok(values.includes('42'));assert.ok(values.includes('30'));assert.ok(values.includes('English'));assert.ok(values.includes('8'));assert.ok(values.includes('Attached'));
  assert.ok(values.includes('Qwen 1.7B'));assert.ok(values.includes('C major'));
  const labels=nodes(container,'DT').map(node=>node.textContent);
  assert.ok(labels.includes('Vocal language'));assert.ok(labels.includes('Time signature'));
  assert.ok(values.every(value=>!value.includes('secret.png')&&!value.includes('private-token')));
  assert.equal(nodes(container,'A')[0].textContent,'Open audio');
  view.update([snapshot]);assert.equal(nodes(container,'DD').length,values.length);
  assert.equal(JSON.stringify(snapshot),original,'display casing must never rewrite saved task data');
});

test('saved external artifact URLs keep media state and save-again control works', async () => {
  let saved;
  const {container,view}=fixture({onSave:async value=>{saved=value.id}});
  const snapshot=job('external',[{path:'D:\\My Results\\private-song.flac',url:'/files/artifacts/token',sha256:'audio-hash',extension:'.flac',label:'Music'}]);
  view.update([snapshot]);const player=nodes(container,'AUDIO')[0];player.currentTime=5;player.paused=false;
  const button=nodes(container,'BUTTON').find(node=>node.textContent==='Save results…');await button.onclick();assert.equal(saved,'external');
  view.update([{...snapshot,result:{artifacts:[{...snapshot.result.artifacts[0],path:'D:\\Another Folder\\Music.flac'}]}}]);
  assert.equal(nodes(container,'AUDIO')[0],player);assert.equal(player.currentTime,5);assert.equal(player.srcAssignments,1);assert.equal(player.detachments,0);
});

test('untrusted result URLs never become links or media sources', () => {
  const {container,view}=fixture();
  view.update([job('unsafe',[{...file('bad.mp4'),url:'https://untrusted.example/video.mp4'},
    {...file('script.mp4'),url:'javascript:alert(1)'},file('safe.mp4')])]);
  assert.equal(nodes(container,'A').length,1);assert.equal(nodes(container,'VIDEO').length,1);
  assert.match(nodes(container,'VIDEO')[0].src,/^\/artifacts\//);
});

test('Requeue appears only for retryable tasks and new queued rows preserve the original player',async()=>{
  const calls=[];
  const {container,view}=fixture({onRequeue:async value=>calls.push(value)});
  const states=['failed','cancelled','interrupted','completed','queued','running','cancelling'];
  const history=states.map(status=>({...job(status,status==='failed'?[file('partial.mp4')]:[]),status}));
  view.update(history);
  const cards=nodes(container,'DETAILS');const player=nodes(container,'VIDEO')[0];
  player.currentTime=2.25;player.paused=false;
  for(let index=0;index<states.length;index++){
    const retry=nodes(cards[index],'BUTTON').find(node=>node.textContent==='Requeue');
    assert.equal(retry.hidden,!['failed','cancelled','interrupted'].includes(states[index]),states[index]);
    assert.equal(nodes(cards[index],'SPAN').find(node=>node.className.startsWith('state ')).dataset.status,states[index]);
  }
  const updated={...history[0],input:{topic:'Latest failed settings',seed:981}};
  view.update([updated,...history.slice(1)]);
  await nodes(cards[0],'BUTTON').find(node=>node.textContent==='Requeue').onclick();
  assert.equal(calls.length,1);assert.equal(calls[0],updated,'callback receives the latest stored snapshot');
  view.update([{...job('new-attempt',[]),status:'queued'},updated,...history.slice(1)]);
  assert.equal(nodes(container,'DETAILS').find(node=>node===cards[0]),cards[0]);
  assert.equal(nodes(container,'VIDEO')[0],player);assert.equal(player.currentTime,2.25);
  assert.equal(player.srcAssignments,1);assert.equal(player.detachments,0);
});

test('a missing-input requeue error keeps Restore form available through polls',async()=>{
  const restored=[];
  const failure=Error('Previous image is unavailable. Reattach it.');
  failure.details={retry_input:{prompt:'Original words',seed:167,width:1024}};
  const {container,view}=fixture({onRequeue:async()=>{throw failure},onRestore:(value,input)=>restored.push({value,input})});
  const snapshot={...job('needs-file',[]),kind:'image',status:'interrupted',input:{prompt:'Original words',seed:167,image:'upload:old-file'}};
  view.update([snapshot]);
  const card=nodes(container,'DETAILS')[0];
  const retry=nodes(card,'BUTTON').find(node=>node.textContent==='Requeue');
  const restore=nodes(card,'BUTTON').find(node=>node.textContent==='Restore form');
  assert.equal(restore.hidden,true);await retry.onclick();assert.equal(restore.hidden,false);
  for(let poll=0;poll<4;poll++)view.update(JSON.parse(JSON.stringify([snapshot])));
  assert.equal(nodes(container,'DETAILS')[0],card);assert.equal(restore.hidden,false);
  assert.ok(nodes(card,'P').some(node=>node.textContent.includes(failure.message)));
  restore.onclick();assert.equal(restored.length,1);
  assert.deepEqual(restored[0].input,{prompt:'Original words',seed:167,width:1024});
  assert.equal(restored[0].value.id,'needs-file');assert.equal(retry.disabled,false);
});

test('runtime ranges use seconds or minutes and update without replacing job cards',()=>{
  assert.equal(estimateText({low_seconds:7,high_seconds:64}),'Estimated run: 5–65 s');
  assert.equal(estimateText({low_seconds:125,high_seconds:245}),'Estimated run: 2–4.5 min');
  assert.equal(estimateText({low_seconds:10,high_seconds:150}),'Estimated run: 10 s–2.5 min');
  assert.equal(estimateText({low_seconds:1,high_seconds:450}),'Estimated run: 1 s–7.5 min','the lower bound must not be rounded upward to half a minute');
  assert.equal(estimateText({low_seconds:NaN,high_seconds:30}),'');
  assert.equal(estimateText({low_seconds:20,high_seconds:10}),'');
  const {container,view}=fixture();
  const snapshot={...job('estimate',[]),status:'queued',estimate:{low_seconds:10,high_seconds:45,note:'Rough range; queue wait excluded.'}};
  view.update([snapshot]);const card=nodes(container,'DETAILS')[0];
  const estimate=nodes(card,'SPAN').find(node=>node.className==='job-estimate');
  assert.equal(estimate.textContent,'Estimated run: 10–45 s');assert.equal(estimate.title,snapshot.estimate.note);
  view.update([{...snapshot,estimate:{low_seconds:125,high_seconds:245}}]);
  assert.equal(nodes(container,'DETAILS')[0],card);assert.equal(estimate.textContent,'Estimated run: 2–4.5 min');
});
