const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');

process.env.TZ='America/New_York';
const source=fs.readFileSync(path.join(__dirname,'../static/app.js'),'utf8');
const grouping=source.slice(source.indexOf('function recordingGroups('),source.indexOf('function renderList('));
const group=vm.runInNewContext(`${grouping}; recordingGroups`);
const plain=items=>JSON.parse(JSON.stringify(group(items)));
const row=(id,device,start,end)=>({id,device,start:Date.parse(start),end:Date.parse(end)});

test('groups by local last-activity day, including overnight connections',()=>{
 const items=[
  row('overnight','Mic','2026-11-26T23:00:00-05:00','2026-11-29T01:00:00Z'),
  row('older','Mic','2026-11-27T10:00:00-05:00','2026-11-27T11:00:00-05:00'),
 ];
 const days=plain(items);
 assert.deepEqual(days.map(d=>d.key),['2026-11-28','2026-11-27']);
 assert.equal(days[0].devices[0][1][0].id,'overnight');
 assert.equal(days.flatMap(d=>d.devices.flatMap(([,rows])=>rows)).length,2);
});

test('devices are alphabetical, recordings newest activity first, ties deterministic',()=>{
 const start='2026-11-28T00:00:00-05:00';
 const items=[
  row('z','Zebra',start,'2026-11-28T05:00:00-05:00'),
  row('older','Alpha',start,'2026-11-28T01:00:00-05:00'),
  row('b','Alpha',start,'2026-11-28T03:00:00-05:00'),
  row('a','Alpha',start,'2026-11-28T03:00:00-05:00'),
 ];
 const original=JSON.stringify(items);
 const day=plain(items)[0];
 assert.deepEqual(day.devices.map(([name])=>name),['Alpha','Zebra']);
 assert.deepEqual(day.devices[0][1].map(r=>r.id),['a','b','older']);
 assert.equal(JSON.stringify(items),original);
});

test('empty lists and recordings without an end time',()=>{
 assert.deepEqual(plain([]),[]);
 const item=row('new','Mic','2026-11-28T01:00:00-05:00','2026-11-28T01:00:00-05:00');
 delete item.end;
 assert.equal(plain([item])[0].key,'2026-11-28');
});

const outcome=vm.runInNewContext(`${source.slice(source.indexOf('function outcomeLine('),source.indexOf('function outcomeDetails('))}; outcomeLine`);

test('sidebar outcome flags a wake that ended without a capture',()=>{
 const base={start_reason:'wake',end_reason:'wake_timeout',captures:0,endpoints:[],transcript:'',missed_request:true};
 assert.equal(outcome(base),'Missed request · woke with no capture');
 assert.equal(outcome({...base,missed_request:false,captures:1,transcript:'Turn on the lamp.'}),'“Turn on the lamp.”');
 assert.equal(outcome({...base,missed_request:false,captures:1}),'1 capture · no transcript');
 assert.equal(outcome({...base,missed_request:false,end_reason:'wake_denied'}),'No capture · wake_denied');
 assert.equal(outcome(undefined),'');
});


function libraryHarness(){
 const elements=new Map(),pending=[];
 const context={URL,location:{href:'https://example.test/voice-debugger/'},history:{replaceState(){}},
  libraryFolder:'negative-samples',generation:0,navigation:0,negativeSamples:[],renders:[],messages:[]};
 context.$=selector=>{if(!elements.has(selector))elements.set(selector,{hidden:false,textContent:'',clears:0,replaceChildren(){this.clears++;}});return elements.get(selector);};
 context.clearSelection=(updateURL=true,navigate=true)=>{context.generation++;if(navigate)context.navigation++;};
 context.api=url=>new Promise(resolve=>pending.push({url,resolve}));
 context.renderNegatives=()=>context.renders.push(context.negativeSamples);
 context.notice=text=>context.messages.push(text);
 vm.createContext(context);
 vm.runInContext(source.slice(source.indexOf('async function showNegatives(){'),source.indexOf('function renderNegatives(){')),context);
 return {context,pending,elements};
}

test('a late collection response cannot replace the current view',async()=>{
 const {context,pending,elements}=libraryHarness();
 const first=context.showNegatives();
 context.libraryFolder='to-review';
 const second=context.showNegatives();
 assert.equal(elements.get('#negative-items').clears,2); // old cards disappear before either request finishes
 pending[1].resolve([{id:'review'}]);await second;
 pending[0].resolve([{id:'negative'}]);await first;
 assert.equal(context.negativeSamples[0].id,'review');
 assert.equal(context.renders.length,1);
});

test('leaving a collection invalidates its pending response',async()=>{
 const {context,pending}=libraryHarness();
 const load=context.showNegatives();
 context.generation++;
 pending[0].resolve([{id:'old'}]);await load;
 assert.equal(context.renders.length,0);
});

for(const method of ['DELETE','POST']){
 test(`${method} completion cannot reopen the library after navigation`,async()=>{
  const {context,pending}=libraryHarness();
  let refreshes=0;context.showNegatives=async()=>{refreshes++;};
  vm.runInContext(source.slice(source.indexOf('async function libraryAction('),source.indexOf('async function showNegatives(')),context);
  const action=context.libraryAction('negative-samples','api/test',method);
  context.navigation++;
  context.$('#negative-library').hidden=true;
  pending[0].resolve({});await action;
  assert.equal(refreshes,0);
 });
 test(`${method} completion refreshes the library while it is still selected`,async()=>{
  const {context,pending}=libraryHarness();
  let refreshes=0;context.showNegatives=async()=>{refreshes++;};
  vm.runInContext(source.slice(source.indexOf('async function libraryAction('),source.indexOf('async function showNegatives(')),context);
  const action=context.libraryAction('negative-samples','api/test',method);
  pending[0].resolve({});await action;
  assert.equal(refreshes,1);
 });
}


test('both concurrent export completions refresh the same collection',async()=>{
 const {context,pending}=libraryHarness();
 context.libraryFolder='to-review';
 vm.runInContext(source.slice(source.indexOf('async function libraryAction('),source.indexOf('async function showNegatives(')),context);
 const first=context.libraryAction('to-review','api/to-review/a/export','POST');
 const second=context.libraryAction('to-review','api/to-review/b/export','POST');
 pending[0].resolve({});
 await new Promise(setImmediate);
 assert.equal(pending[2].url,'api/to-review');
 pending[2].resolve([{id:'a',exported:true},{id:'b',exported:false}]);await first;
 pending[1].resolve({});
 await new Promise(setImmediate);
 assert.equal(pending[3].url,'api/to-review');
 pending[3].resolve([{id:'a',exported:true},{id:'b',exported:true}]);await second;
 assert.equal(context.renders.length,2);
 assert.equal(context.negativeSamples[1].exported,true);
});

test('leaving and returning to the same collection invalidates an older action',async()=>{
 const {context,pending}=libraryHarness();
 vm.runInContext(source.slice(source.indexOf('async function libraryAction('),source.indexOf('async function showNegatives(')),context);
 const action=context.libraryAction('negative-samples','api/test','DELETE');
 const away=context.showLibrary('to-review');
 pending[1].resolve([]);await away;
 const back=context.showLibrary('negative-samples');
 pending[2].resolve([]);await back;
 pending[0].resolve({});await action;
 assert.equal(pending.length,3);
});
