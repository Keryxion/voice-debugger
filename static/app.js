const $ = selector => document.querySelector(selector);
let recordings = [], current = null, generation = 0;
const date = ms => new Date(ms).toLocaleString(undefined, {month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'});
let resizeObservers=[];
const seconds = n => `${Math.max(0,n).toFixed(1)}s`;
function node(tag, cls, text) { const el=document.createElement(tag);if(cls)el.className=cls;if(text!==undefined)el.textContent=text;return el; }
async function api(url) {
 const res=await fetch(url); if(res.status===401){$('#login').hidden=false;$('#workspace').hidden=true;$('#empty').hidden=true;throw Error('Sign in to view recordings.');}
 if(!res.ok)throw Error(await res.text());return res.json();
}
function notice(text){$('#notice').textContent=text;}
async function refresh(){
 try{recordings=await api('api/recordings');$('#login').hidden=true;renderList();notice(recordings.length?'':'No recordings yet. Enable server recording on the Hermes machine and connect a microphone.');}
 catch(e){notice(e.message);}
}
function renderList(){
 const list=$('#sessions');list.replaceChildren();const filter=$('#filter').value.toLowerCase();
 for(const r of recordings.filter(r=>`${r.device} ${r.session_id} ${r.id}`.toLowerCase().includes(filter))){
  const b=node('button',`session${current?.id===r.id?' active':''}`);b.append(node('strong','',r.device),node('small','',date(r.start)),node('small','',`${r.turn_count} exchanges · ${seconds((r.end-r.start)/1000)}`));b.onclick=()=>select(r.id);list.append(b);
 }
}
async function select(id){
 const gen=++generation;resizeObservers.forEach(o=>o.disconnect());resizeObservers=[];observer.disconnect();document.querySelectorAll('audio').forEach(a=>a.pause());notice('Loading interaction…');
 try{
  const r=await api(`api/recordings/${id}`);if(gen!==generation)return;current=r;renderList();$('#workspace').hidden=false;$('#empty').hidden=true;$('#events').textContent='';$('#window-audio').replaceChildren();
  $('#title').textContent=r.device;$('#subtitle').textContent=`${date(r.start)} · ${r.session_id || r.id}`;
  const info=$('#summary');info.replaceChildren();
  for(const [label,value] of [['Exchanges',r.turns.length],['Microphone',`${r.rate/1000} kHz`],['Reply',`${r.output_rate/1000} kHz`],['Detector',r.vad||'Unknown'],['Duration',seconds((r.end-r.start)/1000)]]){const d=node('div');d.append(node('small','',label),node('strong','',value));info.append(d);}
  const conversation=$('#conversation');conversation.replaceChildren();
  for(const t of r.turns){
   const userEnd=t.user_end || t.speaking || t.end;
   const userStart=Math.max(t.start,userEnd-120000);
   if(t.user || userEnd>userStart){
    const b=bubble('user',t.user|| (r.transcripts_requested===false?'Device did not request transcripts':'No transcript recorded'),userEnd,t.id);
    if(t.activation) b.append(node('p','helper',`${t.activation.kind==='wake_word'||t.activation.kind==='wake'?'Wake word':'Activation'}: ${t.activation.wake_word || t.activation.kind} · ${t.activation.claim_id || ''}`));b.append(node('p','helper','Microphone context before the reply; may include silence or the preceding reply.'));
    b.append(audioPanel(r,'input',userStart,userEnd,'Microphone',gen));conversation.append(b);
   }
   if(t.speaking!==null || t.assistant){
    const start=t.speaking || t.user_end || t.start;const end=Math.max(start+100,t.end);
    const b=bubble('assistant',t.assistant||(r.transcripts_requested===false?'Device did not request transcripts':'No transcript recorded'),start,t.id,t.interrupted);
    b.append(audioPanel(r,'output',start-250,end,'Reply audio',gen));
    const mic=node('details');mic.append(node('summary','','Microphone during this reply · AEC comparison'));
    mic.addEventListener('toggle',()=>{if(mic.open&&!mic.dataset.loaded){mic.dataset.loaded='1';mic.append(audioPanel(r,'input',start-250,t.playback_end || end,'Microphone during reply',gen));}});
    b.append(mic);conversation.append(b);
   }
  }
  if(!r.turns.length){conversation.append(node('p','helper','No conversation turns have been recorded in this connection yet. Use the microphone window above to inspect any captured audio.'));}
  notice('');
 }catch(e){notice(e.message);}
}
function bubble(role,text,t,id,interrupted=false){
 const b=node('article',`bubble ${role}`),identity=node('div','identity');identity.append(node('strong','',role==='user'?'Microphone / You':`Arya${interrupted?' · interrupted':''}`),node('time','',date(t)));b.append(identity,node('div',`text${text==='No transcript recorded'?' no-text':''}`,text));b.title=`Turn ${id}`;return b;
}
const observer=new IntersectionObserver(entries=>{for(const e of entries)if(e.isIntersecting){observer.unobserve(e.target);e.target.load();}},{rootMargin:'150px'});
function audioPanel(r,direction,start,end,label,gen){
 const panel=node('div','audio-panel');const head=node('div','audio-heading');head.append(node('strong','',label),node('span','',`${seconds((start-r.start)/1000)} – ${seconds((Math.min(end,start+120000)-r.start)/1000)} from start`));panel.append(head);
 const status=node('p','helper','Loading audio analysis…');panel.append(status);
 let loaded=false;
 panel.load=async()=>{
  if(loaded||gen!==generation)return;loaded=true;
  const params=new URLSearchParams({direction,start:String(start),end:String(end)}),url=`api/recordings/${r.id}/audio?${params}`;
  try{
   const data=await api(`${url}&view=analysis`);if(gen!==generation)return;status.remove();
   if(!data.duration){panel.append(node('p','helper','No audio was captured in this window.'));return;}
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
$('#refresh').onclick=refresh;$('#filter').oninput=renderList;$('#check-login').onclick=refresh;
$('#login-form').onsubmit=async e=>{e.preventDefault();const form=e.target;const button=form.querySelector('button');button.disabled=true;$('#login-error').textContent='';try{const res=await fetch('/ui/api/auth/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({password:form.password.value})});if(!res.ok)throw Error(res.status===429?'Too many attempts. Try again in a minute.':'Invalid WebUI password.');form.reset();await refresh();}catch(err){$('#login-error').textContent=err.message;}finally{button.disabled=false;}};
$('#window-form').onsubmit=e=>{e.preventDefault();if(!current)return;const start=current.start+Number($('#window-start').value)*1000,end=start+Math.min(120,Number($('#window-length').value))*1000;$('#window-audio').replaceChildren(audioPanel(current,'input',start,end,'Microphone inspection',generation));};
$('#load-events').onclick=async()=>{if(!current)return;try{$('#events').textContent=(await api(`api/recordings/${current.id}/events`)).map(e=>JSON.stringify(e)).join('\n');}catch(e){notice(e.message);}};
refresh();
