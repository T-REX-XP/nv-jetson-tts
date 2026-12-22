"use strict";

const $ = (id) => document.getElementById(id);
let state = null;
let refreshing = false;
let timer;
let lastJobsKey = "", lastUsersKey = "";

function node(tag, text, cls) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (cls) el.className = cls;
  return el;
}
function duration(seconds) {
  if (!Number.isFinite(seconds)) return "—";
  if (seconds >= 3600) return `${(seconds / 3600).toFixed(1)} h`;
  if (seconds >= 60) return `${(seconds / 60).toFixed(1)} min`;
  return `${seconds.toFixed(1)} s`;
}
function timestamp(seconds) {
  if (!seconds) return "—";
  return new Date(seconds * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}
function bytes(size) {
  if (size == null) return "—";
  return size >= 1048576 ? `${(size / 1048576).toFixed(1)} MB` : `${Math.round(size / 1024)} KB`;
}
function notice(text, error = false) {
  const el = $("notice");
  el.textContent = text; el.hidden = false; el.classList.toggle("error", error);
  clearTimeout(timer); timer = setTimeout(() => { el.hidden = true; }, 7000);
}
async function request(path, data) {
  const response = await fetch(path, data === undefined ? { cache: "no-store" } : {
    method: "POST", cache: "no-store", headers: { "Content-Type": "application/json", "X-TTS-Admin": "1" }, body: JSON.stringify(data),
  });
  if (response.status === 401) throw new Error("Administrator authentication expired.");
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || `Request failed (${response.status})`);
  return result;
}
async function action(button, path, body, success) {
  button.disabled = true;
  try { await request(path, body); notice(success); await refresh(); }
  catch (error) { notice(error.message, true); }
  finally { button.disabled = false; }
}
function badge(value) { return node("span", value, `state ${["queued","running","completed","failed","cancelled","allowed","blocked"].includes(value) ? value : ""}`); }
function mini(label, path, success, danger = false) {
  const button = node("button", label, `mini${danger ? " danger" : ""}`);
  button.type = "button"; button.addEventListener("click", () => action(button, path, {}, success)); return button;
}
function emptyRow(tbody, cols, message) {
  const tr = node("tr"); const td = node("td", message, "empty"); td.colSpan = cols; tr.append(td); tbody.append(tr);
}
function renderJobs() {
  if (!state) return;
  const filter = $("job-filter").value, search = $("job-search").value.trim().toLowerCase();
  const key = JSON.stringify([filter, search, state.jobs, state.users.map(({id,name}) => [id,name])]);
  if (key === lastJobsKey) return;
  lastJobsKey = key;
  const users = new Map(state.users.map((user) => [user.id, user.name]));
  const jobs = state.jobs.filter((job) => (filter === "all" || filter === job.state) &&
    `${job.id} ${job.user_id} ${users.get(job.user_id) || ""} ${job.preview} ${job.prefs.engine}`.toLowerCase().includes(search));
  const tbody = $("job-rows"); tbody.replaceChildren();
  if (!jobs.length) emptyRow(tbody, 4, search || filter !== "all" ? "No matching jobs." : "The queue is empty. Submit a synthesis to get started.");
  for (const job of jobs) {
    const tr = node("tr"); const details = node("td");
    const owner = job.user_id === 0 ? "Local admin" : users.get(job.user_id) || `User ${job.user_id}`;
    details.append(node("span", `${job.id.slice(0,8)} · ${owner}`, "job-name"),node("span", `${job.prefs.engine} · ${job.prefs.voice} · ${timestamp(job.created)}`, "job-metadata"));
    if (job.preview) details.append(node("span", job.preview + (job.chars > 105 ? "…" : ""), "job-metadata"));
    const status = node("td"); status.append(badge(job.state));
    if (job.state === "running") {
      status.append(node("span", `${job.phase} ${job.total ? `${job.completed}/${job.total}` : ""}`, "job-metadata"));
      const progress = node("div", undefined, "progress-mini"); const bar = node("span"); bar.style.width = `${job.total ? 100*job.completed/job.total : 5}%`; progress.append(bar); status.append(progress);
    }
    if (job.error) status.append(node("span", job.error, "error-text"));
    const output = node("td"); output.append(node("span", job.prefs.format.toUpperCase(), "job-name"), node("span", `${duration(job.duration)} · ${bytes(job.bytes)}`, "job-metadata"));
    output.append(node("span", job.delivery, "job-metadata"));
    if (job.delivery_error) output.append(node("span",job.delivery_error,"error-text"));
    const actions = node("td"), list = node("div", undefined, "row-actions");
    if (["queued","running"].includes(job.state)) list.append(mini("Cancel",`/api/jobs/${job.id}/cancel`,"Cancellation requested.",true));
    if (["failed","cancelled"].includes(job.state) && job.preview && job.delivery !== "expired" && job.synthesis_attempts < 3) list.append(mini("Retry",`/api/jobs/${job.id}/retry`,"Job returned to the queue."));
    if (job.state === "completed" && job.bytes !== null) {
      const link = node("a","Download","mini"); link.href=`/api/jobs/${job.id}/audio`; list.append(link);
      if (job.delivery === "failed") list.append(mini("Resend",`/api/jobs/${job.id}/resend`,"Delivery queued."));
    }
    if (!list.children.length) list.append(node("span","—","job-metadata"));
    actions.append(list); tr.append(details,status,output,actions); tbody.append(tr);
  }
  $("job-total").textContent=`Showing ${jobs.length} of ${state.jobs.length} recent jobs`;
}
function renderUsers() {
  if (!state) return;
  const search = $("user-search").value.trim().toLowerCase();
  const key = JSON.stringify([search,state.users]);
  if (key === lastUsersKey) return;
  lastUsersKey = key;
  const users = state.users.filter((u) => `${u.id} ${u.name} ${u.username}`.toLowerCase().includes(search));
  const tbody = $("user-rows"); tbody.replaceChildren();
  if (!users.length) emptyRow(tbody,5,search ? "No matching users." : "Telegram users appear here after their first interaction.");
  for (const user of users) {
    const tr = node("tr"); const identity = node("td");
    identity.append(node("span",user.name,"job-name"),node("span",`${user.username ? "@"+user.username+" · " : ""}${user.id}`,"job-metadata"));
    const engine = node("td",user.prefs.engine); const format = node("td",user.prefs.format.toUpperCase());
    const seen = node("td",timestamp(user.seen));const access = node("td"); const list = node("div",undefined,"row-actions");
    list.append(badge(user.blocked ? "blocked" : "allowed"));
    const button = node("button",user.blocked ? "Unblock" : "Block",`mini${user.blocked ? "" : " danger"}`);
    button.addEventListener("click",()=>action(button,`/api/users/${user.id}/block`,{blocked:!user.blocked},user.blocked ? "Account unblocked." : "Account blocked."));
    list.append(button);access.append(list);tr.append(identity,engine,format,seen,access);tbody.append(tr);
  }
}
function fillOptions(select, values, previous) {
  select.replaceChildren();
  for (const value of values) { const option = node("option",value);option.value=value;select.append(option); }
  if (values.includes(previous)) select.value=previous;
}
function engineSettings(){
  const engine=state?.engines.find((entry)=>entry.id===$("engine").value); if(!engine)return;
  fillOptions($("voice"), engine.voices, $("voice").value);
  fillOptions($("style"), engine.styles, $("style").value);
  const previous = $("speed").value;
  $("speed").replaceChildren(...(engine.speeds||state.speeds).map(speed=>{
    const option=node("option",speed.toFixed(1)+"×");option.value=String(speed);return option;
  }));
  $("speed").value=[...$("speed").options].some(o=>o.value===previous)?previous:"1";
}
function renderEngines() {
  const select=$("engine");if(select.dataset.ready!=="1"){
    select.replaceChildren();for(const engine of state.engines){const option=node("option",`${engine.name} · ${engine.backend} (${engine.language})`);option.value=engine.id;select.append(option);}select.value="liltts-gpu";select.dataset.ready="1";engineSettings();
  }
  const list=$("engine-list");list.replaceChildren();
  for(const entry of state.engines){const row=node("div",undefined,"engine-row"),details=node("div");details.append(node("strong",entry.name),node("small",`${entry.language} · ${entry.voices.join(", ")} · ${entry.styles.length===1 ? "Neutral" : `${entry.styles.length} styles`}`));row.append(details,node("span",entry.backend,"backend"));list.append(row);}
  const limits=$("limit-list");limits.replaceChildren();const l=state.limits;
  for(const [label,value] of [["Text per job",`${l.max_chars.toLocaleString()} characters`],["Daily allowance",`${l.daily_chars.toLocaleString()} characters/user`],["Active jobs per user",l.per_user_limit],["Queue capacity",l.queue_limit],["Output retention",`${l.retention_hours} hours`],["Synthesis concurrency",state.cm5_configured?"2 devices":"1 device"]]){const row=node("div",undefined,"limit-row");row.append(node("dt",label),node("dd",value));limits.append(row);}
  $("text").maxLength=l.max_chars*2;
}
function render() {
  const {counts,hardware}=state;
  $("worker-status").replaceChildren(node("span",undefined,"dot"),document.createTextNode(state.worker_ready?"Worker ready":"Worker starting"));$("worker-status").classList.toggle("warn",!state.worker_ready);
  $("telegram-status").textContent=state.telegram_online?"Connected":state.telegram_configured?"Connecting…":"Token pending";
  $("telegram-detail").textContent=state.telegram_configured?"Public bot access":"Configure token to enable bot";
  $("ram-value").textContent=hardware.ram_total_mib?`${hardware.ram_used_mib} / ${hardware.ram_total_mib} MiB`:"—";
  $("ram-bar").style.width=`${hardware.ram_total_mib?100*hardware.ram_used_mib/hardware.ram_total_mib:0}%`;
  $("gpu-value").textContent=hardware.gpu_percent==null?"—":`${hardware.gpu_percent.toFixed(0)}%`;$("gpu-bar").style.width=`${hardware.gpu_percent||0}%`;
  $("temp-value").textContent=hardware.cpu_temp_c==null?"—":`${hardware.cpu_temp_c.toFixed(1)}°C`;
  $("updated").textContent=`Updated ${new Date().toLocaleTimeString()}`;
  $("node-strip").hidden=!state.cm5_configured;
  if(state.cm5_configured){
    const cm5=state.cm5||{}, hw=cm5.hardware||{};
    const remoteJobs=state.jobs.filter(j=>/-(rknn|cm5)-/.test(j.prefs.engine)&&["queued","running"].includes(j.state));
    $("jetson-node").textContent=state.worker_ready?"Ready":"Warming up";
    $("cm5-node").textContent=state.cm5_online?(cm5.busy?"Rendering":"Ready"):"Offline";
    $("cm5-queue").textContent=`${remoteJobs.length} assigned · RK3588 NPU`;
    $("cm5-load").textContent=hw.npu_percent?.length?hw.npu_percent.map(x=>x+"%").join(" / "):"—";
    const temp=hw.temperatures_c?.["npu-thermal"];
    $("cm5-temp").textContent=temp==null?"—":temp.toFixed(1)+"°C";
    $("cm5-memory").textContent=hw.ram_total_mib?`${hw.ram_used_mib} / ${hw.ram_total_mib} MiB RAM`:"Awaiting telemetry";
  }
  for(const name of ["queued","running","completed","users"])$("count-"+name).textContent=counts[name].toLocaleString();
  $("count-audio").textContent=duration(counts.audio_seconds);$("nav-count").textContent=counts.queued+counts.running;
  $("queue-summary").textContent=state.paused?"Queue paused · current job may finish.":`${counts.queued} waiting · ${counts.running} active · ${counts.failed} failed`;
  $("pause").textContent=state.paused?"Resume queue":"Pause queue";
  renderJobs();renderUsers();renderEngines();
}
async function refresh(){
  if(refreshing)return;refreshing=true;$("refresh").disabled=true;
  try{state=await request("/api/state");render();}
  catch(error){$("worker-status").classList.add("warn");$("worker-status").textContent="Connection unavailable";notice(error.message,true);}
  finally{refreshing=false;$("refresh").disabled=false;}
}
$("refresh").addEventListener("click",refresh);
$("job-search").addEventListener("input",renderJobs);$("job-filter").addEventListener("change",renderJobs);$("user-search").addEventListener("input",renderUsers);
$("engine").addEventListener("change",engineSettings);
$("text").addEventListener("input",()=>{$("chars").textContent=`${[...$("text").value].length.toLocaleString()} characters`;});
$("pause").addEventListener("click",()=>{if(state)action($("pause"),"/api/queue",{paused:!state.paused},state.paused?"Queue resumed.":"Queue paused.");});
$("synthesis-form").addEventListener("submit",async(event)=>{
  event.preventDefault();const button=$("submit"),feedback=$("form-feedback");button.disabled=true;feedback.classList.remove("error");feedback.textContent="Submitting…";
  try{const result=await request("/api/jobs",{text:$("text").value,prefs:{engine:$("engine").value,voice:$("voice").value,style:$("style").value,format:$("format").value,speed:Number($("speed").value)}});feedback.textContent=`Queued ${result.id.slice(0,8)}. Look for its download in the queue.`;await refresh();}
  catch(error){feedback.textContent=error.message;feedback.classList.add("error");}finally{button.disabled=false;}
});
document.querySelectorAll(".nav-link").forEach((link)=>link.addEventListener("click",()=>{document.querySelectorAll(".nav-link").forEach((entry)=>entry.classList.toggle("active",entry===link));}));
refresh();setInterval(()=>{if(!document.hidden)refresh();},3500);
