const {test}=require('node:test');
const assert=require('node:assert/strict');
const {read,executedInPeriod,createJobList}=require('../control-panel/dashboard-data.js');

const calendar={today:63,yesterday:11,active:4,period:'today',matching:63,offset:0,limit:40,has_more:true,
  today_start:'2026-10-24T00:00:00+08:00',tomorrow_start:'2026-10-25T00:00:00+08:00',yesterday_start:'2026-10-23T00:00:00+08:00'};
const task=(id,started,status='completed')=>({id,kind:'text',status,created:'2026-10-01T12:00:00+08:00',started,input:{prompt:id}});

test('calendar read preserves legacy path and sends bounded explicit period pages',async()=>{
  const paths=[];const request=async path=>{paths.push(path);return {jobs:[],calendar}};
  await read(request);assert.ok(paths.includes('/jobs'));paths.length=0;
  const result=await read(request,{period:'yesterday',offset:40});
  assert.ok(paths.includes('/jobs?period=yesterday&offset=40'));
  assert.equal(result.jobs.calendar.today,63);
});

test('invalid period/page cannot become an arbitrary queue request',async()=>{
  let called=false;const request=async()=>{called=true};
  for(const options of [{period:'week'},{period:'today',offset:-1},{period:'today',offset:1.5},{period:'today',offset:1000001},{period:'all',offset:40}])await assert.rejects(read(request,options),/Invalid queue/);
  assert.equal(called,false);
});

test('execution-day membership uses server-local start boundaries and ignores creation date',()=>{
  assert.equal(executedInPeriod(task('a','2026-10-23T16:00:00Z'),'today',calendar),true);
  assert.equal(executedInPeriod(task('b','2026-10-23T23:59:59.999999+08:00'),'today',calendar),false);
  assert.equal(executedInPeriod(task('b','2026-10-23T23:59:59.999999+08:00'),'yesterday',calendar),true);
  assert.equal(executedInPeriod(task('c','2026-10-25T00:00:00+08:00'),'today',calendar),false);
  for(const started of [null,undefined,'','bad-date'])assert.equal(executedInPeriod(task('d',started),'today',calendar),false);
});

test('calendar fall-back uses local calendar days, not a rolling 24-hour range',()=>{
  const now=new Date(2026,9,24,12);
  const before=new Date(2026,9,23,23,59).toISOString(),start=new Date(2026,9,24,0).toISOString();
  assert.equal(executedInPeriod(task('a',before),'yesterday',null,now),true);
  assert.equal(executedInPeriod(task('b',start),'today',null,now),true);
});

// Plain object event/DOM fixture only. No browser or real media is controlled.
class Node{
  constructor(document,tag){this.ownerDocument=document;this.tagName=tag.toUpperCase();this.children=[];this.parentNode=null;this.dataset={};this._text='';this.paused=true;this.currentTime=0;this.ended=false;this.srcAssignments=0}
  get firstChild(){return this.children[0]||null}
  get nextSibling(){const nodes=this.parentNode?.children||[];return nodes[nodes.indexOf(this)+1]||null}
  get textContent(){return this._text}
  set textContent(value){this.replaceChildren();this._text=String(value)}
  set src(value){this._src=value;this.srcAssignments++}
  get src(){return this._src}
  append(...nodes){for(const node of nodes)this.insertBefore(node,null)}
  insertBefore(node,anchor){if(node.parentNode)node.remove();const index=anchor?this.children.indexOf(anchor):this.children.length;assert.ok(index>=0);this.children.splice(index,0,node);node.parentNode=this;return node}
  remove(){if(!this.parentNode)return;const nodes=this.parentNode.children;nodes.splice(nodes.indexOf(this),1);this.parentNode=null}
  replaceChildren(...nodes){for(const child of [...this.children])child.remove();this.append(...nodes)}
}
function nodes(node,tag){return node.children.flatMap(child=>[...(child.tagName===tag?[child]:[]),...nodes(child,tag)])}
function fixture(){const document={createElement:tag=>new Node(document,tag)};const container=document.createElement('div');let stats;const view=createJobList(container,{onChange:value=>{stats=value}});return {container,view,stats:()=>stats}}

test('today header counts come from all history while display/filter remains the bounded page',()=>{
  const {container,view,stats}=fixture();
  view.update([task('one','2026-10-24T11:00:00+08:00'),task('old','2026-10-23T11:00:00+08:00'),task('queue',null,'queued')],calendar);
  assert.equal(stats().today,63);assert.equal(stats().allActive,4);assert.equal(stats().total,3);
  view.setFilter({status:'today'});assert.equal(stats().visible,1);
  view.setFilter({status:'yesterday'});assert.equal(stats().visible,1);
  view.setFilter({status:'active'});assert.equal(stats().visible,1);
  assert.equal(nodes(container,'DETAILS').length,3);
});

test('date page changes retain the same playing media node and show outside-filter indicator',()=>{
  const {container,view,stats}=fixture();const original=task('music','2026-10-24T11:00:00+08:00');
  original.result={artifacts:[{extension:'flac',url:'/files/artifacts/test',sha256:'verified'}]};
  view.update([original],calendar);const media=nodes(container,'AUDIO')[0];media.paused=false;media.currentTime=8;
  view.setFilter({status:'yesterday'});view.update([task('older','2026-10-23T11:00:00+08:00')],{...calendar,period:'yesterday'});
  assert.equal(nodes(container,'AUDIO')[0],media);assert.equal(media.currentTime,8);assert.equal(media.srcAssignments,1);
  assert.equal(stats().playingOutsideFilter,1);assert.equal(stats().visible,2);
});
