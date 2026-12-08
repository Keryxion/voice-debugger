const $ = selector => document.querySelector(selector);
const webuiPath = document.body.dataset.webuiPath;
let recordings = [], current = null, generation = 0;
let libraryFolder='negative-samples', navigation=0;
const date = ms => new Date(ms).toLocaleString(undefined, {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'});
let resizeObservers=[];
const seconds = n => `${Math.max(0,n).toFixed(1)}s`;
function node(tag, cls, text) { const el=document.createElement(tag);if(cls)el.className=cls;if(text!==undefined)el.textContent=text;return el; }
async function api(url, options) {
 const res=await fetch(url, options); if(res.status===401){$('#login').hidden=false;$('#negative-library').hidden=true;$('#workspace').hidden=true;$('#empty').hidden=true;throw Error('Sign in to view recordings.');}
 if(!res.ok)throw Error(await res.text());return res.json();
}
function notice(text){$('#notice').textContent=text;}
let refreshing=false,groupDeleting=false;
function recordingURL(id, replace=false){
 const url=new URL(location.href);
 url.pathname=new URL(id?`recordings/${id}`:'./',document.baseURI).pathname;
 url.searchParams.delete('recording');url.searchParams.delete('view');
 if(url.href!==location.href)history[replace?'replaceState':'pushState'](null,'',url);
}
async function openRecordingURL(){
 const view=new URL(location.href).searchParams.get('view');
 if(['negative-samples','to-review'].includes(view)){await showLibrary(view);return;}
 const path=location.pathname.slice(new URL(document.baseURI).pathname.length);
 const id=path.startsWith('recordings/')?path.slice('recordings/'.length):new URL(location.href).searchParams.get('recording');
 if(!id){clearSelection(false);renderList();return;}
 await select(id,false);
 if(current?.id===id)recordingURL(id,true);
}
function clearSelection(updateURL=true, navigate=true){
 if(navigate)++navigation;
 if(updateURL)recordingURL(null,true);
 ++generation;current=null;resizeObservers.forEach(o=>o.disconnect());resizeObservers=[];observer.disconnect();
 document.querySelectorAll('audio').forEach(a=>{a.pause();a.removeAttribute('src');a.load();});
 $('#conversation').replaceChildren();$('#window-audio').replaceChildren();$('#events').textContent='';
 $('#workspace').hidden=true;$('#empty').hidden=false;$('#title').textContent='';
 $('#subtitle').textContent='';
}
async function refresh(quiet=false){
 if(refreshing||groupDeleting)return;refreshing=true;
 try{
  const next=await api('api/recordings');$('#login').hidden=true;
  if(groupDeleting)return;
  if(JSON.stringify(next)!==JSON.stringify(recordings)){recordings=next;renderList();}
  if(current&&!recordings.some(r=>r.id===current.id)){clearSelection();renderList();}
  if(!quiet)notice(recordings.length?'':'No recordings yet. Enable server recording and connect a microphone.');
 }
 catch(e){if(!quiet)notice(e.message);}
 finally{refreshing=false;}
}
function outcomeLine(o){
 if(!o)return '';
 if(o.missed_request)return `Missed request · ${o.start_reason==='wake'?'woke':'heard'} with no capture`;
 if(o.transcript)return `“${o.transcript}”`;
 if(o.captures)return `${o.captures} capture${o.captures===1?'':'s'} · no transcript`;
 return o.end_reason?`No capture · ${o.end_reason}`:'No capture yet';
}
function outcomeDetails(o){
 if(!o)return [];
 const endpoints=o.endpoints.map(e=>`${e.reason||'unknown'}${e.speech_ms!=null?` after ${Math.round(e.speech_ms)} ms speech`:''}`).join(', ');
 return [['Started by',o.start_reason||'Unknown'],['Ended',o.end_reason||'Active'],['Capture',o.captures?`${o.captures} started`:'None'],['Endpoint',endpoints||'None'],['Transcript',o.transcript||'None']];
}
function recordingGroups(items){
 const days=new Map();
 const ordered=[...items].sort((a,b)=>(b.end||b.start)-(a.end||a.start)||b.start-a.start||a.id.localeCompare(b.id));
 for(const r of ordered){
  const d=new Date(r.end||r.start);
  const day=`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')}`;
  if(!days.has(day))days.set(day,{key:day,time:d.getTime(),devices:new Map()});
  const devices=days.get(day).devices;
  if(!devices.has(r.device))devices.set(r.device,[]);
  devices.get(r.device).push(r);
 }
 return [...days.values()].map(day=>({...day,devices:[...day.devices].sort(([a],[b])=>a.localeCompare(b))}));
}
async function deleteGroup(items){
 if(groupDeleting)return;
 groupDeleting=true;renderList();
 try{
  const result=await api('api/recordings/delete',{method:'POST',headers:{'Content-Type':'application/json','X-Requested-With':'XMLHttpRequest'},body:JSON.stringify({ids:items.map(r=>r.id)})});
  const deleted=new Set(result.deleted);
  if(current&&deleted.has(current.id))clearSelection();
  recordings=recordings.filter(r=>!deleted.has(r.id));
  notice(result.failed.length?`${deleted.size} recordings moved to deleted; ${result.failed.length} could not be moved. Try again.`:`${deleted.size} recordings moved to deleted.`);
 }catch(e){notice(e.message);}
 finally{groupDeleting=false;renderList();await refresh(true);}
}
function renderList(){
 const list=$('#sessions'),filter=$('#filter').value.toLowerCase();
 const existing=new Map([...list.querySelectorAll('.session')].map(b=>[b.dataset.id,b]));
 const visible=recordings.filter(r=>`${r.device} ${r.session_id} ${r.id}`.toLowerCase().includes(filter));
 const allDays=new Map(recordingGroups(recordings).map(day=>[day.key,day]));
 const retained=new Set();
 const positions=new Map();
 function place(parent,el){
  const i=positions.get(parent)??(parent===list?0:1);
  if(parent.children[i]!==el)parent.insertBefore(el,parent.children[i]||null);
  positions.set(parent,i+1);
 }
 function group(parent,key,label,cls,items){
  let el=[...parent.children].find(e=>e.dataset.group===key);
  if(!el){
   el=node('details',cls);el.dataset.group=key;el.open=true;
   const summary=node('summary'),text=node('span'),trash=node('button','group-trash','🗑');
   trash.type='button';summary.append(text,trash);el.append(summary);
  }
  const summary=el.firstElementChild,text=summary.firstElementChild,trash=summary.lastElementChild;
  if(text.textContent!==label)text.textContent=label;
  trash.title=`Move all ${items.length} recordings in ${label} to deleted`;
  trash.setAttribute('aria-label',trash.title);trash.disabled=groupDeleting;
  trash.onclick=e=>{e.preventDefault();e.stopPropagation();deleteGroup(items);};
  place(parent,el);retained.add(el);return el;
 }
 for(const day of recordingGroups(visible)){
  const label=new Date(day.time).toLocaleDateString(undefined,{weekday:'short',year:'numeric',month:'short',day:'numeric'});
  const allDay=allDays.get(day.key);
  const dayEl=group(list,day.key,label,'session-day',allDay.devices.flatMap(([,items])=>items));
  for(const [device,items] of day.devices){
   const allItems=allDay.devices.find(([name])=>name===device)[1];
   const deviceEl=group(dayEl,device,`${device} · ${items.length}`,'session-device',allItems);
   for(const r of items){
  let b=existing.get(r.id);
  if(!b){b=node('button','session');b.dataset.id=r.id;b.append(node('strong'),node('small'),node('small'),node('small','outcome'));b.onclick=()=>select(r.id);}
  b.classList.toggle('active',current?.id===r.id);b.classList.toggle('missed',!!r.outcome?.missed_request);
  const texts=[`Last activity ${date(r.end||r.start)}`,`Started ${date(r.start)}`,`${r.turn_count} exchanges · ${seconds((r.end-r.start)/1000)} · ${r.completion_reason||'Active'}`,outcomeLine(r.outcome)];
  texts.forEach((text,j)=>{if(b.children[j].textContent!==text)b.children[j].textContent=text;});
   place(deviceEl,b);retained.add(b);
   }
  }
 }
 for(const el of list.querySelectorAll('details,.session'))if(!retained.has(el))el.remove();
 if(!visible.length)list.replaceChildren(node('p','helper',recordings.length?'No matching recordings.':'No recordings yet.'));
 else for(const el of list.querySelectorAll(':scope > .helper'))el.remove();
}
async function select(id, updateURL=true){
 ++navigation;
 $('#negative-library').hidden=true;
 if(!/^input-[a-f0-9]{32}$/.test(id)){clearSelection(false);notice('Invalid recording link.');return;}
 const gen=++generation;resizeObservers.forEach(o=>o.disconnect());resizeObservers=[];observer.disconnect();document.querySelectorAll('audio').forEach(a=>a.pause());notice('Loading interaction…');
 try{
  const r=await api(`api/recordings/${id}`);if(gen!==generation)return;current=r;if(updateURL)recordingURL(id);renderList();$('#workspace').hidden=false;$('#empty').hidden=true;$('#events').textContent='';$('#window-audio').replaceChildren();
  $('#title').textContent=r.device;$('#subtitle').textContent=`${date(r.start)} · ${r.session_id || r.id}`;
  const info=$('#summary');info.replaceChildren();
  for(const [label,value] of [['Exchanges',r.turns.length],['Microphone',`${r.rate/1000} kHz`],['Reply',`${r.output_rate/1000} kHz`],['Detector',r.detector||'Unknown'],['Recording',r.completion_reason||'Active'],['Duration',seconds((r.end-r.start)/1000)]]){const d=node('div');d.append(node('small','',label),node('strong','',value));info.append(d);}
  renderDiagnostics(r,gen);
  const conversation=$('#conversation');conversation.replaceChildren();
  for(const t of r.turns){
   const userEnd=t.user_end || t.speaking || t.end;
   const userStart=Math.max(t.start,userEnd-120000);
   if(t.user || userEnd>userStart){
    const b=bubble('user',t.user,userEnd,t.id);
    if(t.outcome)b.append(node('p','helper',`Outcome: ${t.outcome} · next action: ${t.next_action}`));
    if(t.activation) b.append(node('p','helper',`${t.activation.kind==='wake_word'||t.activation.kind==='wake'?'Wake word':'Activation'}: ${t.activation.wake_word || t.activation.kind} · ${t.activation.claim_id || ''}`));b.append(node('p','helper','Microphone context before the reply; may include silence or the preceding reply.'));
    b.append(audioPanel(r,'input',userStart,userEnd,'Microphone',gen));conversation.append(b);
   }
   if(t.speaking!==null || t.assistant){
    const start=t.speaking || t.user_end || t.start;const end=Math.max(start+100,t.end);
    const b=bubble('assistant',t.assistant,start,t.id,t.interrupted);
    b.append(audioPanel(r,'output',start-250,end,'Reply audio',gen,t.id));
    const mic=node('details');mic.append(node('summary','','Microphone during this reply · AEC comparison'));
    mic.addEventListener('toggle',()=>{if(mic.open&&!mic.dataset.loaded){mic.dataset.loaded='1';mic.append(audioPanel(r,'input',start-250,t.playback_end || end,'Microphone during reply',gen));}});
    b.append(mic);conversation.append(b);
   }
  }
  if(!r.turns.length){conversation.append(node('p','helper','No reply turn was created. Inspect the activation and capture diagnostics above, or listen to the captured microphone audio.'));}
  notice('');
 }catch(e){if(gen===generation){clearSelection(false);renderList();notice(e.message);}}
}
function renderDiagnostics(r,gen){
 const section=$('#diagnostics');section.replaceChildren();
 if(r.outcome){
  section.append(node('h2','','Outcome'));
  const facts=node('div','summary');for(const [label,value] of outcomeDetails(r.outcome)){const d=node('div');d.append(node('small','',label),node('strong','',value));facts.append(d);}section.append(facts);
  if(r.outcome.missed_request){
   const loud=(r.vad_timeline?.loud_unvoiced||[]).reduce((sum,[a,b])=>sum+b-a,0);
   section.append(node('p','capture-warning',`Likely missed request: the device ${r.outcome.start_reason==='wake'?'woke':'heard the wake word'} but the server never started a capture, and the recording ended ${r.outcome.end_reason}. The user had to repeat the request.${loud?` Silero stayed below its speech threshold through ${seconds(loud)} of audio well above the energy threshold (shaded in the VAD timeline): the detector missed speech that was there.`:''}`));
  }
 }
 if(r.incomplete)section.append(node('p','capture-warning',r.recording_stopped?`Recording stopped: ${r.recording_stopped}. Later server activity may be missing.`:'Incomplete capture: the server log shows activity after this recording stopped. Missing exchanges here do not mean the server rejected the audio.'));
 if(r.elections?.length){
  section.append(node('h2','','Wake arbitration'));
  for(const election of r.elections){
   const box=node('div','inspector');
   box.append(node('p','helper',`${election.source}${election.policy?` · ${election.policy}`:''}${election.window_ms!=null?` · ${election.window_ms} ms window`:''}${election.decided_by?` · Decided by ${election.decided_by}`:''}`));
   if(election.note)box.append(node('p','helper',election.note));
   const scored=election.confidence_bonus_db!=null;
   if(election.policy==='wake_signal')box.append(node('p','helper',scored?`Score = adjusted microphone dBFS + ${election.confidence_bonus_db} × confidence. Equal scores use detection time, then arrival. Missing volume uses confidence only after measured-volume claims.`:'Ranking: confidence, then volume, then detection time, then arrival order.'));
   const table=node('table','claims');
   const head=node('tr');for(const text of ['Device','Confidence','Volume',...(scored?['Level dBFS','Offset dB','Adjusted dBFS','Confidence dB','Score']:[]),'Heard at','Arrival','Decision'])head.append(node('th','',text));table.append(head);
   for(const c of election.claims||[]){const row=node('tr');for(const text of [c.device_name||c['session.id'],c['wake.confidence']?.toFixed(4)??'—',c['wake.volume']?.toFixed(5)??'—',...(scored?['wake.volume_db','wake.volume_offset_db','wake.calibrated_volume_db','wake.confidence_bonus_db','wake.score'].map(key=>c[key]?.toFixed(2)??'—'):[]),c['wake.heard_at']?new Date(c['wake.heard_at']).toLocaleTimeString(undefined,{hour:'2-digit',minute:'2-digit',second:'2-digit',fractionalSecondDigits:3}):'—',c['claim.arrival']??'—',c['claim.outcome']])row.append(node('td','',text));table.append(row);}
   box.append(table);section.append(box);
  }
 }
 if(r.vad?.blocks){section.append(node('p','helper',`VAD: ${r.vad.blocks} blocks · ${r.vad.accepted} onsets accepted · peak speech probability ${r.vad.max_probability.toFixed(3)} · longest speech run ${r.vad.max_speech_ms} ms`));section.append(node('p','helper',Object.entries(r.vad.reasons).map(([reason,count])=>`${reason}: ${count}`).join(' · ')));}
 if(r.vad_timeline?.blocks.length)section.append(vadTimeline(r));
 if(r.activity?.length){
  section.append(node('h2','','Capture and transcription'));
  const list=node('div','inspector');for(const event of r.activity){const line=node('p','helper');line.append(node('strong','',`${date(event.time)} · ${event.stage} · ${event.source}`),node('br'),node('span','',typeof event.detail==='string'?event.detail:JSON.stringify(event.detail)));list.append(line);}section.append(list);
 }
 if(!r.turns.length&&r.activations?.length){
  section.append(node('h2','','Activations without conversation frames'));
  for(const activation of r.activations){const card=node('article','bubble user');card.append(node('strong','',`${activation.claim.wake_word||'Activation'} · ${activation.decision||'No decision recorded'}`),node('p','helper',date(activation.time)));card.append(audioPanel(r,'input',activation.time-500,Math.max(activation.time+100,activation.end),'Captured microphone',gen));section.append(card);}
 }
}

function vadTimeline(r){
 const v=r.vad_timeline,box=node('div','inspector');
 box.append(node('h2','','VAD timeline'));
 const duration=Math.max((r.end-r.start)/1000,...v.blocks.map(b=>b[0]),.1);
 box.append(node('p','helper',v.loud_unvoiced.length?`Loud but not voiced (shaded): ${v.loud_unvoiced.map(([a,b])=>`${seconds(a)}–${seconds(b)}`).join(', ')}. Energy at least 1.5× the threshold outside reply playback while Silero stays below its speech threshold. Click a graph to inspect the microphone there.`:'No loud-but-not-voiced stretches. Click a graph to inspect the microphone there.'));
 const energy=plot(box,'vad-energy','RMS','1'),probability=plot(box,'vad-probability','1.0','0');
 energy.setAttribute('aria-label','Block RMS and energy threshold, log scale');probability.setAttribute('aria-label','Silero speech probability per block');
 const labels=node('div','x-labels');labels.append(node('span','','0s'),node('span','',seconds(duration)));box.append(labels);
 const readout=node('p','helper vad-readout','Hover a graph for block values.');
 const stats=node('div','stats');stats.append(node('span','legend','Block RMS'),node('span','threshold','Energy threshold'),node('span','peak','Silero probability'),node('span','playback','Reply playback'),node('span','loud','Loud but not voiced'),node('span','marker','Events'));
 box.append(stats,readout);
 // Blocks arrive in bursts; a gap longer than this is a pause in VAD diagnostics, not a slope.
 const gap=.5,playback=[];
 for(let i=0;i<v.blocks.length;i++){const b=v.blocks[i],last=playback.at(-1);if(!b[4])continue;if(last&&v.blocks[i-1]?.[4]&&b[0]-last[1]<=gap)last[1]=b[0]+.032;else playback.push([b[0],b[0]+.032]);}
 const x=(t,w)=>Math.max(0,t)/duration*w,logY=(value,h)=>h-Math.log10(Math.max(1,value))/Math.log10(32768)*h;
 function backdrop(canvas){
  const ctx=size(canvas),w=canvas.width,h=canvas.height,ratio=window.devicePixelRatio||1;
  ctx.fillStyle='#10151c';ctx.fillRect(0,0,w,h);
  ctx.fillStyle='rgba(161,173,189,.12)';for(const [a,b] of playback)ctx.fillRect(x(a,w),0,Math.max(1,x(b,w)-x(a,w)),h);
  ctx.fillStyle='rgba(255,111,97,.28)';for(const [a,b] of v.loud_unvoiced)ctx.fillRect(x(a,w),0,Math.max(2,x(b,w)-x(a,w)),h);
  ctx.lineWidth=ratio;ctx.font=`${11*ratio}px sans-serif`;
  v.markers.forEach((m,i)=>{const mx=x(m.time,w);ctx.strokeStyle='#edf1f5';ctx.globalAlpha=.55;ctx.beginPath();ctx.moveTo(mx,0);ctx.lineTo(mx,h);ctx.stroke();ctx.globalAlpha=1;if(canvas===energy){ctx.fillStyle='#edf1f5';ctx.fillText(m.label,Math.min(mx+3*ratio,w-ctx.measureText(m.label).width-2),(12+i%3*13)*ratio);}});
  return {ctx,w,h,ratio};
 }
 function line(ctx,color,points,ratio,dash=[]){ctx.beginPath();ctx.strokeStyle=color;ctx.lineWidth=1.5*ratio;ctx.setLineDash(dash);points.forEach(([px,py,t],i)=>i&&t-points[i-1][2]<=gap?ctx.lineTo(px,py):ctx.moveTo(px,py));ctx.stroke();ctx.setLineDash([]);}
 function draw(){
  let {ctx,w,h,ratio}=backdrop(energy);
  line(ctx,'#77e2c4',v.blocks.map(b=>[x(b[0],w),logY(b[2],h),b[0]]),ratio);
  line(ctx,'#ffcf91',v.blocks.map(b=>[x(b[0],w),logY(b[3],h),b[0]]),ratio,[4*ratio,3*ratio]);
  ({ctx,w,h,ratio}=backdrop(probability));
  ctx.strokeStyle='#27313e';ctx.beginPath();ctx.moveTo(0,h/2);ctx.lineTo(w,h/2);ctx.stroke();
  line(ctx,'#bba5ff',v.blocks.map(b=>[x(b[0],w),h-b[1]*h,b[0]]),ratio);
  ctx.fillStyle='#77e2c4';for(const b of v.blocks)if(b[5])ctx.fillRect(x(b[0],w)-2*ratio,h-b[1]*h-2*ratio,4*ratio,4*ratio);
 }
 for(const c of [energy,probability]){
  c.onmousemove=e=>{const rect=c.getBoundingClientRect(),t=(e.clientX-rect.left)/rect.width*duration;let best=v.blocks[0];for(const b of v.blocks)if(Math.abs(b[0]-t)<Math.abs(best[0]-t))best=b;readout.textContent=`${seconds(best[0])} · RMS ${best[2]} · threshold ${best[3]} · probability ${best[1].toFixed(3)}${best[4]?' · playback':''}${best[5]?' · accepted':''}`;};
  c.onclick=e=>{const rect=c.getBoundingClientRect(),t=(e.clientX-rect.left)/rect.width*duration;$('#window-start').value=Math.max(0,t-1).toFixed(1);$('#window-form').closest('details').open=true;$('#window-form').requestSubmit();$('#window-form').scrollIntoView({block:'nearest'});};
 }
 requestAnimationFrame(draw);const resize=new ResizeObserver(draw);resize.observe(box);resizeObservers.push(resize);
 return box;
}
function bubble(role,text,t,id,interrupted=false){
 const b=node('article',`bubble ${role}`),identity=node('div','identity');identity.append(node('strong','',role==='user'?'Microphone / You':`Assistant${interrupted?' · interrupted':''}`),node('time','',date(t)));b.append(identity);if(text)b.append(node('div','text',text));b.title=`Turn ${id}`;return b;
}
const observer=new IntersectionObserver(entries=>{for(const e of entries)if(e.isIntersecting){observer.unobserve(e.target);e.target.load();}},{rootMargin:'150px'});
function audioPanel(r,direction,start,end,label,gen,turnId=null){
 const panel=node('div','audio-panel');const head=node('div','audio-heading');head.append(node('strong','',label),node('span','',`${seconds((start-r.start)/1000)} – ${seconds((Math.min(end,start+120000)-r.start)/1000)} from start`));panel.append(head);
 const status=node('p','helper','Loading audio analysis…');panel.append(status);
 let loaded=false;
 panel.load=async()=>{
  if(loaded||gen!==generation)return;loaded=true;
  const params=new URLSearchParams({direction,start:String(start),end:String(end)});if(turnId)params.set('turn_id',turnId);const url=`api/recordings/${r.id}/audio?${params}`;
  try{
   const data=await api(`${url}&view=analysis`);if(gen!==generation)return;status.remove();
   const gap=direction==='input'&&data.window!=null?data.window-data.duration:0;
   if(!data.duration){panel.append(node('p','helper',direction==='input'&&data.window?`The device sent no microphone audio in this ${seconds(data.window)} window. A half-duplex device sends nothing while it speaks.`:'No audio was captured in this window.'));return;}
   if(gap>1&&data.duration<data.window*.8)panel.append(node('p','capture-warning',`The device sent only ${seconds(data.duration)} of microphone audio in this ${seconds(data.window)} window; the other ${seconds(gap)} were not sent. A half-duplex device sends nothing while it speaks, so there is no microphone audio to compare with the reply. What is shown is the audio that did arrive, joined together.`));
   const player=document.createElement('audio');player.controls=true;player.preload='none';player.src=url;player.setAttribute('aria-label',`${label} playback`);panel.append(player);
   const level=plot(panel,'levels','0 dB','−100'),spec=plot(panel,'spectrogram',`${(data.rate/2000).toFixed(0)} kHz`,'0 Hz');
   const labels=node('div','x-labels');labels.append(node('span','','0s'),node('span','',seconds(data.duration)));panel.append(labels);
   const stats=node('div','stats');stats.append(node('span','legend',`RMS ${data.rms_db} dBFS`),node('span','peak',`Peak ${data.peak_db} dBFS`),node('span','',`Clipped ${data.clipped_percent}%`),node('span','',`${seconds(data.duration)} PCM`));panel.append(stats);
   function draw(){
    drawLevels(level,data);drawSpectrogram(spec,data);
    for(const c of [level,spec]){const ctx=c.getContext('2d', {willReadFrequently:true});c.base=ctx.getImageData(0,0,c.width,c.height);}
    cursor();
   }
   function cursor(){for(const c of [level,spec]){if(!c.base)continue;const ctx=c.getContext('2d', {willReadFrequently:true});ctx.putImageData(c.base,0,0);ctx.fillStyle='#fff';ctx.fillRect(player.currentTime/data.duration*c.width,0,2,c.height);}}
   for(const c of [level,spec])c.onclick=e=>{player.currentTime=(e.clientX-c.getBoundingClientRect().left)/c.getBoundingClientRect().width*data.duration;cursor();};
   player.ontimeupdate=cursor;player.onplay=()=>{document.querySelectorAll('audio').forEach(a=>{if(a!==player)a.pause();});};
   requestAnimationFrame(draw);const resize=new ResizeObserver(draw);resize.observe(panel);resizeObservers.push(resize);
  }catch(e){status.textContent=e.message;}
 };
 observer.observe(panel);return panel;
}
function plot(panel,cls,top,bottom){const wrap=node('div',`plot-wrap ${cls}`),canvas=node('canvas');canvas.setAttribute('aria-label',cls==='levels'?'RMS and peak level graph; click to seek':'Spectrogram; click to seek');wrap.append(node('span','y-label',top),node('span','y-label bottom',bottom),canvas);panel.append(wrap);return canvas;}
function size(canvas){const ratio=window.devicePixelRatio||1;canvas.width=Math.max(1,Math.round(canvas.clientWidth*ratio));canvas.height=Math.max(1,Math.round(canvas.clientHeight*ratio));return canvas.getContext('2d', {willReadFrequently:true});}
function drawLevels(canvas,data){const ctx=size(canvas),w=canvas.width,h=canvas.height;ctx.fillStyle='#10151c';ctx.fillRect(0,0,w,h);ctx.strokeStyle='#27313e';ctx.lineWidth=1;for(let d=0;d<=100;d+=20){ctx.beginPath();ctx.moveTo(0,d/100*h);ctx.lineTo(w,d/100*h);ctx.stroke();}for(const [index,color] of [[2,'#bba5ff'],[1,'#77e2c4']]){ctx.beginPath();ctx.strokeStyle=color;ctx.lineWidth=1.5*(window.devicePixelRatio||1);data.levels.forEach((p,i)=>{const x=p[0]/data.duration*w,y=Math.min(100,-p[index])/100*h;i?ctx.lineTo(x,y):ctx.moveTo(x,y);});ctx.stroke();}}
function drawSpectrogram(canvas,data){const ctx=size(canvas),cols=data.spectrum.length,bins=data.fft_size/2+1;const tmp=document.createElement('canvas');tmp.width=cols;tmp.height=bins;const t=tmp.getContext('2d'),img=t.createImageData(cols,bins);for(let x=0;x<cols;x++)for(let b=0;b<bins;b++){const v=data.spectrum[x][b]/255,i=((bins-1-b)*cols+x)*4;img.data[i]=Math.round(12+Math.max(0,v-.4)*390);img.data[i+1]=Math.round(17+v*v*215);img.data[i+2]=Math.round(30+Math.sin(v*Math.PI)*150);img.data[i+3]=255;}t.putImageData(img,0,0);ctx.drawImage(tmp,0,0,canvas.width,canvas.height);}
$('#refresh').onclick=()=>refresh();$('#filter').oninput=renderList;$('#check-login').onclick=async()=>{await refresh();await openRecordingURL();};
$('#delete-recording').onclick=async()=>{
 if(!current)return;
 const target=current;
 const button=$('#delete-recording');button.disabled=true;
 try{
  await api(`api/recordings/${target.id}`,{method:'DELETE',headers:{'X-Requested-With':'XMLHttpRequest'}});
  if(current?.id===target.id)clearSelection();
  recordings=recordings.filter(r=>r.id!==target.id);renderList();notice('Recording deleted.');
  await refresh(true);
 }catch(e){notice(e.message);}finally{button.disabled=false;}
};
async function liveUpdates(){
 if(!document.hidden)await refresh(true);
 setTimeout(liveUpdates,2000);
}
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh(true);});
setTimeout(liveUpdates,2000);
$('#login-form').onsubmit=async e=>{e.preventDefault();const form=e.target;const button=form.querySelector('button');button.disabled=true;$('#login-error').textContent='';try{const res=await fetch(`${webuiPath}/api/auth/login`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:form.password.value})});if(!res.ok)throw Error(res.status===429?'Too many attempts. Try again in a minute.':'Invalid WebUI password.');form.reset();await refresh();await openRecordingURL();}catch(err){$('#login-error').textContent=err.message;}finally{button.disabled=false;}};
$('#window-form').onsubmit=e=>{e.preventDefault();if(!current)return;const start=current.start+Number($('#window-start').value)*1000,end=start+Math.min(120,Number($('#window-length').value))*1000;$('#window-audio').replaceChildren(audioPanel(current,'input',start,end,'Microphone inspection',generation));};
$('#load-events').onclick=async()=>{if(!current)return;try{$('#events').textContent=(await api(`api/recordings/${current.id}/events`)).map(e=>JSON.stringify(e)).join('\n');}catch(e){notice(e.message);}};
window.addEventListener('popstate',openRecordingURL);
refresh().then(openRecordingURL);

