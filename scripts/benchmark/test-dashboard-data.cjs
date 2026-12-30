const { test } = require('node:test');
const assert = require('node:assert/strict');
const { read, metrics, memoryConsumers, memoryWarning, parameterRows, label } = require('../control-panel/dashboard-data.js');

test('resource failure preserves healthy service and completed jobs', async () => {
  const state = await read(async path => {
    if (path === '/system/resources') throw Error('telemetry failed');
    if (path === '/health') return { status: 'ok', active_job: null };
    return { jobs: [{ id: 'saved-job', status: 'completed' }] };
  });
  assert.equal(state.health.status, 'ok');
  assert.equal(state.jobs.jobs[0].id, 'saved-job');
  assert.equal(state.resources, null);
  assert.deepEqual(state.errors, ['Resource readings unavailable: telemetry failed']);
  assert.ok(metrics(state.resources).every(([, value]) => value === 'Unavailable'));
});

test('job-list failure preserves resource readings and health', async () => {
  const state = await read(async path => {
    if (path === '/jobs') throw Error('temporary database failure');
    return path === '/health' ? { status: 'ok' } : { ram_available_bytes: 3 * 2 ** 30 };
  });
  assert.equal(state.health.status, 'ok');
  assert.equal(state.resources.ram_available_bytes, 3 * 2 ** 30);
  assert.equal(state.jobs, null);
});

test('low memory is shown separately from connection failure', () => {
  assert.match(memoryWarning({ ram_available_bytes: .9 * 2 ** 30 }), /Low memory: 0.9 GiB/);
  assert.match(memoryWarning({ ram_available_bytes: .9 * 2 ** 30 }), /at least 2 GiB/);
  assert.equal(memoryWarning({ ram_available_bytes: 2 * 2 ** 30 }), '');
  assert.equal(memoryWarning(null), '');
});

test('zero VRAM is labeled idle, while unavailable telemetry never becomes zero', () => {
  const idle=metrics({gpus:[{name:'NVIDIA GeForce RTX 4050',memory_used_mib:0,memory_total_mib:6141,utilization_percent:0}]})[1];
  assert.equal(idle[1],'0 / 6141 MiB');
  assert.match(idle[2],/Idle.*unloaded/);
  assert.match(idle[2],/0% compute/);
  assert.equal(metrics({gpus:[{memory_used_mib:null,memory_total_mib:6141,utilization_percent:null}]})[1][1],'Unavailable');
  assert.match(metrics({gpu_csv:'0, 6141, 0, 41',queue_wait_reason:'waiting'})[1][2],/Waiting for RAM/);
});

test('RAM users are limited, readable and unknown values stay unavailable', () => {
  const entries=memoryConsumers({top_memory_processes:[
    {name:'firefox.exe',rss_bytes:2.5*2**30,processes:12},
    {name:'node.exe',rss_bytes:400*2**20,processes:3},
    {name:'private.exe',rss_bytes:null,processes:1},
    {name:'third.exe',rss_bytes:200*2**20,processes:1},
    {name:'fourth.exe',rss_bytes:100*2**20,processes:1},
  ]});
  assert.equal(entries.length,3);
  assert.equal(entries[0].name,'Firefox');
  assert.equal(entries[0].memory,'2.5 GiB');
  assert.equal(entries[1].memory,'400 MiB');
  assert.match(entries[0].detail,/12 processes.*shared pages/);
  assert.deepEqual(memoryConsumers(null),[]);
});

test('hardware guidance uses actual thresholds without promising job capacity', () => {
  const reading=metrics({ram_available_bytes:1.5*2**30,disk_free_bytes:80*2**30,
    gpus:[{memory_used_mib:0,memory_total_mib:6141,utilization_percent:0,temperature_c:44}]});
  assert.match(reading[0][2],/Free 0.5 GiB more/);
  assert.match(reading[1][2],/44°C/);
  assert.match(reading[2][2],/5 GiB above the 75 GiB reserve/);
  assert.match(metrics({disk_free_bytes:70*2**30})[2][2],/Below the 75 GiB reserve/);
  assert.equal(metrics(null)[2][2],'');
});

test('an active RAM pause stays visible above the initial two-GiB threshold', () => {
  const value={active_memory_wait:true,ram_available_bytes:2.1*2**30,queue_wait_reason:'Close unused apps; waiting for 2.25 GiB.'};
  assert.match(memoryWarning(value),/2.25 GiB/);
  assert.match(metrics(value)[0][2],/Job retained.*2.25 GiB/);
});

test('research settings preserve verbatim state, questions, options and articles', () => {
  const values={state:'lowercase STATE — Қазақша',question:'which team?',options:'one option\nSecond Option',article:'my article stays unchanged',decision_type:'choice',max_length:1024};
  const before=JSON.stringify(values);
  const rows=Object.fromEntries(parameterRows({kind:'decision',settings:{values}}));
  assert.equal(rows['State / context'],values.state);assert.equal(rows.Question,values.question);
  assert.equal(rows['Options or scale levels'],values.options);assert.equal(rows.Article,values.article);
  assert.equal(rows['Decision type'],'Choose an option');assert.equal(rows['Token budget'],'1024');
  assert.equal(JSON.stringify(values),before);assert.equal(label('ncm'),'Summary · NCM');
});
