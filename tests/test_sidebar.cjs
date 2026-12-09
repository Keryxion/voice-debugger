const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');

process.env.TZ='America/New_York';
const source=fs.readFileSync(path.join(__dirname,'../static/app.js'),'utf8');
const grouping=source.slice(source.indexOf('function recordingGroups('),source.indexOf('function renderList('));
const group=vm.runInNewContext(`${grouping}; recordingGroups`);
const signInURL=vm.runInNewContext(`${source.slice(source.indexOf('function signInURL('),source.indexOf('function showLogin('))}; signInURL`);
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

test('sign-in returns to this page only when it is served inside the Webapp mount',()=>{
 const id='input-'+'a'.repeat(32);
 assert.equal(signInURL('/ui','/voice-debugger/',''),null);
 assert.equal(signInURL('/ui',`/voice-debugger/recordings/${id}`,''),null);
 assert.equal(signInURL('/ui','/uik/voice-debugger/',''),null);
 assert.equal(signInURL('/ui','/ui/voice-debugger/',''),'/ui/login?next=%2Fvoice-debugger%2F');
 assert.equal(signInURL('/ui',`/ui/voice-debugger/recordings/${id}`,'?a=1&b=2'),`/ui/login?next=%2Fvoice-debugger%2Frecordings%2F${id}%3Fa%3D1%26b%3D2`);
 assert.equal(signInURL('','/voice-debugger/',''),'/login?next=%2Fvoice-debugger%2F');
});
