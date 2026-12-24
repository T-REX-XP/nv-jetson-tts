"use strict";
const $ = (id) => document.getElementById(id);
let state = null,
  checking = false,
  audioContext = null;
const liveSources = new Set();
const cards = [...document.querySelectorAll(".voice-card")].map((element) => ({
  element,
  name: element.dataset.card.toUpperCase(),
  busy: false,
  job: null,
  field(name) {
    return this.element.querySelector('[data-field="' + name + '"]');
  },
}));
const samples = {
  alert:
    "Увага! Вхідні двері відчинені. Температура на кухні двадцять один градус.",
  dialogue:
    "Невже ти справді повернувся? Я чекала на тебе весь вечір. Так, нарешті я вдома!",
  narration:
    "За вікном кружляв сніг, а в старому будинку потріскували дрова в каміні. Олена усміхнулася й тихо поставила на стіл дві чашки гарячого чаю. Сідай біля вогню. Розкажи мені все по порядку.",
};
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const seconds = (value) =>
  Number.isFinite(value) ? value.toFixed(2) + " s" : "—";
function notice(message) {
  $("notice").textContent = message;
  $("notice").hidden = !message;
}
async function request(path, body) {
  const options =
    body === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json", "X-TTS-Admin": "1" },
          body: JSON.stringify(body),
        };
  const response = await fetch(path, options);
  if (!response.ok) {
    let message = "Request failed (" + response.status + ")";
    try {
      message = (await response.json()).error || message;
    } catch {}
    throw new Error(message);
  }
  return response;
}
async function api(path, body) {
  return (await request(path, body)).json();
}
function options(select, values, desired) {
  const previous = desired ?? select.value;
  select.replaceChildren(
    ...values.map((value) => {
      const option = document.createElement("option");
      option.value = typeof value === "string" ? value : value.id;
      option.textContent = typeof value === "string" ? value : value.label;
      return option;
    }),
  );
  if ([...select.options].some((option) => option.value === previous))
    select.value = previous;
}
function ttsNodes() {
  return (state.nodes || []).filter(
    (node) => node.roles?.includes("tts") && node.engines?.length,
  );
}
function defaultEngineId(card, engines) {
  const preferred =
    card.name === "A"
      ? "liltts-gpu"
      : ["supertonic-rknn-v3", "piper-rknn-medium", "liltts-cpu"];
  const wanted = Array.isArray(preferred) ? preferred : [preferred];
  for (const id of wanted) {
    const engine = engines.find((engine) => engine.id === id);
    if (engine) return engine.id;
  }
  return engines[0]?.id;
}
function selectableEngines() {
  // Ignored engines must not be selectable anywhere; the catalog table on
  // the engines page deliberately uses the full state.engines instead.
  return state.selectable_engines || state.engines;
}
function enginesForDevice(card) {
  const device = card.field("device").value;
  if (!device) return selectableEngines();
  const node = (state.nodes || []).find((node) => node.id === device);
  const ids = node?.engines || [];
  return selectableEngines().filter((engine) => ids.includes(engine.id));
}
function fillEngines(card, initial = false) {
  const engines = enginesForDevice(card);
  options(
    card.field("engine"),
    engines.map((engine) => ({
      id: engine.id,
      label: engine.name + " · " + engine.backend,
    })),
    initial ? defaultEngineId(card, engines) : undefined,
  );
  if (!engines.some((engine) => engine.id === card.field("engine").value))
    card.field("engine").value = engines[0]?.id || "";
  selectEngine(card);
}
function configure(card, initial = false) {
  options(
    card.field("device"),
    [
      { id: "", label: "Any device" },
      ...ttsNodes().map((node) => ({ id: node.id, label: node.name })),
    ],
    card.field("device").value || undefined,
  );
  if (initial) {
    // Out of the box: pin each side to a device that hosts its default model
    // so A vs B compares two devices with two different models.
    const wanted = defaultEngineId(card, selectableEngines());
    const host = ttsNodes().filter((node) =>
      node.engines.includes(wanted || ""),
    );
    if (wanted && host.length === 1) card.field("device").value = host[0].id;
  }
  fillEngines(card, initial);
}
function selectEngine(card) {
  const engine = selectableEngines().find((e) => e.id === card.field("engine").value)
    || state.engines.find((e) => e.id === card.field("engine").value);
  if (!engine) return;
  options(card.field("voice"), engine.voices);
  options(card.field("style"), engine.styles);
  options(
    card.field("speed"),
    (engine.speeds || state.speeds).map((speed) => ({
      id: String(speed),
      label: speed.toFixed(1) + "×",
    })),
    card.field("speed").value || "1",
  );
  if (
    card.name === "B" &&
    engine.id === "piper-rknn-medium" &&
    engine.voices.includes("mykyta")
  )
    card.field("voice").value = "mykyta";
  const nodes =
    state.nodes?.filter((node) => node.engines.includes(engine.id)) || [];
  card.field("backend").textContent =
    (nodes.length === 1 ? nodes[0].name : nodes.length + " compatible nodes") +
    " · " +
    engine.backend +
    " · " +
    engine.language;
}
function setStatus(card, label, message, warn = false) {
  card.field("state").textContent = label;
  card.field("state").className =
    "test-state " +
    (warn
      ? "state-failed"
      : label === "Complete"
        ? "state-completed"
        : label === "Queued"
          ? "state-queued"
          : label === "Rendering" || label === "Streaming"
            ? "state-running"
            : "");
  card.field("message").textContent = message;
}
function controls() {
  $("compare").disabled =
    !state?.engines.length || cards.some((card) => card.busy);
  $("format").disabled = cards.some((card) => card.busy);
  for (const card of cards) {
    card.field("render").disabled =
      !state?.engines.length || card.busy || !card.field("engine").value;
    card.field("cancel").disabled = !card.busy || !card.job;
    for (const field of ["device", "engine", "voice", "style", "speed"])
      card.field(field).disabled = card.busy;
  }
}
function progress(card, job) {
  const fraction =
    job.work_total > 0
      ? job.work_completed / job.work_total
      : job.total > 0
        ? job.completed / job.total
        : 0;
  card.field("progress").value =
    job.state === "completed" ? 100 : Math.min(99, 100 * fraction);
  if (job.state === "queued")
    setStatus(card, "Queued", "Waiting for a compatible synthesis worker.");
  else if (job.state === "running")
    setStatus(
      card,
      "Rendering",
      Math.round(100 * fraction) +
        "% · " +
        (job.rendered_seconds || 0).toFixed(1) +
        " s generated" +
        (job.node_id
          ? " · " +
            (state.nodes?.find((n) => n.id === job.node_id)?.name ||
              job.node_id)
          : ""),
    );
}
async function refresh() {
  if (checking) return;
  checking = true;
  try {
    const initial = !state;
    const previousEngines = state ? selectableEngines().map((engine) => engine.id).join(",") : null;
    state = await api("/api/state");
    if (initial) {
      cards.forEach((card) => configure(card, true));
      $("text").maxLength = state.limits.max_chars * 2;
    } else if (
      previousEngines !== selectableEngines().map((engine) => engine.id).join(",")
    ) {
      cards.filter((card) => !card.busy).forEach((card) => configure(card));
    }

    cards.forEach((card) => {
      if (card.busy && card.job) {
        const job = state.jobs.find((job) => job.id === card.job);
        if (job) progress(card, job);
      }
    });
    controls();
  } catch (error) {
    notice(error.message);
  } finally {
    checking = false;
  }
}
function stopPlayback() {
  for (const source of liveSources) {
    try {
      source.stop();
    } catch {}
  }
  liveSources.clear();
}
async function playContext() {
  stopPlayback();
  audioContext = audioContext || new AudioContext();
  await audioContext.resume();
  return {
    context: audioContext,
    next: audioContext.currentTime + 0.03,
    carry: null,
  };
}
function schedule(player, bytes, rate) {
  if (!player) return;
  if (player.carry !== null) {
    const joined = new Uint8Array(bytes.length + 1);
    joined[0] = player.carry;
    joined.set(bytes, 1);
    bytes = joined;
    player.carry = null;
  }
  if (bytes.length % 2) {
    player.carry = bytes[bytes.length - 1];
    bytes = bytes.subarray(0, bytes.length - 1);
  }
  if (!bytes.length) return;
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const buffer = player.context.createBuffer(1, bytes.length / 2, rate);
  const pcm = buffer.getChannelData(0);
  for (let i = 0; i < pcm.length; i++)
    pcm[i] = view.getInt16(i * 2, true) / 32768;
  const source = player.context.createBufferSource();
  source.buffer = buffer;
  source.connect(player.context.destination);
  liveSources.add(source);
  source.onended = () => liveSources.delete(source);
  player.next = Math.max(player.next, player.context.currentTime + 0.025);
  source.start(player.next);
  player.next += buffer.duration;
}
async function findJob(id) {
  return api("/api/jobs/" + id);
}
async function awaitJob(card) {
  while (true) {
    const job = await findJob(card.job);
    if (job.state === "completed") return job;
    if (["failed", "cancelled"].includes(job.state))
      throw new Error(job.error || "Job " + job.state);
    progress(card, job);
    await sleep(350);
  }
}
function resetResult(card) {
  card.field("audio").pause();
  card.field("audio").removeAttribute("src");
  card.field("audio").hidden = true;
  card.field("download").hidden = true;
  card.field("progress").value = 0;
  for (const name of ["first", "duration", "elapsed", "factor"])
    card.field(name).textContent = "—";
}
async function run(card, playLive = false) {
  if (card.busy) return;
  const text = $("text").value.trim(),
    format = $("format").value;
  const engine = card.field("engine").value;
  if (!text) {
    notice("Enter text to synthesize.");
    return;
  }
  const prefs = {
    engine,
    voice: card.field("voice").value,
    style: card.field("style").value,
    speed: Number(card.field("speed").value),
    format: format === "stream" ? "wav" : format,
  };
  card.busy = true;
  card.job = null;
  resetResult(card);
  controls();
  notice("");
  setStatus(card, "Submitting", "Sending text to the synthesis queue.");
  let player = null;
  const start = performance.now();
  try {
    if (format === "stream") {
      if (playLive && $("listen-live").checked) {
        try {
          player = await playContext();
        } catch {
          notice(
            "Live playback is unavailable; the downloaded audio will still be generated.",
          );
        }
      }
      const response = await request("/api/speech/stream", { text, prefs });
      card.job = response.headers.get("x-tts-job-id");
      controls();
      const rate = Number(response.headers.get("x-audio-sample-rate"));
      const reader = response.body.getReader();
      let count = 0;
      try {
        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          if (!count) {
            card.field("first").textContent = seconds(
              (performance.now() - start) / 1000,
            );
            setStatus(card, "Streaming", "Receiving live audio.");
          }
          count += value.length;
          card.field("duration").textContent = seconds(count / (2 * rate));
          schedule(player, value, rate);
        }
      } finally {
        reader.releaseLock();
      }
      if (!count) throw new Error("The streaming job returned no audio");
    } else {
      const result = await api("/api/jobs", { text, prefs });
      card.job = result.id;
      controls();
    }
    const job = await awaitJob(card);
    const elapsed = (performance.now() - start) / 1000;
    card.field("duration").textContent = seconds(job.duration);
    card.field("elapsed").textContent = seconds(elapsed);
    card.field("factor").textContent =
      (job.duration / elapsed).toFixed(1) + "×";
    const url = "/api/jobs/" + card.job + "/audio";
    card.field("audio").preload = "metadata";
    card.field("audio").src = url;
    card.field("audio").hidden = false;
    card.field("download").href = url;
    card.field("download").hidden = false;
    card.field("progress").value = 100;
    setStatus(
      card,
      "Complete",
      seconds(job.synthesis_seconds) +
        " synthesis · " +
        prefs.voice +
        " · " +
        prefs.style,
    );
  } catch (error) {
    if (player) stopPlayback();
    setStatus(card, "Failed", error.message, true);
  } finally {
    card.busy = false;
    controls();
    refresh();
  }
}
for (const card of cards) {
  card.field("device").onchange = () => fillEngines(card);
  card.field("engine").onchange = () => selectEngine(card);
  card.field("render").onclick = () => run(card, true);
  card.field("audio").onplay = stopPlayback;
  card.field("cancel").onclick = async () => {
    if (card.job) {
      try {
        await api("/api/jobs/" + card.job + "/cancel", {});
        stopPlayback();
      } catch (error) {
        notice(error.message);
      }
    }
  };
}
$("compare").onclick = () => {
  stopPlayback();
  Promise.all(cards.map((card) => run(card, false)));
};
function countText() {
  $("chars").textContent = [...$("text").value].length + " characters";
}
$("text").oninput = countText;
for (const button of document.querySelectorAll("[data-sample]"))
  button.onclick = () => {
    $("text").value = samples[button.dataset.sample];
    countText();
  };
countText();
refresh();
setInterval(() => {
  if (!document.hidden) refresh();
}, 2000);
