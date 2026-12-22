'use strict';
const $ = id => document.getElementById(id);
let state = null, checking = false, audioContext = null, mixing = false, mixUrl = null;
const liveSources = new Set();
const cards = [...document.querySelectorAll('.voice-card')].map(element => ({
  element, name: element.dataset.card.toUpperCase(), busy: false, job: null,
  field(name) { return this.element.querySelector('[data-field="' + name + '"]'); }
}));
const samples = {
  alert: 'Увага! Вхідні двері відчинені. Температура на кухні двадцять один градус.',
  dialogue: 'Невже ти справді повернувся? Я чекала на тебе весь вечір. Так, нарешті я вдома!',
  narration: 'За вікном кружляв сніг, а в старому будинку потріскували дрова в каміні. Олена усміхнулася й тихо поставила на стіл дві чашки гарячого чаю. Сідай біля вогню. Розкажи мені все по порядку.'
};
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
const seconds = value => Number.isFinite(value) ? value.toFixed(2) + ' s' : '—';
const remote = engine => engine.startsWith('piper-rknn-');
const streamEngine = engine => engine === 'liltts-gpu' || remote(engine);
function notice(message) { $('notice').textContent = message; $('notice').hidden = !message; }
async function request(path, body) {
  const options = body === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json','X-TTS-Admin':'1'},body:JSON.stringify(body)};
  const response = await fetch(path, options);
  if (!response.ok) {
    let message = 'Request failed (' + response.status + ')';
    try { message = (await response.json()).error || message; } catch {}
    throw new Error(message);
  }
  return response;
}
async function api(path, body) { return (await request(path, body)).json(); }
function options(select, values, desired) {
  const previous = desired ?? select.value;
  select.replaceChildren(...values.map(value => {
    const option = document.createElement('option');
    option.value = typeof value === 'string' ? value : value.id;
    option.textContent = typeof value === 'string' ? value : value.label;
    return option;
  }));
  if ([...select.options].some(option => option.value === previous)) select.value = previous;
}
function configure(card, initial = false) {
  options(card.field('engine'),state.engines.map(e=>({id:e.id,label:e.name+' · '+e.backend})),
    initial ? (card.name==='A'?'liltts-gpu':state.cm5_configured?'piper-rknn-medium':'liltts-cpu') : undefined);
  selectEngine(card);
  options(card.field('speed'),state.speeds.map(speed=>({id:String(speed),label:speed.toFixed(1)+'×'})),'1');
}
function selectEngine(card) {
  const engine=state.engines.find(e=>e.id===card.field('engine').value);
  if(!engine) return;
  options(card.field('voice'),engine.voices);
  options(card.field('style'),engine.styles);
  if(card.name==='B' && engine.id==='piper-rknn-medium' && engine.voices.includes('mykyta')) card.field('voice').value='mykyta';
  card.field('backend').textContent=engine.backend.includes('NPU')?'Orange Pi · '+engine.language:'Jetson Nano · '+engine.backend+' · '+engine.language;
}
function setStatus(card, label, message, warn=false) {
  card.field('state').textContent=label;
  card.field('state').classList.toggle('warn',warn);
  card.field('message').textContent=message;
}
function controls() {
  $('compare').disabled=!state || cards.some(card=>card.busy);
  $('format').disabled=cards.some(card=>card.busy);
  for (const card of cards) {
    card.field('render').disabled=!state||card.busy;
    card.field('cancel').disabled=!card.busy||!card.job;
    for (const field of ['engine','voice','style','speed']) card.field(field).disabled=card.busy;
  }
}
function renderNodes() {
  const first=$('connection');first.textContent=state.worker_ready?'Coordinator online':'Worker warming up';
  first.classList.toggle('warn',!state.worker_ready);
  const paused=state.node_paused||{};
  const cm5=state.cm5||{}, hardware=state.hardware||{}, remoteHardware=cm5.hardware||{};
  for (const name of ['jetson','cm5']) {
    const isRemote=name==='cm5';
    const jobs=state.jobs.filter(job=>remote(job.prefs.engine)===isRemote);
    const running=jobs.filter(job=>job.state==='running').length;
    const queued=jobs.filter(job=>job.state==='queued').length;
    const ready=isRemote?state.cm5_online:state.worker_ready;
    const label=isRemote&&!state.cm5_configured?'Not configured':!ready?'Offline':state.paused?'Queue paused':paused[name]?'Paused':running?'Rendering':'Ready';
    $(name+'-status').textContent=label;$(name+'-status').classList.toggle('warn',!ready||paused[name]||state.paused);
    $(name+'-queue').textContent=queued+' waiting · '+running+' active';
    const button=$(name+'-pause');
    button.textContent=paused[name]?'Resume node':'Pause node';
    button.disabled=isRemote&&!state.cm5_configured;
  }
  $('jetson-load').textContent=hardware.gpu_percent==null?'—':Math.round(hardware.gpu_percent)+'%';
  $('jetson-bar').value=hardware.gpu_percent||0;
  $('jetson-temp').textContent=hardware.cpu_temp_c==null?'—':hardware.cpu_temp_c.toFixed(1)+'°C';
  $('jetson-ram').textContent=hardware.ram_total_mib?Math.round(hardware.ram_used_mib)+' MB':'—';
  const loads=remoteHardware.npu_percent||[];
  $('cm5-load').textContent=loads.length?loads.join(' / ')+'%':'—';
  $('cm5-bar').value=loads.length?Math.max(...loads):0;
  const temp=remoteHardware.temperatures_c?.['npu-thermal'];
  $('cm5-temp').textContent=temp==null?'—':temp.toFixed(1)+'°C';
  $('cm5-ram').textContent=remoteHardware.ram_total_mib?remoteHardware.ram_used_mib+' MB':'—';
  $('mix-render').disabled=mixing||!state.cm5_online||!cm5.mix_demo;
  if(!mixing&&!mixUrl)$('mix-status').textContent=cm5.mix_demo?'Reference mixer ready':'Reference mixer unavailable';
}
function progress(card,job) {
  const fraction=job.work_total>0?job.work_completed/job.work_total:job.total>0?job.completed/job.total:0;
  card.field('progress').value=job.state==='completed'?100:Math.min(99,100*fraction);
  if(job.state==='queued')setStatus(card,'Queued','Waiting for '+(remote(job.prefs.engine)?'Orange Pi':'Jetson Nano')+' execution.');
  else if(job.state==='running')setStatus(card,'Rendering',Math.round(100*fraction)+'% · '+(job.rendered_seconds||0).toFixed(1)+' s generated');
}
async function refresh() {
  if(checking)return;
  checking=true;
  try {
    const initial=!state;state=await api('/api/state');
    if(initial){cards.forEach(card=>configure(card,true));$('text').maxLength=state.limits.max_chars*2;}
    renderNodes();
    cards.forEach(card=>{
      if(card.busy&&card.job){
        const job=state.jobs.find(job=>job.id===card.job);
        if(job)progress(card,job);
      }
    });
    controls();
  } catch(error){notice(error.message);$('connection').textContent='Connection unavailable';}
  finally{checking=false;}
}
function stopPlayback() {
  for (const source of liveSources) { try{source.stop();}catch{} }
  liveSources.clear();
}
async function playContext() {
  stopPlayback();
  audioContext=audioContext||new AudioContext();
  await audioContext.resume();
  return {context:audioContext,next:audioContext.currentTime+0.03,carry:null};
}
function schedule(player, bytes, rate) {
  if(!player)return;
  if(player.carry!==null){const joined=new Uint8Array(bytes.length+1);joined[0]=player.carry;joined.set(bytes,1);bytes=joined;player.carry=null;}
  if(bytes.length%2){player.carry=bytes[bytes.length-1];bytes=bytes.subarray(0,bytes.length-1);}
  if(!bytes.length)return;
  const view=new DataView(bytes.buffer,bytes.byteOffset,bytes.byteLength);
  const buffer=player.context.createBuffer(1,bytes.length/2,rate);
  const pcm=buffer.getChannelData(0);
  for(let i=0;i<pcm.length;i++)pcm[i]=view.getInt16(i*2,true)/32768;
  const source=player.context.createBufferSource();source.buffer=buffer;source.connect(player.context.destination);
  liveSources.add(source);source.onended=()=>liveSources.delete(source);
  player.next=Math.max(player.next,player.context.currentTime+0.025);source.start(player.next);player.next+=buffer.duration;
}
async function findJob(id) {
  const current=await api('/api/state');
  const job=current.jobs.find(item=>item.id===id);
  if(!job)throw new Error('Job state unavailable');
  return job;
}
async function awaitJob(card) {
  while(true){
    const job=await findJob(card.job);
    if(job.state==='completed')return job;
    if(['failed','cancelled'].includes(job.state))throw new Error(job.error||'Job '+job.state);
    progress(card,job);await sleep(350);
  }
}
function resetResult(card) {
  card.field('audio').pause();card.field('audio').removeAttribute('src');card.field('audio').hidden=true;
  card.field('download').hidden=true;card.field('progress').value=0;
  for(const name of ['first','duration','elapsed','factor'])card.field(name).textContent='—';
}
async function run(card,playLive=false) {
  if(card.busy)return;
  const text=$('text').value.trim(), format=$('format').value;
  const engine=card.field('engine').value;
  if(!text){notice('Enter text to synthesize.');return;}
  if(format==='stream'&&!streamEngine(engine)){notice('Select WAV or another file format to audition a CPU engine.');return;}
  const prefs={engine,voice:card.field('voice').value,style:card.field('style').value,speed:Number(card.field('speed').value),format:format==='stream'?'wav':format};
  card.busy=true;card.job=null;resetResult(card);controls();notice('');
  setStatus(card,'Submitting','Sending text to the synthesis queue.');
  let player=null;
  const start=performance.now();
  try{
    if(format==='stream'){
      if(playLive&&$('listen-live').checked){try{player=await playContext();}catch{notice('Live playback is unavailable; the downloaded audio will still be generated.');}}
      const response=await request('/api/speech/stream',{text,prefs});
      card.job=response.headers.get('x-tts-job-id');controls();
      const rate=Number(response.headers.get('x-audio-sample-rate'));
      const reader=response.body.getReader();let count=0;
      try{
        while(true){
          const {value,done}=await reader.read();if(done)break;
          if(!count){card.field('first').textContent=seconds((performance.now()-start)/1000);setStatus(card,'Streaming','Receiving live audio.');}
          count+=value.length;card.field('duration').textContent=seconds(count/(2*rate));schedule(player,value,rate);
        }
      }finally{reader.releaseLock();}
      if(!count)throw new Error('The streaming job returned no audio');
    }else{
      const result=await api('/api/jobs',{text,prefs});card.job=result.id;controls();
    }
    const job=await awaitJob(card);
    const elapsed=(performance.now()-start)/1000;
    card.field('duration').textContent=seconds(job.duration);
    card.field('elapsed').textContent=seconds(elapsed);
    card.field('factor').textContent=(job.duration/elapsed).toFixed(1)+'×';
    const url='/api/jobs/'+card.job+'/audio';
    card.field('audio').preload='metadata';card.field('audio').src=url;card.field('audio').hidden=false;
    card.field('download').href=url;card.field('download').hidden=false;
    card.field('progress').value=100;
    setStatus(card,'Complete',seconds(job.synthesis_seconds)+' synthesis · '+prefs.voice+' · '+prefs.style);
  }catch(error){if(player)stopPlayback();setStatus(card,'Failed',error.message,true);}
  finally{card.busy=false;controls();refresh();}
}
for(const name of ['jetson','cm5']){
  $(name+'-pause').onclick=async()=>{
    try{await api('/api/nodes/'+name+'/pause',{paused:!state.node_paused?.[name]});await refresh();}
    catch(error){notice(error.message);}
  };
}
for(const card of cards){
  card.field('engine').onchange=()=>selectEngine(card);
  card.field('render').onclick=()=>run(card,true);
  card.field('audio').onplay=stopPlayback;
  card.field('cancel').onclick=async()=>{
    if(card.job){try{await api('/api/jobs/'+card.job+'/cancel',{});stopPlayback();}catch(error){notice(error.message);}}
  };
}
$('compare').onclick=()=>{stopPlayback();Promise.all(cards.map(card=>run(card,false)));};
for(const name of ['music','ambience','effect','offset']){
  $(name).oninput=()=>{$(name+'-value').textContent=name==='offset'?(Number($(name).value)/1000).toFixed(1)+' s':$(name).value+'%';};
}
$('mix-render').onclick=async()=>{
  mixing=true;$('mix-render').disabled=true;$('mix-status').textContent='Mixing on the Orange Pi…';
  try{
    const start=performance.now();
    const response=await request('/api/sandbox/mix',{music:Number($('music').value)/100,ambience:Number($('ambience').value)/100,
      effect:Number($('effect').value)/100,offset_ms:Number($('offset').value)});
    const blob=await response.blob();
    if(mixUrl)URL.revokeObjectURL(mixUrl);
    mixUrl=URL.createObjectURL(blob);
    $('adjusted-audio').src=mixUrl;$('mixed-download').href=mixUrl;$('mixed-output').hidden=false;
    $('mix-status').textContent='Mix ready · '+seconds((performance.now()-start)/1000);
  }catch(error){$('mix-status').textContent=error.message;}
  finally{mixing=false;refresh();}
};
$('refresh').onclick=refresh;
function countText(){$('chars').textContent=[...$('text').value].length+' characters';}
$('text').oninput=countText;
for(const button of document.querySelectorAll('[data-sample]'))button.onclick=()=>{$('text').value=samples[button.dataset.sample];countText();};
countText();refresh();setInterval(refresh,1100);