let negativeSamples=[];
async function libraryAction(folder,url,method){
 const requestNavigation=navigation;
 await api(url,{method,headers:{'X-Requested-With':'XMLHttpRequest'}});
 if(requestNavigation===navigation&&folder===libraryFolder&&!$('#negative-library').hidden)await showNegatives();
}
async function showNegatives(){
 clearSelection(true,false);
 const folder=libraryFolder,requestGeneration=generation;
 negativeSamples=[];$('#negative-items').replaceChildren();
 const url=new URL(location.href);url.searchParams.set('view',folder);history.replaceState(null,'',url);$('#empty').hidden=true;$('#negative-library').hidden=false;
 $('#title').textContent=folder==='to-review'?'To review':'Negative training samples';
 $('#library-heading').textContent=folder==='to-review'?'Conversations flagged for review':'Reported false wakes';
 try{
  const rows=await api(`api/${folder}`);
  if(requestGeneration!==generation||folder!==libraryFolder||$('#negative-library').hidden)return;
  negativeSamples=rows;renderNegatives();notice('');
 }catch(e){if(requestGeneration===generation&&folder===libraryFolder)notice(e.message);}
}

async function showLibrary(folder){
 ++navigation;libraryFolder=folder;await showNegatives();
}
function renderNegatives(){
 const list=$('#negative-items');list.replaceChildren();
 const query=$('#negative-filter').value.toLowerCase();
 const visible=negativeSamples.filter(s=>`${s.device_name||''} ${s.wake_word||''} ${s.reason||''} ${s.id}`.toLowerCase().includes(query));
 list.append(node('p','helper',`${visible.length} of ${negativeSamples.length} reports`));
 for(const s of visible){
  const card=node('article','negative-sample');
  card.append(node('h3','',`${s.device_name||'Unnamed device'}${s.wake_word?' · '+s.wake_word:''}`));
  card.append(node('p','',`Captured ${date(s.captured_unix_ms||s.reported_unix_ms)} · Reported ${date(s.reported_unix_ms)}`));
  card.append(node('p','',s.reason||'No reason provided'));
  if(s.transcript)card.append(node('blockquote','',s.transcript));
  if(libraryFolder==='negative-samples'&&s.preserved){
   const folder='negative-samples';
   for(const filename of ['microphone.wav',...(s.files||[])]){
    const label=filename==='microphone.wav'?'Wake microphone':'Assistant reply';
    const player=node('audio');player.controls=true;player.preload='none';player.src=`api/${folder}/${s.id}/${filename}`;
    player.onplay=()=>document.querySelectorAll('audio').forEach(a=>{if(a!==player)a.pause();});
    card.append(node('p','',label),player);
    const link=node('a','sample-download','Download WAV');link.href=player.src;link.download=`${s.id}-${filename}`;card.append(link);
   }
   const metadata=node('a','sample-download','Download report');metadata.href=`api/${folder}/${s.id}/report.json`;metadata.download=`${s.id}.json`;card.append(metadata);
   const remove=node('button','danger','Delete negative sample');
   remove.onclick=async()=>{try{await libraryAction(folder,`api/${folder}/${s.id}`,'DELETE');}catch(e){notice(e.message);}};
   card.append(remove);list.append(card);continue;
  }

  card.append(node('p','helper',`${s.turn_count} eligible turns · ${s.available?'Source recording available':'Source unavailable or report turn excluded'}`));
  for(const t of s.available?(s.turns||[]):[]){
   const details=node('details');details.append(node('summary','',`${date(t.start_ms)} · ${t.transcript||'No transcript'}`));
   const sources=t.recordings||[t.recording];
   for(const [direction,label,start,end,stem] of [['input','Microphone',t.start_ms,t.user_end_ms,t.recording],...sources.map((stem,i)=>['output',sources.length>1?`Reply part ${i+1}`:'Reply',t.user_end_ms,t.end_ms,stem])]){
    const player=node('audio');player.controls=true;player.preload='none';
    const params=new URLSearchParams({direction,start,end});if(direction==='output')params.set('turn_id',t.turn_id);
    player.src=`api/recordings/${stem}/audio?${params}`;
    player.onplay=()=>document.querySelectorAll('audio').forEach(a=>{if(a!==player)a.pause();});
    details.append(node('p','',label),player);
   }
   card.append(details);
  }
  const folder=libraryFolder;
  if(folder==='negative-samples'){card.append(node('p','helper','No saved negative capture: the target was unavailable or was the reporting turn.'));list.append(card);continue;}
  const exportButton=node('button','',s.exported?'Export again':'Export audio');exportButton.disabled=!s.available;
  exportButton.onclick=async()=>{exportButton.disabled=true;try{await libraryAction(folder,`api/${folder}/${s.id}/export`,'POST');}catch(e){notice(e.message);exportButton.disabled=false;}};
  card.append(exportButton);
  if(s.exported){const link=node('a','sample-download','Download ZIP');link.href=`api/${folder}/${s.id}/download`;link.download=`${s.id}.zip`;card.append(link);}
  const remove=node('button','danger','Delete export');remove.disabled=!s.exported;
  remove.onclick=async()=>{try{await libraryAction(folder,`api/${folder}/${s.id}`,'DELETE');}catch(e){notice(e.message);}};
  card.append(remove);list.append(card);
 }
}
$('#show-negatives').onclick=()=>showLibrary('negative-samples');
$('#show-review').onclick=()=>showLibrary('to-review');
$('#refresh-negatives').onclick=showNegatives;
$('#negative-filter').oninput=renderNegatives;
