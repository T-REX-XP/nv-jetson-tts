'use strict';
const $ = id => document.getElementById(id);
let library = [], engines = [], speeds = [], book = null, chapterId = null, clipId = null;
let dirty = false, busy = false, refreshBusy = false;
let projectId = null;
const api = async (path, body, raw = false) => {
  const options = body === undefined ? {} : {
    method: 'POST', headers: {'X-TTS-Admin': '1', 'Content-Type': raw ? 'application/octet-stream' : 'application/json'},
    body: raw ? body : JSON.stringify(body)
  };
  const response = await fetch('/api/studio' + path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || 'Request failed');
  return result;
};
const notice = message => {
  $('notice').textContent = message;
  $('notice').hidden = !message;
};
const element = (tag, text, cls) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
};
const duration = seconds => {
  if (!Number.isFinite(seconds)) return '—';
  const n = Math.round(seconds);
  if (n >= 3600) return Math.floor(n / 3600) + 'h ' + Math.floor(n % 3600 / 60) + 'm';
  if (n >= 60) return Math.floor(n / 60) + 'm ' + n % 60 + 's';
  return n + 's';
};
const sum = (items, field) => items.reduce((total, item) => total + (item[field] || 0), 0);
const ready = items => items.filter(item => item.state === 'completed').length;
const active = clip => ['queued', 'rendering'].includes(clip.state);
const selected = () => book?.segments.find(clip => clip.id === clipId);
const chapterClips = () => book?.segments.filter(clip => clip.chapter_id === chapterId) || [];
const exportActive = () => ['queued', 'exporting'].includes(book?.export_state);
const analyzing = () => book?.production?.analysis_state === 'analyzing';
let productionSignature = '', soundDirty = false;
const options = (select, values, desired) => {
  select.replaceChildren(...values.map(value => {
    const option = element('option', typeof value === 'string' ? value : value.label);
    option.value = typeof value === 'string' ? value : value.id;
    return option;
  }));
  if (desired !== undefined && [...select.options].some(option => option.value === String(desired))) select.value = desired;
};
function drawLibrary() {
  const nodes = library.map(item => {
    const button = element('button', undefined, item.id === projectId ? 'selected' : '');
    button.append(element('strong', item.title), element('small', item.completed + '/' + item.total + ' clips · ' + duration(item.duration)));
    button.addEventListener('click', () => selectProject(item.id));
    return button;
  });
  $('library').replaceChildren(...(nodes.length ? nodes : [element('p', 'No audiobooks yet')]));
}
async function loadLibrary() {
  const result = await api('/projects');
  library = result.projects; engines = result.engines; speeds = result.speeds;
  drawLibrary();
}
async function selectProject(id) {
  if (busy) return;
  if (dirty && !window.confirm('Discard unsaved clip edits?')) return;
  projectId = id; chapterId = null; clipId = null; dirty = false;
  productionSignature = ''; soundDirty = false;
  try { await refresh(true); drawLibrary(); } catch (error) { notice(error.message); }
}
async function refresh(force = false) {
  if (!projectId || refreshBusy) return;
  const id = projectId;
  refreshBusy = true;
  try {
    const next = await api('/projects/' + id);
    if (projectId !== id) return;
    book = next;
    if (!book.chapters.some(chapter => chapter.id === chapterId)) chapterId = book.chapters[0]?.id;
    if (!chapterClips().some(clip => clip.id === clipId)) { clipId = chapterClips()[0]?.id; force = true; }
    drawBook();
    if (force || !dirty) drawInspector(force);
  } finally { refreshBusy = false; }
}
function drawBook() {
  $('empty').hidden = true; $('workbench').hidden = false;
  $('book-title').textContent = book.title;
  $('book-author').textContent = [book.author, book.chapters.length + ' chapters'].filter(Boolean).join(' · ');
  const clips = book.segments, completed = ready(clips);
  const totalChars = clips.reduce((n, clip) => n + clip.text.length, 0);
  const processedChars = clips.reduce((n, clip) => n + clip.text.length *
    (clip.state === 'completed' ? 1 : clip.state === 'rendering' ? (clip.progress || 0) / 100 : 0), 0);
  const percent = totalChars ? Math.floor(processedChars / totalChars * 100) : 0;
  $('book-clips').textContent = completed + ' / ' + clips.length;
  $('book-duration').textContent = duration(book.export_state === 'ready' && Number.isFinite(book.export_duration) ? book.export_duration : sum(clips.filter(c => c.state === 'completed'), 'duration'));
  $('book-time').textContent = duration(sum(clips.filter(c => c.state === 'completed'), 'seconds'));
  $('book-progress').value = percent; $('book-percent').textContent = percent + '%';
  const queued = clips.filter(active).length;
  const failed = clips.filter(c => c.state === 'failed').length;
  $('book-status').textContent = analyzing() ? 'Analyzing dialogue and emotions on Orange Pi…' : exportActive() ? 'Assembling audiobook…' :
    book.export_state === 'ready' ? 'Audiobook ready' :
    book.export_state === 'failed' ? 'Export failed · ' + (book.export_error || '') :
    queued ? queued + ' clips in queue · ' + (book.paused ? 'Paused' : book.cm5_waiting ? 'Waiting for Orange Pi' : '≈ ' + duration(book.eta_seconds) + ' remaining') :
    failed ? failed + ' clips failed · retry to continue' : completed === clips.length ? 'Ready to export' : 'Draft';
  $('render-all').disabled = busy || analyzing() || exportActive() || !clips.some(c => ['draft','failed','cancelled'].includes(c.state));
  $('suggest').disabled = busy || analyzing() || book.production?.analysis_state === 'ready' || exportActive() || !clips.every(c => c.state === 'draft');
  $('render-chapter').disabled = busy || analyzing() || exportActive() || !chapterClips().some(c => ['draft','failed','cancelled'].includes(c.state));
  $('cancel').disabled = busy || (!queued && !exportActive());
  $('export').disabled = busy || analyzing() || completed !== clips.length || !['draft','failed'].includes(book.export_state);
  $('download').hidden = book.export_state !== 'ready';
  $('download').href = '/api/studio/projects/' + book.id + '/audio';
  $('book-preview').hidden = book.export_state !== 'ready';
  const audio = $('book-audio');
  if (book.export_state === 'ready') {
    if (audio.getAttribute('src') !== $('download').getAttribute('href')) audio.setAttribute('src', $('download').getAttribute('href'));
  } else if (audio.hasAttribute('src')) { audio.pause(); audio.removeAttribute('src'); audio.load(); }
  drawProduction();
  $('chapter-count').textContent = book.chapters.length;
  $('chapters').replaceChildren(...book.chapters.map(chapter => {
    const items = clips.filter(c => c.chapter_id === chapter.id);
    const button = element('button', undefined, 'chapter-card' + (chapter.id === chapterId ? ' selected' : ''));
    const p = element('progress'); p.max = items.length; p.value = ready(items);
    button.append(element('strong', chapter.title || 'Chapter ' + (chapter.ordinal + 1)), element('small', ready(items) + ' / ' + items.length + ' ready'), p);
    button.onclick = () => {
      if (dirty && !window.confirm('Discard unsaved clip edits?')) return;
      chapterId = chapter.id; clipId = chapterClips()[0]?.id; dirty = false; drawBook(); drawInspector(true);
    };
    return button;
  }));
  const chapter = book.chapters.find(c => c.id === chapterId);
  $('chapter-title').textContent = chapter?.title || 'Chapter';
  $('chapter-summary').textContent = chapterClips().length + ' clips · ' + duration(sum(chapterClips(), 'duration'));
  $('clips').replaceChildren(...chapterClips().map(clip => {
    const button = element('button', undefined, 'clip-card' + (clip.id === clipId ? ' selected' : ''));
    const top = element('div', undefined, 'clip-top');
    let status = clip.state;
    if (clip.state === 'rendering') status += ' · ' + (clip.progress || 0) + '%';
    top.append(element('span', String(clip.ordinal + 1).padStart(2, '0') + ' · ' + (clip.speaker || 'Narrator'), 'clip-name'),
      element('span', status, 'clip-state ' + clip.state));
    const excerpt = element('p', clip.text.length > 420 ? clip.text.slice(0, 420) + '…' : clip.text);
    const bottom = element('div', undefined, 'clip-bottom');
    bottom.append(element('span', clip.prefs.voice + ' · ' + clip.prefs.style + (clip.effect && clip.effect !== 'none' ? ' · ♪ ' + clip.effect : '')), element('span', clip.duration ? duration(clip.duration) : clip.text.length + ' chars'));
    button.append(top, excerpt, bottom);
    button.onclick = () => {
      if (clipId === clip.id) return;
      if (dirty && !window.confirm('Discard unsaved clip edits?')) return;
      clipId = clip.id; dirty = false; drawBook(); drawInspector(true);
    };
    return button;
  }));
}
function drawProduction() {
  const p = book.production;
  if (!p) return;
  const locked = busy || analyzing() || exportActive() || book.segments.some(active);
  $('direction-summary').textContent = analyzing() ? 'Analyzing dialogue and scenes…' :
    p.error ? p.error : p.analyzer ? p.analyzer + ' · ' + p.model_groups + '/' + p.dialogue_groups + ' dialogue groups attributed by model · ' +
      book.segments.filter(c => c.effect !== 'none').length + ' effects' : 'Direct a draft to detect characters, emotions and scenes.';
  const signature = JSON.stringify([book.id, p.cast, locked]);
  if (signature !== productionSignature) {
    productionSignature = signature;
    $('cast-list').replaceChildren(...p.cast.map(role => {
      const row = element('div', undefined, 'cast-row');
      const label = element('div'); label.append(element('strong', role.name), element('small', role.clips + ' clips' + (role.mixed ? ' · mixed voices' : '')));
      const eng = element('select'), voice = element('select'), speed = element('select');
      eng.setAttribute('aria-label', role.name + ' engine'); voice.setAttribute('aria-label', role.name + ' voice'); speed.setAttribute('aria-label', role.name + ' speed');
      options(eng, engines.map(e => ({id:e.id,label:e.name+' · '+e.backend})), role.engine);
      const update = (desired, desiredSpeed) => {
        const selectedEngine = engines.find(e=>e.id===eng.value);
        options(voice, selectedEngine?.voices || [], desired);
        options(speed,(selectedEngine?.speeds || speeds).map(s=>({id:s,label:s.toFixed(1)+'×'})),desiredSpeed ?? 1);
      };
      update(role.voice,role.speed); eng.onchange = () => update();
      const apply = element('button','Apply','outline'); apply.type='button';
      apply.onclick = () => action(async () => {
        await api('/projects/'+book.id+'/cast',{speaker:role.name,engine:eng.value,voice:voice.value,speed:Number(speed.value)});
        $('clip-form').dataset.clip = '';
      });
      for (const control of [eng,voice,speed,apply]) control.disabled = locked;
      row.append(label,eng,voice,speed,apply); return row;
    }));
  }
  if (!soundDirty) {
    $('sound-enabled').checked = p.sound.enabled;
    for (const key of ['music','ambience','effect']) $(key+'-level').value = Math.round(p.sound[key]*100);
    drawSoundLevels();
  }
  for (const id of ['sound-enabled','music-level','ambience-level','effect-level','save-sound']) $(id).disabled = locked;
}
function drawSoundLevels() {
  for (const key of ['music','ambience','effect']) $(key+'-value').textContent = $(key+'-level').value + '%';
}
function voiceOptions(prefs = {}) {
  const engine = engines.find(e => e.id === $('engine').value);
  if (!engine) return;
  options($('voice'), engine.voices, prefs.voice);
  options($('style'), engine.styles, prefs.style);
  options($('speed'),(engine.speeds||speeds).map(speed=>({id:speed,label:speed.toFixed(1)+'×'})),prefs.speed ?? Number($('speed').value||1));
  $('engine-hint').textContent = engine.backend === 'CUDA' ? 'Jetson CUDA · streaming' : engine.backend.includes('NPU') ? 'Orange Pi ' + engine.backend + ' · streaming' : /-cm5-/.test(engine.id) ? 'Orange Pi CPU · streaming' : 'Jetson CPU · streaming';
}
function drawInspector(force = false) {
  const clip = selected();
  if (!clip) return;
  const locked = active(clip) || analyzing() || exportActive() || busy;
  $('clip-position').textContent = 'Clip ' + (clip.ordinal + 1) + ' · ' + clip.state;
  if (force || $('clip-form').dataset.clip !== clip.id) {
    $('clip-form').dataset.clip = clip.id;
    $('speaker').value = clip.speaker;
    $('clip-text').value = clip.text;
    options($('engine'), engines.map(e => ({id: e.id, label: e.name + ' · ' + e.backend})), clip.prefs.engine);
    voiceOptions(clip.prefs);
    dirty = false;
    $('detected-emotion').textContent = 'Detected emotion · ' + (clip.emotion || 'neutral') + ' · ' + (clip.direction_method || 'manual');
    $('ambient').value = clip.ambient; $('effect').value = clip.effect; $('offset').value = clip.offset_ms;
  }
  for (const id of ['speaker','clip-text','engine','voice','style','speed','save']) $(id).disabled = locked;
  $('render-clip').disabled = locked || (clip.state === 'completed' && !dirty);
  $('save').disabled = locked || !dirty;
  for (const id of ['ambient','effect','offset','save-cue']) $(id).disabled = locked || book.segments.some(active);
  $('preview').hidden = clip.state !== 'completed';
  $('clip-feedback').textContent = clip.error || (dirty ? 'Unsaved changes' : clip.state === 'rendering' ? 'Generating speech…' : '');
  if (clip.state === 'completed') {
    const src = '/api/studio/segments/' + clip.id + '/audio';
    if ($('clip-audio').getAttribute('src') !== src) $('clip-audio').src = src;
    $('preview-meta').textContent = duration(clip.duration) + ' audio · ' + duration(clip.seconds) + ' generation';
  } else if ($('clip-audio').hasAttribute('src')) {
    $('clip-audio').pause(); $('clip-audio').removeAttribute('src'); $('clip-audio').load();
  }
}
async function action(callback) {
  if (busy) return;
  busy = true; notice('');
  try { await callback(); } catch (error) { notice(error.message); }
  finally {
    busy = false;
    try { await loadLibrary(); await refresh(); } catch (error) { notice(error.message); }
  }
}
async function save() {
  const clip = selected();
  if (!dirty || !clip) return;
  await api('/segments/' + clip.id, {text: $('clip-text').value, speaker: $('speaker').value,
    prefs: {engine: $('engine').value, voice: $('voice').value, style: $('style').value, speed: Number($('speed').value), format: 'wav'}});
  dirty = false;
}
const queue = scope => action(async () => {
  if (dirty) await save();
  await api('/projects/' + projectId + '/render', scope);
});
$('render-all').onclick = () => queue({});
$('suggest').onclick = () => action(async () => {
  if (dirty) await save();
  await api('/projects/' + projectId + '/direct', {});
  $('clip-form').dataset.clip = '';
  notice('Book direction started. Character voices and soundtrack cues will appear when analysis finishes.');
});
$('sound-form').oninput = () => { soundDirty = true; drawSoundLevels(); };
$('sound-form').onsubmit = event => {
  event.preventDefault();
  action(async () => {
    await api('/projects/'+projectId+'/sound',{enabled:$('sound-enabled').checked,music:Number($('music-level').value)/100,
      ambience:Number($('ambience-level').value)/100,effect:Number($('effect-level').value)/100});
    soundDirty = false;
  });
};
$('cue-form').onsubmit = event => {
  event.preventDefault();
  action(async () => {
    await api('/segments/'+clipId+'/cue',{ambient:$('ambient').value,effect:$('effect').value,offset_ms:Number($('offset').value)});
    $('clip-form').dataset.clip = '';
  });
};
$('render-chapter').onclick = () => queue({chapter_id: chapterId});
$('render-clip').onclick = () => queue({segment_id: clipId});
$('cancel').onclick = () => action(() => api('/projects/' + projectId + '/cancel', {}));
$('export').onclick = () => action(() => api('/projects/' + projectId + '/export', {}));
$('clip-form').onsubmit = event => { event.preventDefault(); action(save); };
$('clip-form').oninput = () => { dirty = true; drawInspector(); };
$('engine').onchange = () => { voiceOptions(); dirty = true; drawInspector(); };
const showNew = () => $('new-dialog').showModal();
for (const id of ['new','new-book','empty-create']) $(id).onclick = showNew;
$('close-dialog').onclick = () => $('new-dialog').close();
$('import-button').onclick = () => $('book-file').click();
$('dialog-import').onclick = () => { $('new-dialog').close(); $('book-file').click(); };
$('new-form').onsubmit = event => {
  event.preventDefault();
  action(async () => {
    const chapterTitle = /^(?:#{1,3}\s+.+|(?:Chapter|Розділ|Частина)\s+.+)$/i;
    const chapters = []; let title = 'Chapter 1', lines = [];
    for (const line of $('book-text').value.split(/\r?\n/)) {
      if (chapterTitle.test(line.trim())) {
        if (lines.join('\n').trim()) chapters.push({title, text: lines.join('\n')});
        title = line.trim().replace(/^#+\s*/, ''); lines = [];
      } else lines.push(line);
    }
    if (lines.join('\n').trim()) chapters.push({title, text: lines.join('\n')});
    const result = await api('/projects', {title: $('title').value, author: $('author').value, chapters});
    $('new-dialog').close(); $('new-form').reset();
    projectId = result.id; chapterId = null; clipId = null; dirty = false;
  });
};
$('book-file').onchange = () => {
  const file = $('book-file').files[0];
  if (!file) return;
  action(async () => {
    const result = await api('/import?filename=' + encodeURIComponent(file.name), file, true);
    projectId = result.id; chapterId = null; clipId = null; dirty = false;
  });
  $('book-file').value = '';
};
window.addEventListener('beforeunload', event => { if (dirty) { event.preventDefault(); event.returnValue = ''; } });
(async () => {
  try {
    await loadLibrary();
    const requested = new URLSearchParams(location.search).get('project');
    if (library.length) await selectProject(library.find(item => item.id === requested)?.id || library[0].id);
  } catch (error) { notice(error.message); }
  setInterval(async () => {
    if (busy) return;
    try {
      await loadLibrary();
      const current = library.find(item => item.id === projectId);
      if (!book || book.id !== projectId || book.segments.some(active) || exportActive() || analyzing() ||
          current?.queued || current?.completed !== ready(book.segments) || current?.export_state !== book.export_state) await refresh();
    } catch (error) { notice(error.message); }
  }, 3000);
})();
