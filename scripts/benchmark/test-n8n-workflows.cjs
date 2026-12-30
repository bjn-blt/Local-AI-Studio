'use strict';
// Execute the actual checked-in n8n expressions using deterministic Studio
// response fixtures. No installed n8n profile, workflows or model engine runs.
const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),vm=require('node:vm');
const directory=path.resolve(__dirname,'../../workflows/n8n');
const files=fs.readdirSync(directory).filter(name=>name.endsWith('.json'));
const read=name=>JSON.parse(fs.readFileSync(path.join(directory,name),'utf8'));
function expression(value,json,results){
 if(typeof value!=='string'||!value.startsWith('={{'))return value;
 const context=vm.createContext({$json:json,$:name=>({first:()=>({json:results[name]})})});
 return JSON.parse(JSON.stringify(vm.runInContext('('+value.slice(3,-2).trim()+')',context,{timeout:100})));
}
function settings(node,results){const values={};for(const item of node.parameters.assignments.assignments)values[item.name]=item.type==='object'&&!item.value.startsWith('={{')?JSON.parse(item.value):expression(item.value,{},results);return values;}

test('every shipped n8n example is inactive, credential-free and uses the queued API only',()=>{
 assert.equal(files.length,4);
 for(const name of files){const workflow=read(name),names=new Set(workflow.nodes.map(node=>node.name));
  assert.equal(workflow.active,false,name);assert.equal(workflow.settings.executionTimeout,3900,name);assert.equal(names.size,workflow.nodes.length,name);
  assert.equal(new Set(workflow.nodes.map(node=>node.id)).size,workflow.nodes.length,name);assert.equal(workflow.nodes.filter(node=>node.type.endsWith('.manualTrigger')).length,1,name);
  for(const node of workflow.nodes){assert.ok(!node.credentials,name);if(node.type.endsWith('.httpRequest')){
   assert.ok(!/11434|8001|8188|\/api\/chat|\/v1\/audio/.test(node.parameters.url),name);
   assert.match(node.parameters.url,/\/(?:jobs|jobs\/)/,name);assert.ok(node.parameters.options.timeout<=15000,name);
  }}
  for(const [source,value] of Object.entries(workflow.connections)){assert.ok(names.has(source),name);for(const edge of value.main.flat())assert.ok(names.has(edge.node),name);}
 }
});

test('three-stage example passes real text and speech output contracts through independently polled queue jobs',()=>{
 const workflow=read('local-text-speech-transcription.json'),nodes=Object.fromEntries(workflow.nodes.map(node=>[node.name,node])),results={};
 const stages=[['Text','text'],['Speech','tts'],['Transcript','asr']];
 for(const [label,kind] of stages){
  const chosen=settings(nodes[label+': Studio settings'],results);assert.equal(chosen.kind,kind);chosen.input=kind==='text'?{...chosen.input,prompt:'A short test sentence.'}:chosen.input;
  results[label+': Studio settings']=chosen;
  const submit=nodes[label+': Queue Studio task'].parameters;
  assert.equal(expression(submit.url,chosen,results),'http://127.0.0.1:8002/jobs');
  const body=expression(submit.jsonBody,chosen,results);assert.equal(body.kind,kind);
  if(kind==='tts')assert.equal(body.input.text,'The exact generated sentence.');
  if(kind==='asr')assert.equal(body.input.input,'C:\\AI\\outputs\\speech\\generated.wav');
  const id=label.toLowerCase()+'-fixture-id';results[label+': Queue Studio task']={id};
  assert.equal(expression(nodes[label+': Read Studio status'].parameters.url,{},results),'http://127.0.0.1:8002/jobs/'+id);
  assert.equal(expression(nodes[label+': Read Studio result'].parameters.url,{},results),'http://127.0.0.1:8002/jobs/'+id+'/result');
  results[label+': Read Studio result']={id,status:'completed',result:kind==='text'?{text:'The exact generated sentence.'}:kind==='tts'?{result:{output:'C:\\AI\\outputs\\speech\\generated.wav'}}:{result:{text:'The exact generated sentence.'}}};
 }
 assert.equal(workflow.connections['Text: Read Studio result'].main[0][0].node,'Speech: Studio settings');
 assert.equal(workflow.connections['Speech: Read Studio result'].main[0][0].node,'Transcript: Studio settings');
 assert.equal(workflow.connections['Transcript: Read Studio result'],undefined);
});

test('each queued stage waits while active and exits on failure, cancellation or interruption',()=>{
 const workflow=read('local-text-speech-transcription.json');
 for(const label of ['Text','Speech','Transcript']){
  const node=workflow.nodes.find(node=>node.name===label+': Stopped or failed?');
  const field=node.parameters.conditions.conditions[0].leftValue;
  for(const status of ['queued','running','cancelling'])assert.equal(expression(field,{status},{}),'no');
  for(const status of ['failed','cancelled','interrupted'])assert.equal(expression(field,{status},{}),'yes');
  const edges=workflow.connections[node.name].main;assert.equal(edges[0][0].node,label+': Report task failure');assert.equal(edges[1][0].node,label+': Wait briefly');
 }
});

test('editable starters have blank prompts and topics and no preset local input files',()=>{
 for(const name of files){const workflow=read(name);for(const node of workflow.nodes.filter(node=>node.type.endsWith('.set'))){
  const source=node.parameters.assignments.assignments.find(item=>item.name==='input').value;
  if(source.startsWith('={{'))continue;const input=JSON.parse(source);if('prompt'in input)assert.equal(input.prompt,'',name);if('topic'in input)assert.equal(input.topic,'',name);
  assert.ok(!('image'in input)&&!('input'in input),name);
 }}
});
