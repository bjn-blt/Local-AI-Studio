const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const panel=path.resolve(__dirname,'../control-panel');

test('all user-authored text fields start empty while numeric settings remain',()=>{
  const nodes=new Map();
  const context=vm.createContext({document:{querySelector:selector=>{
    if(!nodes.has(selector))nodes.set(selector,{addEventListener(){}});
    return nodes.get(selector);
  },addEventListener(){}},DashboardData:{createJobList(){return {}}},
  fetch:()=>new Promise(()=>{}),setInterval(){}});
  vm.runInContext(fs.readFileSync(path.join(panel,'app.js'),'utf8'),context);
  const defaults=vm.runInContext('defaults',context);
  for(const fields of Object.values(defaults))for(const key of ['topic','prompt','text','query','lyrics','style','state','question','article','options']){
    if(key in fields)assert.equal(fields[key],'',key+' must not contain a sample prompt');
  }
  assert.equal(defaults.image.width,768);assert.equal(defaults.image.height,768);
  assert.equal(defaults.music.seconds,10);assert.equal(defaults.pipeline.preset,'balanced');
});

test('page assets decode strictly as UTF-8 without corrupted punctuation',()=>{
  const decoder=new TextDecoder('utf-8',{fatal:true});
  for(const file of ['index.html','app.js','dashboard-data.js','style.css','model-panel.js','model-import.js','model-explorer.js','model-explorer.css','n8n-panel.js','n8n-panel.css','model-graph.html','model-graph.js','model-graph.css','model-structure-canvas.js','model-structure-canvas.css']){
    const source=decoder.decode(fs.readFileSync(path.join(panel,file)));
    for(const bad of ['\u00c2\u00b7','\u00e2\u20ac','\ufffd'])assert.ok(!source.includes(bad),file+' contains mojibake');
  }
  const html=fs.readFileSync(path.join(panel,'index.html'),'utf8');
  assert.match(html,/<meta charset="utf-8">/);
  assert.ok(html.includes('Local only · 127.0.0.1:8002'));
  assert.ok(html.includes('Choose save folder…'));
  const revisions=[...html.matchAll(/(?:href|src)="\/(?:style\.css|dashboard-data\.js|model-panel\.js|model-import\.js|app\.js|model-explorer\.(?:css|js)|n8n-panel\.(?:css|js))\?v=([^"]+)"/g)].map(match=>match[1]);
  assert.equal(revisions.length,9);assert.equal(new Set(revisions).size,1,'page assets should load the same cache revision');
  const css=fs.readFileSync(path.join(panel,'style.css'),'utf8');
  assert.doesNotMatch(css,/text-transform:\s*(?:capitalize|uppercase)/);
});

test('the model explorer is linked before model controls and combines architecture and layers',()=>{
  const html=fs.readFileSync(path.join(panel,'index.html'),'utf8');
  assert.match(html,/id="open-model-learning">Explore models<\/button>/);
  assert.match(html,/data-view="explorer">Architecture and layers<\/button>/);
  assert.doesNotMatch(html,/data-view="architecture"/);
  assert.match(html,/<link rel="stylesheet" href="\/model-explorer\.css\?v=/);
  assert.ok(html.indexOf('src="/model-explorer.js')<html.indexOf('src="/model-panel.js'));
  assert.ok(html.indexOf('src="/model-import.js')<html.indexOf('src="/model-panel.js'));
});

test('the graph canvas is accessible within the model explorer and serves matching local UTF-8 assets',()=>{
  const html=fs.readFileSync(path.join(panel,'index.html'),'utf8');
  const entry=html.match(/<a\b[^>]*\bid="open-model-graph"[^>]*>Graph canvas<\/a>/)?.[0];
  assert.ok(entry,'the model explorer needs a discoverable graph canvas link');
  assert.match(entry,/\bhref="\/model-graph"/);
  assert.match(entry,/\btarget="_blank"/);
  assert.match(entry,/\brel="noopener noreferrer"/);
  const screen=fs.readFileSync(path.join(panel,'model-graph.html'),'utf8');
  assert.match(screen,/<meta charset="utf-8">/);
  const graphCss=screen.match(/href="\/model-graph\.css\?v=([^"]+)"/);
  const graphJs=screen.match(/src="\/model-graph\.js\?v=([^"]+)"/);
  assert.ok(graphCss);assert.ok(graphJs);assert.equal(graphCss[1],graphJs[1]);
  assert.ok(screen.indexOf('src="/model-structure-canvas.js')<screen.indexOf('src="/model-graph.js'));
  assert.match(screen,/href="\/model-structure-canvas\.css\?v=/);
  assert.doesNotMatch(screen,/src="\/(?:app|model-panel|dashboard-data|n8n-panel)\.js/,'the graph screen must not run task form or queue controls');
  const revisions=[...html.matchAll(/(?:href|src)="\/(?:style\.css|dashboard-data\.js|model-panel\.js|model-import\.js|app\.js|model-explorer\.(?:css|js)|n8n-panel\.(?:css|js))\?v=([^"]+)"/g)].map(match=>match[1]);
  assert.ok(revisions.length);assert.equal(new Set(revisions).size,1);
});
