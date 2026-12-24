"use strict";
const $ = (id) => document.getElementById(id);
let library = [],
  engines = [],
  speeds = [],
  book = null,
  chapterId = null,
  clipId = null;
let dirty = false,
  busy = false,
  refreshBusy = false;
let projectId = null;
/* Directing pipeline (openspec studio-directing-pipeline): the stepper
   replaces the tab bar; per-step status comes from the server-computed
   GET /api/studio/projects/{id}/pipeline endpoint. */
const PIPELINE_STEPS = [
  "book",
  "cast",
  "voices",
  "direction",
  "review",
  "sound",
  "render",
];
const LEGACY_VIEWS = {
  script: "book",
  cast: "cast",
  sound: "sound",
  export: "render",
};
let currentStep = "book",
  pipeline = null,
  pipelineBusy = false,
  editingProject = null,
  libraryKey = "";
let directionProviders = [];
const api = async (path, body, raw = false, method = "POST") => {
  const options =
    body === undefined
      ? {}
      : {
          method,
          headers: {
            "X-TTS-Admin": "1",
            "Content-Type": raw
              ? "application/octet-stream"
              : "application/json",
          },
          body: raw ? body : JSON.stringify(body),
        };
  const response = await fetch("/api/studio" + path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Request failed");
  return result;
};
const notice = (message) => {
  const box = $("editor-view").hidden ? $("project-list-notice") : $("notice");
  box.textContent = message;
  box.hidden = !message;
};
const element = (tag, text, cls) => {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (cls) node.className = cls;
  return node;
};
const duration = (seconds) => {
  if (!Number.isFinite(seconds)) return "—";
  const n = Math.round(seconds);
  if (n >= 3600)
    return Math.floor(n / 3600) + "h " + Math.floor((n % 3600) / 60) + "m";
  if (n >= 60) return Math.floor(n / 60) + "m " + (n % 60) + "s";
  return n + "s";
};
const sum = (items, field) =>
  items.reduce((total, item) => total + (item[field] || 0), 0);
const ready = (items) =>
  items.filter((item) => item.state === "completed").length;
const active = (clip) => ["queued", "rendering"].includes(clip.state);
const selected = () => book?.segments.find((clip) => clip.id === clipId);
const chapterClips = () =>
  book?.segments.filter((clip) => clip.chapter_id === chapterId) || [];
const exportActive = () => ["queued", "exporting"].includes(book?.export_state);
const analyzing = () => book?.production?.analysis_state === "analyzing";
let productionSignature = "",
  soundDirty = false;
const options = (select, values, desired) => {
  select.replaceChildren(
    ...values.map((value) => {
      const option = element(
        "option",
        typeof value === "string" ? value : value.label,
      );
      option.value = typeof value === "string" ? value : value.id;
      if (typeof value === "object" && value.disabled) option.disabled = true;
      return option;
    }),
  );
  if (
    desired !== undefined &&
    [...select.options].some((option) => option.value === String(desired))
  )
    select.value = desired;
};
function fillPoster(box, item) {
  const linked = Boolean(item && item.has_cover && item.book_id != null);
  box.className = linked ? "book-poster" : "book-poster placeholder";
  box.setAttribute("aria-hidden", "true");
  box.replaceChildren();
  if (linked) {
    const img = element("img");
    img.src = "/api/books/" + item.book_id + "/cover";
    img.alt = "";
    img.loading = "lazy";
    box.append(img);
  } else {
    box.append(AppUI.icon("book"));
  }
}
function drawLibrary() {
  if (projectId || editingProject) return;
  const search = $("project-search").value.toLowerCase().trim(),
    filter = $("project-filter").value;
  const items = library.filter(
    (item) =>
      (filter === "all" ||
        (filter === "archived") === Boolean(item.archived)) &&
      [item.title, item.author].join(" ").toLowerCase().includes(search),
  );
  const signature = JSON.stringify([items, search, filter]);
  if (libraryKey === signature) return;
  libraryKey = signature;
  const body = $("project-rows");
  body.replaceChildren();
  for (const item of items) {
    const row = element("tr"),
      details = element("td"),
      title = element("a", item.title, "job-name project-link");
    title.href = "/studio?project=" + item.id;
    const text = element("div", undefined, "project-cell-text");
    text.append(
      title,
      element("span", item.author || "Audiobook project", "job-metadata"),
    );
    const cell = element("div", undefined, "project-cell"),
      poster = element("div");
    fillPoster(poster, item);
    cell.append(poster, text);
    details.append(cell);
    const production = element("td");
    production.dataset.label = "Production progress";
    const status = item.archived
      ? "Archived"
      : item.export_state === "ready"
        ? "Exported"
        : item.queued
          ? "Rendering"
          : item.completed === item.total
            ? "Ready to export"
            : "Draft";
    const tone = item.archived
      ? "archived"
      : item.export_state === "ready"
        ? "completed"
        : item.queued
          ? "running"
          : "draft";
    const progress = element("progress");
    progress.max = item.total || 1;
    progress.value = item.completed;
    production.append(
      AppUI.statusBadge(status, tone),
      progress,
      element(
        "span",
        AppUI.number(item.completed) +
          " / " +
          AppUI.number(item.total) +
          " clips",
        "job-metadata",
      ),
    );
    const audio = element("td", duration(item.duration));
    audio.dataset.label = "Audio duration";
    const actions = element("td"),
      buttons = element("div", undefined, "row-actions");
    const open = element("a", undefined, "mini");
    open.href = title.href;
    open.append(AppUI.icon("arrow-right"), document.createTextNode("Open"));
    buttons.append(open);
    const editing = element("button", undefined, "mini");
    editing.type = "button";
    editing.append(AppUI.icon("edit"), document.createTextNode("Edit"));
    const archive = element("button", undefined, "mini");
    archive.type = "button";
    archive.append(
      AppUI.icon("archive"),
      document.createTextNode(item.archived ? "Restore" : "Archive"),
    );
    const locked =
      item.queued > 0 || ["queued", "exporting"].includes(item.export_state);
    editing.disabled = locked || item.archived;
    archive.disabled = locked;
    editing.onclick = () => editProject(item, row);
    archive.onclick = () =>
      action(async () => {
        await api("/projects/" + item.id + "/archive", {
          archived: !item.archived,
        });
        libraryKey = "";
        notice(item.archived ? "Project restored." : "Project archived.");
      });
    buttons.append(editing, archive);
    actions.append(buttons);
    row.append(details, production, audio, actions);
    body.append(row);
  }
  if (!items.length) {
    const row = element("tr"),
      cell = element(
        "td",
        search
          ? "No matching projects."
          : filter === "archived"
            ? "No archived projects."
            : "No audiobook projects yet. Create one to begin.",
        "empty",
      );
    cell.colSpan = 4;
    row.append(cell);
    body.append(row);
  }
  $("projects-summary").textContent =
    AppUI.number(items.length) +
    " of " +
    AppUI.number(library.length) +
    " projects";
}
function editProject(item, row) {
  if (editingProject) return;
  editingProject = item.id;
  const editRow = element("tr", undefined, "inline-edit-row"),
    cell = element("td");
  cell.colSpan = 4;
  const form = element("form", undefined, "project-edit-form"),
    fields = element("div", undefined, "fields");
  const title = element("input"),
    author = element("input"),
    t = element("label", "Project title"),
    a = element("label", "Author");
  title.value = item.title;
  title.required = true;
  title.maxLength = 300;
  author.value = item.author;
  author.maxLength = 300;
  t.append(title);
  a.append(author);
  fields.append(t, a);
  const actions = element("div", undefined, "row-actions"),
    save = element("button", "Save", "primary"),
    cancel = element("button", "Cancel", "outline");
  save.type = "submit";
  cancel.type = "button";
  cancel.onclick = () => {
    editingProject = null;
    libraryKey = "";
    drawLibrary();
  };
  actions.append(save, cancel);
  form.append(fields, actions);
  cell.append(form);
  editRow.append(cell);
  row.after(editRow);
  title.focus();
  form.onsubmit = (event) => {
    event.preventDefault();
    action(async () => {
      await api("/projects/" + item.id + "/metadata", {
        title: title.value,
        author: author.value,
      });
      editingProject = null;
      libraryKey = "";
      notice("Project details saved.");
    });
  };
}
async function loadLibrary() {
  const result = await api("/projects");
  library = result.projects;
  engines = result.engines;
  speeds = result.speeds;
  drawLibrary();
}
async function selectProject(id) {
  if (busy) return;
  if (dirty && !window.confirm("Discard unsaved clip edits?")) return;
  projectId = id;
  chapterId = null;
  clipId = null;
  dirty = false;
  productionSignature = "";
  soundDirty = false;
  pipeline = null;
  try {
    await refresh(true);
    drawLibrary();
  } catch (error) {
    notice(error.message);
  }
}
const stepStatus = (id) =>
  (pipeline || []).find((step) => step.id === id) || null;
async function loadPipeline() {
  if (!projectId || pipelineBusy) return;
  const id = projectId;
  pipelineBusy = true;
  try {
    const data = await api("/projects/" + id + "/pipeline");
    if (projectId !== id) return;
    pipeline = Array.isArray(data.steps) ? data.steps : [];
    drawStepper();
  } catch {
    /* keep the last known status; the next refresh retries */
  } finally {
    pipelineBusy = false;
  }
}
function drawStepper() {
  for (const button of document.querySelectorAll("[data-step]")) {
    const id = button.dataset.step,
      status = stepStatus(id),
      state = status ? status.status : "";
    button.classList.toggle("done", state === "done");
    button.classList.toggle("current", state === "current");
    button.classList.toggle("blocked", state === "blocked");
    button.classList.toggle("active", id === currentStep);
    button.disabled = state === "blocked" && id !== currentStep;
    const marker = button.querySelector(".stepper-marker");
    if (marker)
      marker.textContent =
        state === "done" ? "✓" : String(PIPELINE_STEPS.indexOf(id) + 1);
    if (id === currentStep) button.setAttribute("aria-current", "step");
    else button.removeAttribute("aria-current");
    button.title = status && status.hint ? status.hint : "";
  }
  const index = PIPELINE_STEPS.indexOf(currentStep),
    next = PIPELINE_STEPS[index + 1],
    nextStatus = next ? stepStatus(next) : null;
  $("step-back").disabled = index <= 0;
  $("step-next").disabled =
    !next || Boolean(nextStatus && nextStatus.status === "blocked");
  $("step-hint").textContent =
    nextStatus && nextStatus.status === "blocked" ? nextStatus.hint : "";
}
function showStep(step) {
  if (!PIPELINE_STEPS.includes(step)) step = "book";
  currentStep = step;
  for (const panel of document.querySelectorAll("[data-step-panel]"))
    panel.hidden = panel.dataset.stepPanel !== step;
  if (projectId)
    history.replaceState(
      null,
      "",
      "/studio?project=" +
        encodeURIComponent(projectId) +
        (step === "book" ? "" : "&step=" + step),
    );
  if (step === "cast" && projectId && castLoadedFor !== projectId)
    loadCastTable();
  drawStepper();
}
async function refresh(force = false) {
  if (!projectId || refreshBusy) return;
  const id = projectId;
  refreshBusy = true;
  try {
    const next = await api("/projects/" + id);
    if (projectId !== id) return;
    book = next;
    if (!book.chapters.some((chapter) => chapter.id === chapterId))
      chapterId = book.chapters[0]?.id;
    if (!chapterClips().some((clip) => clip.id === clipId)) {
      clipId = chapterClips()[0]?.id;
      force = true;
    }
    drawBook();
    if (force || !dirty) drawInspector(force);
    loadReviewQueue();
    await loadPipeline();
  } finally {
    refreshBusy = false;
  }
}
/* Clip playback: one shared <audio> element per page. Audio is fetched with
   the admin header (a media element cannot send it) and played from a blob
   object URL; starting any playback stops the previous stream. */
let playerAudio = null,
  playerUrl = null,
  playerClipId = null,
  playerMode = null, // "clip" for a single clip, "chapter" for play-all
  playerRest = [],
  playerToken = 0;
const clipById = (id) => book?.segments.find((clip) => clip.id === id);
const playable = (clip) => clip.state === "completed";
const chapterPlaybackActive = () =>
  playerMode === "chapter" &&
  chapterClips().some((clip) => clip.id === playerClipId);
const detachPlayer = () => {
  if (playerAudio) {
    playerAudio.pause();
    playerAudio.removeAttribute("src");
    playerAudio.load();
  }
  if (playerUrl) {
    URL.revokeObjectURL(playerUrl);
    playerUrl = null;
  }
};
const stopPlayback = () => {
  playerToken++;
  playerClipId = null;
  playerMode = null;
  playerRest = [];
  detachPlayer();
  if (book) drawBook();
};
const advancePlayback = () => {
  if (playerMode !== "chapter") return stopPlayback();
  playerRest = playerRest.filter((id) => {
    const clip = clipById(id);
    return clip && playable(clip);
  });
  if (!playerRest.length) return stopPlayback();
  playClip(clipById(playerRest[0]), "chapter", playerRest.slice(1));
};
const ensurePlayer = () => {
  if (playerAudio) return playerAudio;
  const audio = new Audio();
  audio.addEventListener("ended", advancePlayback);
  audio.addEventListener("error", () => {
    if (!playerClipId || !playerUrl) return; // stopped or superseded already
    stopPlayback();
    notice("Audio playback failed.");
  });
  playerAudio = audio;
  return audio;
};
const playClip = async (clip, mode, rest) => {
  if (!clip) return stopPlayback();
  const token = ++playerToken;
  playerMode = mode;
  playerRest = mode === "chapter" ? rest : [];
  detachPlayer();
  playerClipId = clip.id;
  $("clip-audio").pause();
  $("book-audio").pause();
  if (book) drawBook();
  try {
    const response = await fetch("/api/studio/segments/" + clip.id + "/audio", {
      headers: { "X-TTS-Admin": "1" },
    });
    if (token !== playerToken) return;
    if (!response.ok) {
      let message = "Audio is unavailable.";
      try {
        const data = await response.json();
        if (data?.error) message = data.error;
      } catch {
        /* non-JSON error body */
      }
      throw new Error(message);
    }
    const blob = await response.blob();
    if (token !== playerToken) return;
    const url = URL.createObjectURL(blob);
    const audio = ensurePlayer();
    playerUrl = url;
    audio.src = url;
    await audio.play();
  } catch (error) {
    if (token !== playerToken) return;
    stopPlayback();
    notice(error.message);
  }
};
function drawBook() {
  $("projects-view").hidden = true;
  $("editor-view").hidden = false;
  $("workbench").hidden = false;
  showStep(currentStep);
  $("book-title").textContent = book.title;
  $("book-author").textContent = [
    book.author,
    book.chapters.length + " chapters",
  ]
    .filter(Boolean)
    .join(" · ");
  fillPoster($("book-poster"), book);
  const clips = book.segments,
    completed = ready(clips);
  const totalChars = clips.reduce((n, clip) => n + clip.text.length, 0);
  const processedChars = clips.reduce(
    (n, clip) =>
      n +
      clip.text.length *
        (clip.state === "completed"
          ? 1
          : clip.state === "rendering"
            ? (clip.progress || 0) / 100
            : 0),
    0,
  );
  const percent = totalChars
    ? Math.floor((processedChars / totalChars) * 100)
    : 0;
  $("book-clips").textContent = completed + " / " + clips.length;
  $("book-duration").textContent = duration(
    book.export_state === "ready" && Number.isFinite(book.export_duration)
      ? book.export_duration
      : sum(
          clips.filter((c) => c.state === "completed"),
          "duration",
        ),
  );
  $("book-time").textContent = duration(
    sum(
      clips.filter((c) => c.state === "completed"),
      "seconds",
    ),
  );
  $("book-progress").value = percent;
  $("book-percent").textContent = percent + "%";
  const queued = clips.filter(active).length;
  const failed = clips.filter((c) => c.state === "failed").length;
  $("book-status").textContent = book.archived
    ? "Archived project"
    : analyzing()
      ? "Analyzing dialogue and emotions on a worker…"
      : exportActive()
        ? "Assembling audiobook…"
        : book.export_state === "ready"
          ? "Audiobook ready"
          : book.export_state === "failed"
            ? "Export failed · " + (book.export_error || "")
            : queued
              ? queued +
                " clips in queue · " +
                (book.paused
                  ? "Paused"
                  : book.cm5_waiting
                    ? "Waiting for a compatible worker"
                    : "≈ " + duration(book.eta_seconds) + " remaining")
              : failed
                ? failed + " clips failed · retry to continue"
                : completed === clips.length
                  ? "Ready to export"
                  : "Draft";
  $("restore-project").hidden = !book.archived;
  $("render-all").disabled =
    book.archived ||
    busy ||
    analyzing() ||
    exportActive() ||
    !clips.some((c) => ["draft", "failed", "cancelled"].includes(c.state));
  $("suggest").disabled =
    book.archived || busy || analyzing() || exportActive();
  $("render-chapter").disabled =
    book.archived ||
    busy ||
    analyzing() ||
    exportActive() ||
    !chapterClips().some((c) =>
      ["draft", "failed", "cancelled"].includes(c.state),
    );
  if (!clipId) $("render-clip").disabled = true;
  $("play-chapter").disabled = !chapterClips().some(
    (c) => c.state === "completed",
  );
  const playChapter = $("play-chapter");
  if (chapterPlaybackActive())
    playChapter.replaceChildren(document.createTextNode("■ Stop"));
  else
    playChapter.replaceChildren(
      AppUI.icon("play"),
      document.createTextNode("Play"),
    );
  $("cancel").disabled = busy || (!queued && !exportActive());
  $("export").disabled =
    book.archived ||
    busy ||
    analyzing() ||
    completed !== clips.length ||
    !["draft", "failed"].includes(book.export_state);
  $("export-description").textContent =
    book.export_state === "ready"
      ? "The audiobook is ready. Listen below or download the M4B file."
      : exportActive()
        ? "Assembling chapters and soundtrack…"
        : completed !== clips.length
          ? AppUI.number(completed) +
            " of " +
            AppUI.number(clips.length) +
            " clips rendered. Complete the remaining clips before exporting."
          : book.export_error ||
            "All clips are ready. Export the chaptered audiobook.";
  $("download").hidden = book.export_state !== "ready";
  $("download").href = "/api/studio/projects/" + book.id + "/audio";
  $("book-preview").hidden = book.export_state !== "ready";
  const audio = $("book-audio");
  if (book.export_state === "ready") {
    if (audio.getAttribute("src") !== $("download").getAttribute("href"))
      audio.setAttribute("src", $("download").getAttribute("href"));
  } else if (audio.hasAttribute("src")) {
    audio.pause();
    audio.removeAttribute("src");
    audio.load();
  }
  drawProduction();
  $("chapter-count").textContent = book.chapters.length;
  options(
    $("chapter-select"),
    book.chapters.map((chapter) => ({
      id: chapter.id,
      label: chapter.title || "Chapter " + (chapter.ordinal + 1),
    })),
    chapterId,
  );
  drawDirectionScope();
  $("chapters").replaceChildren(
    ...book.chapters.map((chapter) => {
      const items = clips.filter((c) => c.chapter_id === chapter.id);
      const button = element(
        "button",
        undefined,
        "chapter-card" + (chapter.id === chapterId ? " selected" : ""),
      );
      const p = element("progress");
      p.max = items.length;
      p.value = ready(items);
      button.append(
        element("strong", chapter.title || "Chapter " + (chapter.ordinal + 1)),
        element("small", ready(items) + " / " + items.length + " ready"),
        p,
      );
      button.onclick = () => {
        if (dirty && !window.confirm("Discard unsaved clip edits?")) return;
        chapterId = chapter.id;
        clipId = chapterClips()[0]?.id;
        dirty = false;
        drawBook();
        drawInspector(true);
      };
      return button;
    }),
  );
  const chapter = book.chapters.find((c) => c.id === chapterId);
  $("chapter-title").textContent = chapter?.title || "Chapter";
  const scopeClip = selected();
  $("render-scope-note").textContent =
    "Render chapter: " +
    (chapter?.title || "—") +
    " · Render clip: " +
    (scopeClip ? "clip " + (scopeClip.ordinal + 1) : "—") +
    " (chapter and clip are selected in step 1, Book & chapters).";
  $("chapter-summary").textContent =
    chapterClips().length +
    " clips · " +
    duration(sum(chapterClips(), "duration"));
  $("clips").replaceChildren(
    ...chapterClips().map((clip) => {
      const button = element(
        "button",
        undefined,
        "clip-card" +
          (clip.id === clipId || clip.id === playerClipId ? " selected" : ""),
      );
      const top = element("div", undefined, "clip-top");
      let status = clip.state;
      if (clip.state === "rendering")
        status += " · " + (clip.progress || 0) + "%";
      const meta = element("span", undefined, "row-actions");
      meta.append(element("span", status, "clip-state " + clip.state));
      const review = reviewFor(clip);
      if (review && review.status !== "confirmed")
        meta.append(
          element(
            "span",
            review.status === "corrected" ? "corrected" : "review",
            "state-badge " +
              (review.status === "corrected"
                ? "state-completed"
                : "state-queued"),
          ),
        );
      const play = element("button", undefined, "mini");
      play.type = "button";
      play.disabled = !playable(clip) && clip.id !== playerClipId;
      if (clip.id === playerClipId) {
        play.append(document.createTextNode("■"));
        play.setAttribute("aria-label", "Stop playback");
      } else {
        play.append(AppUI.icon("play"));
        play.setAttribute("aria-label", "Play clip " + (clip.ordinal + 1));
      }
      play.onclick = (event) => {
        event.stopPropagation();
        if (playerClipId === clip.id) stopPlayback();
        else playClip(clip, "clip", []);
      };
      meta.append(play);
      top.append(
        element(
          "span",
          String(clip.ordinal + 1).padStart(2, "0") +
            " · " +
            (clip.speaker || "Narrator"),
          "clip-name",
        ),
        meta,
      );
      const excerpt = element(
        "p",
        clip.text.length > 420 ? clip.text.slice(0, 420) + "…" : clip.text,
      );
      const tagText = (clip.tag_text || "").trim();
      const tagNote =
        tagText &&
        element(
          "p",
          "tag: " +
            (tagText.length > 240 ? tagText.slice(0, 240) + "…" : tagText),
          "engine-hint",
        );
      const bottom = element("div", undefined, "clip-bottom");
      bottom.append(
        element(
          "span",
          clip.prefs.voice +
            " · " +
            clip.prefs.style +
            (clip.effect && clip.effect !== "none" ? " · " + clip.effect : ""),
        ),
        element(
          "span",
          clip.duration ? duration(clip.duration) : clip.text.length + " chars",
        ),
      );
      button.append(top, excerpt, ...(tagNote ? [tagNote] : []), bottom);
      button.onclick = () => {
        if (clipId === clip.id) {
          if (matchMedia("(max-width: 760px)").matches)
            $("clip-inspector").scrollIntoView({ block: "start" });
          return;
        }
        if (dirty && !window.confirm("Discard unsaved clip edits?")) return;
        clipId = clip.id;
        dirty = false;
        drawBook();
        drawInspector(true);
        if (matchMedia("(max-width: 760px)").matches)
          $("clip-inspector").scrollIntoView({ block: "start" });
      };
      return button;
    }),
  );
}
function drawProduction() {
  const p = book.production;
  if (!p) return;
  const locked =
    book.archived ||
    busy ||
    analyzing() ||
    exportActive() ||
    book.segments.some(active);
  $("direction-summary").textContent = analyzing()
    ? "Analyzing dialogue and scenes…"
    : p.error
      ? p.error
      : p.analyzer
        ? p.analyzer +
          " · " +
          p.model_groups +
          "/" +
          p.dialogue_groups +
          " dialogue groups attributed by model · " +
          book.segments.filter((c) => c.effect !== "none").length +
          " effects"
        : "Direct a draft to detect characters, emotions and scenes.";
  const warnings = p.cast_warnings || [];
  if (warnings.length) {
    $("direction-summary").textContent +=
      " · ⚠ pinned voice offline for: " + warnings.join(", ") + " (plan voice used)";
  }
  $("direction-force-label").hidden = p.analysis_state !== "ready";
  const signature = JSON.stringify([book.id, p.cast, book.cast_mapping, locked]);
  if (signature !== productionSignature) {
    productionSignature = signature;
    /* Voice mapping rows: segment speakers plus extracted cast characters
       (book.cast_mapping) so every cast row can be mapped before direction. */
    const roles = p.cast.map((role) => ({ ...role, castOnly: false }));
    const known = new Set(roles.map((role) => role.name));
    const fallback =
      p.cast.find((role) => role.name === "Narrator") || p.cast[0] || null;
    for (const entry of Array.isArray(book.cast_mapping)
      ? book.cast_mapping
      : []) {
      if (!entry.name || known.has(entry.name)) continue;
      known.add(entry.name);
      roles.push({
        name: entry.name,
        engine: entry.mapped ? entry.engine : fallback?.engine,
        voice: entry.mapped ? entry.voice : fallback?.voice,
        speed: entry.mapped ? entry.speed : fallback?.speed,
        clips: 0,
        mixed: false,
        pinned: Boolean(entry.mapped),
        castOnly: true,
        mapped: Boolean(entry.mapped),
      });
    }
    $("cast-list").replaceChildren(
      ...roles.map((role) => {
        const row = element("div", undefined, "cast-row");
        const label = element("div");
        label.append(
          element("strong", role.name),
          element(
            "small",
            role.castOnly
              ? role.mapped
                ? "cast character · voice mapped"
                : "cast character · no voice mapped yet"
              : role.clips +
                  " clips" +
                  (role.mixed ? " · mixed voices" : "") +
                  (role.pinned ? " · 📌 pinned" : ""),
          ),
        );
        const eng = element("select"),
          voice = element("select"),
          speed = element("select");
        eng.setAttribute("aria-label", role.name + " engine");
        voice.setAttribute("aria-label", role.name + " voice");
        speed.setAttribute("aria-label", role.name + " speed");
        options(
          eng,
          engines.map((e) => ({ id: e.id, label: e.name + " · " + e.backend })),
          role.engine,
        );
        const update = (desired, desiredSpeed) => {
          const selectedEngine = engines.find((e) => e.id === eng.value);
          options(
            voice,
            catalogVoiceOptions(eng.value, selectedEngine?.voices || []),
            desired,
          );
          options(
            speed,
            (selectedEngine?.speeds || speeds).map((s) => ({
              id: s,
              label: s.toFixed(1) + "×",
            })),
            desiredSpeed ?? 1,
          );
        };
        update(role.voice, role.speed);
        eng.onchange = () => update();
        const apply = element("button", "Apply", "outline");
        apply.type = "button";
        apply.onclick = () =>
          action(async () => {
            await api("/projects/" + book.id + "/cast", {
              speaker: role.name,
              engine: eng.value,
              voice: voice.value,
              speed: Number(speed.value),
            });
            $("clip-form").dataset.clip = "";
          });
        for (const control of [eng, voice, speed, apply])
          control.disabled = locked;
        row.append(label, eng, voice, speed, apply);
        return row;
      }),
    );
  }
  if (!soundDirty) {
    $("sound-enabled").checked = p.sound.enabled;
    for (const key of ["music", "ambience", "effect"])
      $(key + "-level").value = Math.round(p.sound[key] * 100);
    drawSoundLevels();
  }
  for (const id of [
    "sound-enabled",
    "music-level",
    "ambience-level",
    "effect-level",
    "save-sound",
  ])
    $(id).disabled = locked;
}
function drawSoundLevels() {
  for (const key of ["music", "ambience", "effect"])
    $(key + "-value").textContent = $(key + "-level").value + "%";
}
function voiceOptions(prefs = {}) {
  const engine = engines.find((e) => e.id === $("engine").value);
  if (!engine) return;
  const voices = engine.voices || [];
  options($("voice"), voices.length ? voices : [NO_VOICES_HINT], prefs.voice);
  options($("style"), engine.styles, prefs.style);
  options(
    $("speed"),
    (engine.speeds || speeds).map((speed) => ({
      id: speed,
      label: speed.toFixed(1) + "×",
    })),
    prefs.speed ?? Number($("speed").value || 1),
  );
  $("engine-hint").textContent =
    engine.backend === "CUDA"
      ? "Jetson CUDA · streaming"
      : engine.backend.includes("NPU")
        ? engine.backend + " · streaming"
        : /-cm5-/.test(engine.id)
          ? "RK3588 CPU · streaming"
          : "Jetson CPU · streaming";
}
/* Prosody toolbar (OpenSpec liltts-prosody-controls Phase C). Reference
   semantics: sandbox-ref/gaps.md "Prosody controls". Preset texts are the
   reference sandbox EXAMPLES (ui-script-deployed.js lines 5-22): homograph
   pair, laughter, tempo demo with two [speed] tags. Author stress marks use
   U+0301 (combining acute) immediately after the stressed vowel. */
const PROSODY_ACUTE = "\u0301";
const PROSODY_VOWELS = new Set([..."аеєиіїоуюяАЕЄИІЇОУЮЯ"]);
const PROSODY_PRESETS = {
  homograph: "За́мок на горі зачинили на новий замо́к.",
  laughter:
    "Ой, не можу, ха-ха-ха! Ти бачив, як наш кіт злякався огірка? Він підстрибнув аж до стелі, ха-ха.",
  tempo:
    "[speed=0.6]Спочатку все було спокійно: ми неквапно йшли засніженим лісом, слухали тишу і роздивлялися сліди на снігу́.[/speed] [speed=1.7]А потім хтось глянув на годинник і зрозумів, що потяг відходить за десять хвилин, тож ми схопили наплічники й щодуху помчали на станцію![/speed]",
};

function prosodyHint(message) {
  $("prosody-hint").textContent = message || "";
}

/* Mark the clip dirty so the existing save flow (clip-form submit / queue)
   picks the text up — no parallel save path. */
function prosodyDirty() {
  prosodyHint("");
  dirty = true;
  drawInspector();
}

function drawInspector(force = false) {
  const clip = selected();
  if (!clip) return;
  const locked =
    book.archived || active(clip) || analyzing() || exportActive() || busy;
  $("clip-position").textContent =
    "Clip " + (clip.ordinal + 1) + " · " + clip.state;
  if (force || $("clip-form").dataset.clip !== clip.id) {
    $("clip-form").dataset.clip = clip.id;
    $("speaker").value = clip.speaker;
    $("clip-text").value = clip.text;
    options(
      $("engine"),
      engines.map((e) => ({ id: e.id, label: e.name + " · " + e.backend })),
      clip.prefs.engine,
    );
    voiceOptions(clip.prefs);
    dirty = false;
    $("detected-emotion").textContent =
      "Detected emotion · " +
      (clip.emotion || "neutral") +
      " · " +
      (clip.direction_method || "manual");
    $("ambient").value = clip.ambient;
    $("effect").value = clip.effect;
    $("offset").value = clip.offset_ms;
  }
  for (const id of [
    "speaker",
    "clip-text",
    "engine",
    "voice",
    "style",
    "speed",
    "save",
    "prosody-stress",
    "prosody-tempo",
    "prosody-tempo-insert",
  ])
    $(id).disabled = locked;
  for (const button of document.querySelectorAll("[data-prosody-preset]"))
    button.disabled = locked;
  $("render-clip").disabled = locked || (clip.state === "completed" && !dirty);
  $("save").disabled = locked || !dirty;
  for (const id of ["ambient", "effect", "offset", "save-cue"])
    $(id).disabled = locked || book.segments.some(active);
  $("preview").hidden = clip.state !== "completed";
  $("clip-feedback").textContent =
    clip.error ||
    (dirty
      ? "Unsaved changes"
      : clip.state === "rendering"
        ? "Generating speech…"
        : "");
  if (clip.state === "completed") {
    const src = "/api/studio/segments/" + clip.id + "/audio";
    if ($("clip-audio").getAttribute("src") !== src) $("clip-audio").src = src;
    $("preview-meta").textContent =
      duration(clip.duration) +
      " audio · " +
      duration(clip.seconds) +
      " generation";
  } else if ($("clip-audio").hasAttribute("src")) {
    $("clip-audio").pause();
    $("clip-audio").removeAttribute("src");
    $("clip-audio").load();
  }
}
async function action(callback) {
  if (busy) return;
  busy = true;
  notice("");
  try {
    await callback();
  } catch (error) {
    notice(error.message);
  } finally {
    busy = false;
    try {
      await loadLibrary();
      await refresh();
    } catch (error) {
      notice(error.message);
    }
  }
}
async function save() {
  const clip = selected();
  if (!dirty || !clip) return;
  await api("/segments/" + clip.id, {
    text: $("clip-text").value,
    speaker: $("speaker").value,
    prefs: {
      engine: $("engine").value,
      voice: $("voice").value,
      style: $("style").value,
      speed: Number($("speed").value),
      format: "wav",
    },
  });
  dirty = false;
}
const queue = (scope) =>
  action(async () => {
    if (dirty) await save();
    await api("/projects/" + projectId + "/render", scope);
  });
$("render-all").onclick = () => queue({});

/* Direction providers: cloud/local model choice with purpose + side-by-side compare */
async function loadDirectionProviders() {
  try {
    const data = await api("/direction/providers");
    directionProviders = data.providers || [];
    const select = $("direction-provider");
    options(
      select,
      directionProviders.map((provider) => ({
        id: provider.id,
        label: provider.label + (provider.available ? "" : " (unavailable)"),
      })),
      directionProviders.find((provider) => provider.available)?.id || "rules",
    );
    [...select.options].forEach((option) => {
      const provider = directionProviders.find((item) => item.id === option.value);
      option.disabled = !provider?.available;
    });
    drawDirectionProvider();
  } catch (error) {
    $("direction-purpose").textContent = error.message;
  }
}
function drawDirectionProvider() {
  const provider = directionProviders.find(
    (item) => item.id === $("direction-provider").value,
  );
  $("direction-purpose").textContent = provider
    ? provider.purpose + (provider.error ? " (" + provider.error + ")" : "")
    : "";
  const models = provider?.models || [];
  const modelSelect = $("direction-model");
  options(
    modelSelect,
    models.map((model) => ({ id: model.id, label: model.label || model.id })),
    models[0]?.id,
  );
  modelSelect.disabled = models.length === 0;
  drawDirectionScope();
}
function drawDirectionScope() {
  if (!book) return;
  const select = $("direction-scope");
  const desired = select.value;
  options(
    select,
    [
      { id: "", label: "Whole book" },
      ...book.chapters.map((chapter) => ({
        id: chapter.id,
        label: chapter.title || "Chapter " + (chapter.ordinal + 1),
      })),
    ],
    desired,
  );
}
function directionRun(provider) {
  const model = $("direction-model").value;
  return { provider, ...(provider !== "rules" && model ? { model } : {}) };
}
function drawCompare(result) {
  const box = $("direction-compare-results");
  box.hidden = false;
  const runs = result.runs || [];
  const pct = (value) =>
    value === null || value === undefined ? "—" : `${Math.round(value * 100)}%`;
  const summary = element("div", undefined, "direction-run-summary");
  for (const run of runs) {
    const row = element("div", undefined, "muted");
    row.append(
      element(
        "span",
        run.ok
          ? `${run.provider}${run.model ? "/" + run.model : ""}: ` +
              `${run.model_groups} model groups, ${run.wall_seconds.toFixed(1)}s`
          : `${run.provider}: failed — ${run.error}`,
      ),
    );
    if (run.scores) {
      const s = run.scores;
      row.append(
        element(
          "span",
          ` · acc ${pct(s.speaker_accuracy)} · cast ${pct(s.cast_consistency)}` +
            ` · gender ${pct(s.gender_mapping_correctness)} · emotion ${pct(s.emotion_accuracy)}`,
        ),
      );
    }
    if (run.scores_error) {
      row.append(element("span", ` · scoring failed: ${run.scores_error}`));
    }
    if (run.ok) {
      for (const scope of ["book", "global"]) {
        const button = element("button", `Promote ${scope}`, "outline");
        button.type = "button";
        button.onclick = () =>
          action(async () => {
            await api(`/projects/${projectId}/direction/promote`, {
              provider: run.provider,
              ...(run.model ? { model: run.model } : {}),
              scope,
            });
            notice(
              `Promoted ${run.provider}${run.model ? "/" + run.model : ""} as ${scope} default.`,
            );
          });
        row.append(button);
      }
    }
    summary.append(row);
  }
  const head = element("tr");
  ["Clip", "Text", "Reference", ...runs.map((run) => run.provider + (run.model ? "/" + run.model : "")), ""].forEach(
    (label) => head.append(element("th", label)),
  );
  const table = element("table");
  table.append(head);
  (result.side_by_side || []).forEach((row) => {
    const tr = element("tr");
    tr.append(element("td", row.clip));
    tr.append(element("td", row.text));
    tr.append(element("td", row.reference_speaker));
    (row.providers || []).forEach((provider) =>
      tr.append(element("td", provider.speaker || "—")),
    );
    tr.append(
      element("td", row.agree ? "✓" : "✗", row.agree ? "agree" : "disagree"),
    );
    table.append(tr);
  });
  box.replaceChildren(summary, table);
}
async function loadFixtures() {
  try {
    const data = await api("/direction/fixtures");
    options(
      $("direction-fixture"),
      [
        { id: "", label: "None (side-by-side only)" },
        ...(data.fixtures || []).map((name) => ({ id: name, label: name })),
      ],
      "",
    );
  } catch {
    /* fixtures are optional */
  }
}
$("direction-provider").onchange = drawDirectionProvider;
$("direction-compare").onclick = () =>
  action(async () => {
    const provider = $("direction-provider").value;
    const scope = $("direction-scope").value;
    const fixture = $("direction-fixture").value;
    const runs = [directionRun("rules")];
    if (provider !== "rules") runs.push(directionRun(provider));
    const result = await api("/projects/" + projectId + "/direction/compare", {
      ...(scope ? { chapters: [scope] } : {}),
      ...(fixture ? { fixture } : {}),
      runs,
    });
    drawCompare(result);
  });
$("suggest").onclick = () =>
  action(async () => {
    if (dirty) await save();
    const scope = $("direction-scope").value;
    await api("/projects/" + projectId + "/direct", {
      provider: $("direction-provider").value,
      ...($("direction-model").value
        ? { model: $("direction-model").value }
        : {}),
      ...(scope ? { chapters: [scope] } : {}),
      ...($("direction-force").checked ? { force: true } : {}),
    });
    $("clip-form").dataset.clip = "";
    notice(
      $("direction-force").checked
        ? "Re-direction started. Manual cast edits are preserved; only changed clips will re-render."
        : "Book direction started. Character voices and soundtrack cues will appear when analysis finishes.",
    );
  });
/* Voice casting: catalog, mapping weights, overrides, narrator pin, gender evidence */
let castingCatalog = [],
  castingEngines = [],
  castingDirty = false;
/* Gender rendering: <option> elements cannot show a colored dot, so dropdowns
   use a "● F" / "● M" text prefix (plain name when the catalog does not know
   the gender); the catalog table renders a real dot via .gender-dot. */
let catalogGender = new Map();
const NO_VOICES_HINT = { id: "", label: "no voices in catalog", disabled: true };
const genderPrefix = (gender) =>
  gender === "male" ? "● M " : gender === "female" ? "● F " : "";
const genderDotClass = (gender) =>
  gender === "male" ? " dot-male" : gender === "female" ? " dot-female" : "";
const catalogVoiceOptions = (engineId, voices) =>
  voices.length
    ? voices.map((voice) => ({
        id: voice,
        label:
          genderPrefix(catalogGender.get(engineId + "\u0000" + voice)) + voice,
      }))
    : [NO_VOICES_HINT];
const showCastingError = (message) => {
  const box = $("casting-error");
  box.textContent = message || "";
  box.hidden = !message;
};
const narratorEngineChoices = () => [
  { id: "", label: "Automatic" },
  ...castingEngines.map((id) => ({ id, label: id })),
];
const drawNarratorVoices = (desired) => {
  const engineId = $("casting-narrator-engine").value;
  const entries = engineId
    ? castingCatalog.filter((entry) => entry.engine === engineId)
    : [];
  const voices = entries.map((entry) => ({
    id: entry.voice,
    label: genderPrefix(entry.gender) + entry.voice,
  }));
  const choices = [{ id: "", label: "Automatic" }, ...voices];
  if (engineId && !voices.length) choices.push(NO_VOICES_HINT);
  options(
    $("casting-narrator-voice"),
    choices,
    desired,
  );
};
function drawCastingCatalog() {
  const select = $("casting-catalog-engine"),
    desired = select.value;
  options(
    select,
    [
      { id: "", label: "All engines" },
      ...castingEngines.map((id) => ({ id, label: id })),
    ],
    desired,
  );
  const engine = select.value,
    rows = castingCatalog.filter(
      (entry) => !engine || entry.engine === engine,
    );
  const body = $("casting-catalog-rows");
  body.replaceChildren();
  for (const entry of rows) {
    const row = element("tr"),
      gender = element("td");
    gender.append(
      element("span", undefined, "gender-dot" + genderDotClass(entry.gender)),
      document.createTextNode(entry.gender || "unknown"),
    );
    row.append(
      element("td", entry.engine),
      element("td", entry.voice, "job-name"),
      element("td", entry.language),
      gender,
      element("td", entry.tier == null ? "—" : String(entry.tier)),
    );
    body.append(row);
  }
  if (!rows.length) {
    const row = element("tr"),
      cell = element("td", "No voices match this engine.", "empty");
    cell.colSpan = 5;
    row.append(cell);
    body.append(row);
  }
  $("casting-catalog-count").textContent =
    AppUI.number(rows.length) +
    " of " +
    AppUI.number(castingCatalog.length) +
    " voices";
}
const formatStamp = (value) => {
  if (typeof value === "number" && Number.isFinite(value))
    return AppUI.timestamp(value);
  if (typeof value === "string" && value && !Number.isNaN(Date.parse(value)))
    return AppUI.timestamp(Date.parse(value) / 1000);
  return typeof value === "string" && value ? value : "—";
};
const formatConfidence = (value) => {
  if (value === null || value === undefined || value === "") return "";
  const number = Number(value);
  if (!Number.isFinite(number)) return "";
  return Math.round(number <= 1 ? number * 100 : number) + "%";
};
function drawCastingEvidence(entries) {
  const box = $("casting-evidence");
  if (!entries.length) {
    box.replaceChildren(
      element(
        "p",
        "No gender evidence yet. Direct a book and its cast analysis will appear here.",
        "job-metadata",
      ),
    );
    return;
  }
  box.replaceChildren(
    ...entries.map((entry) => {
      const block = element("div", undefined, "direction-panel"),
        head = element("div");
      head.append(
        element("strong", entry.project_title || entry.project_id || "Project"),
        element(
          "span",
          "Updated " + formatStamp(entry.updated_at),
          "job-metadata",
        ),
      );
      block.append(head);
      for (const role of entry.cast || []) {
        const line = element("div", undefined, "row-actions");
        line.append(
          element("strong", role.name || "—"),
          element(
            "span",
            [role.engine, role.voice].filter(Boolean).join(":") || "—",
            "job-metadata",
          ),
        );
        if (role.gender)
          line.append(element("span", role.gender, "state-badge"));
        if (role.method) line.append(element("span", role.method, "state-badge"));
        const confidence = formatConfidence(role.confidence);
        if (confidence) line.append(element("span", confidence, "state-badge"));
        if (role.conflict)
          line.append(element("span", "conflict", "state-badge state-failed"));
        block.append(line);
      }
      if (!entry.cast?.length)
        block.append(
          element("span", "No cast entries recorded.", "job-metadata"),
        );
      return block;
    }),
  );
}
function prefillCasting(config) {
  const weights = config?.weights || {};
  for (const key of ["tier", "distinct", "gender"]) {
    const value = weights[key];
    $("casting-weight-" + key).value =
      typeof value === "number" && Number.isFinite(value) ? String(value) : "";
  }
  const overrides = config?.overrides;
  $("casting-overrides").value =
    overrides && Object.keys(overrides).length
      ? JSON.stringify(overrides, null, 2)
      : "";
  const pin = config?.narrator || null;
  options(
    $("casting-narrator-engine"),
    narratorEngineChoices(),
    pin?.engine || "",
  );
  drawNarratorVoices(pin?.voice || "");
}
const parseOverrides = (raw) => {
  const text = raw.trim();
  if (!text) return { value: {} };
  let parsed;
  try {
    parsed = JSON.parse(text);
  } catch (error) {
    return { error: "Overrides must be valid JSON — " + error.message };
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed))
    return { error: "Overrides must be a JSON object." };
  for (const key of Object.keys(parsed))
    if (key !== "narrator" && key !== "characters")
      return {
        error:
          "Overrides only support the keys narrator and characters, found: " +
          key +
          ".",
      };
  const pinShape = (value, label) => {
    if (value === undefined || value === null) return "";
    if (!value || typeof value !== "object" || Array.isArray(value))
      return label + " must be a JSON object.";
    for (const key of Object.keys(value))
      if (!["gender", "engine", "voice", "speed"].includes(key))
        return label + " has an unsupported key: " + key + ".";
    const pinned = (key) => value[key] !== undefined && value[key] !== null;
    if (pinned("engine") !== pinned("voice"))
      return label + " must pin both engine and voice, or neither.";
    if (
      value.speed !== undefined &&
      value.speed !== null &&
      !Number.isFinite(Number(value.speed))
    )
      return label + " needs a numeric speed.";
    return "";
  };
  if ("narrator" in parsed) {
    const error = pinShape(parsed.narrator, "The narrator override");
    if (error) return { error };
  }
  if ("characters" in parsed) {
    const characters = parsed.characters;
    if (
      !characters ||
      typeof characters !== "object" ||
      Array.isArray(characters)
    )
      return { error: "characters must map speaker names to JSON objects." };
    for (const [name, value] of Object.entries(characters)) {
      const error = pinShape(value, "The override for " + name);
      if (error) return { error };
    }
  }
  return { value: parsed };
};
const buildCastingPayload = () => {
  const weights = {};
  for (const key of ["tier", "distinct", "gender"]) {
    const raw = $("casting-weight-" + key).value.trim();
    if (!raw) continue;
    const value = Number(raw);
    if (!Number.isFinite(value) || value < 0)
      throw new Error(
        key.charAt(0).toUpperCase() +
          key.slice(1) +
          " weight must be a number of 0 or more.",
      );
    weights[key] = value;
  }
  const overrides = parseOverrides($("casting-overrides").value);
  if (overrides.error) throw new Error(overrides.error);
  const engine = $("casting-narrator-engine").value,
    voice = $("casting-narrator-voice").value;
  if ((engine || voice) && !(engine && voice))
    throw new Error(
      "Pin the narrator with both an engine and a voice, or leave both on Automatic.",
    );
  return {
    weights,
    overrides: overrides.value,
    narrator: engine ? { engine, voice } : null,
  };
};
async function loadCasting() {
  try {
    const data = await api("/casting");
    castingCatalog = Array.isArray(data.catalog)
      ? data.catalog
      : data.catalog?.voices || [];
    castingEngines = data.engines || [];
    catalogGender = new Map(
      castingCatalog.map((entry) => [
        entry.engine + "\u0000" + entry.voice,
        entry.gender,
      ]),
    );
    drawCastingCatalog();
    drawCastingEvidence(data.evidence || []);
    if (!castingDirty) prefillCasting(data.config);
  } catch (error) {
    notice(error.message);
    const row = element("tr"),
      cell = element("td", "Voice catalog is unavailable.", "empty");
    cell.colSpan = 5;
    row.append(cell);
    $("casting-catalog-rows").replaceChildren(row);
  }
}
$("casting-catalog-engine").onchange = () => drawCastingCatalog();
$("casting-narrator-engine").onchange = () => {
  castingDirty = true;
  drawNarratorVoices($("casting-narrator-voice").value);
};
$("casting-form").oninput = () => {
  castingDirty = true;
};
$("casting-form").onsubmit = async (event) => {
  event.preventDefault();
  if (busy) return;
  busy = true;
  showCastingError("");
  try {
    await api("/casting", buildCastingPayload(), false, "PUT");
    castingDirty = false;
    notice("Casting configuration saved.");
    await loadCasting();
  } catch (error) {
    showCastingError(error.message);
  } finally {
    busy = false;
  }
};
/* Engine ignore list: checked engines are hidden from the studio voice
   dropdowns and the casting catalog (PUT saves the full list of checked ids). */
let enginesConfig = null,
  enginesConfigBusy = false;
const showEnginesConfigError = (message) => {
  const box = $("engines-config-error");
  box.textContent = message || "";
  box.hidden = !message;
};
const checkedIgnoreIds = () =>
  [...$("engines-config-rows").querySelectorAll("input:checked")].map(
    (box) => box.dataset.engine,
  );
const drawEnginesHiddenCount = () => {
  const tag = $("engines-hidden-count");
  if (!enginesConfig?.engines?.length) {
    tag.hidden = true;
    return;
  }
  tag.textContent = checkedIgnoreIds().length + " hidden";
  tag.hidden = false;
};
function drawEnginesConfig() {
  const list = enginesConfig?.engines || [],
    body = $("engines-config-rows");
  body.replaceChildren();
  if (!list.length) {
    const row = element("tr"),
      cell = element("td", "No engines registered yet.", "empty");
    cell.colSpan = 3;
    row.append(cell);
    body.append(row);
  }
  for (const engine of list) {
    const row = element("tr"),
      name = element("td"),
      hidden = element("td"),
      box = element("input");
    name.append(
      element("strong", engine.name || engine.id, "job-name"),
      element("span", engine.id, "job-metadata"),
    );
    box.type = "checkbox";
    box.dataset.engine = engine.id;
    box.checked = Boolean(engine.ignored);
    box.setAttribute(
      "aria-label",
      "Hide " + (engine.name || engine.id) + " from dropdowns",
    );
    box.onchange = drawEnginesHiddenCount;
    hidden.append(box);
    row.append(
      name,
      element("td", AppUI.number(engine.voices ?? 0)),
      hidden,
    );
    body.append(row);
  }
  drawEnginesHiddenCount();
}
async function loadEnginesConfig() {
  try {
    enginesConfig = await api("/engines/config");
    showEnginesConfigError("");
    drawEnginesConfig();
  } catch (error) {
    showEnginesConfigError(error.message);
  }
}
$("engines-config-form").onsubmit = async (event) => {
  event.preventDefault();
  if (enginesConfigBusy) return;
  enginesConfigBusy = true;
  $("engines-config-save").disabled = true;
  showEnginesConfigError("");
  try {
    await api(
      "/engines/config",
      { ignorelist: checkedIgnoreIds() },
      false,
      "PUT",
    );
    notice("Engine visibility saved.");
    await loadEnginesConfig();
    await loadCasting();
  } catch (error) {
    showEnginesConfigError(error.message);
  } finally {
    enginesConfigBusy = false;
    $("engines-config-save").disabled = false;
  }
};
/* Book-level cast table: extraction, editing and staleness */
let castRows = [],
  castStale = false,
  castLoadedFor = null,
  castDirty = false,
  castExtracting = false;
const showCastTableError = (message) => {
  const box = $("cast-table-error");
  box.textContent = message || "";
  box.hidden = !message;
};
const castField = (index, field) =>
  document.querySelector(
    '#cast-table-rows [data-index="' + index + '"][data-field="' + field + '"]',
  );
const buildCastRows = () =>
  castRows.map((row, index) => ({
    ...row,
    aliases: (castField(index, "aliases")?.value ?? "")
      .split(",")
      .map((alias) => alias.trim())
      .filter(Boolean),
    gender: castField(index, "gender")?.value || "unknown",
    age: castField(index, "age")?.value || "unknown",
    prominence: castField(index, "prominence")?.value || "minor",
    description: castField(index, "description")?.value ?? "",
  }));
function drawCastTable(data, withRows = true) {
  castStale = Boolean(data?.stale);
  $("cast-table-stale").hidden = !castStale;
  const meta = data?.meta || null;
  $("cast-table-meta").textContent = meta
    ? "Extracted " +
      formatStamp(meta.extracted_at) +
      " · provider " +
      (meta.provider || "—") +
      (meta.model ? " · model " + meta.model : "")
    : "";
  $("cast-table-meta").hidden = !meta;
  if (!withRows) return;
  if (!$("cast-model").value) $("cast-model").value = meta?.model || "";
  castRows = Array.isArray(data?.rows) ? data.rows : [];
  const body = $("cast-table-rows");
  if (!castRows.length) {
    const row = element("tr"),
      cell = element(
        "td",
        "No cast table yet. Run Extract cast to detect this book's characters.",
        "empty",
      );
    cell.colSpan = 7;
    row.append(cell);
    body.replaceChildren(row);
    return;
  }
  body.replaceChildren(
    ...castRows.map((entry, index) => {
      const label = entry.name || "Character";
      const textInput = (field, value, maxlength) => {
        const input = element("input");
        input.value = value == null ? "" : String(value);
        if (maxlength) input.maxLength = maxlength;
        input.setAttribute("aria-label", label + " " + field);
        input.dataset.field = field;
        input.dataset.index = index;
        return input;
      };
      const pickSelect = (field, values, value, fallback) => {
        const select = element("select");
        select.setAttribute("aria-label", label + " " + field);
        options(select, values, values.includes(value) ? value : undefined);
        if (!values.includes(value)) select.value = fallback;
        select.dataset.field = field;
        select.dataset.index = index;
        return select;
      };
      const cell = (field, control) => {
        const td = element("td");
        if (field) td.dataset.label = field;
        td.append(control);
        return td;
      };
      const nameCell = element("td");
      nameCell.append(element("strong", entry.name || "—"));
      if (entry.sample_quote)
        nameCell.append(element("small", entry.sample_quote, "job-metadata"));
      const confidenceCell = element("td");
      const confidence = formatConfidence(entry.confidence);
      if (confidence)
        confidenceCell.append(element("span", confidence, "state-badge"));
      confidenceCell.append(
        element("span", entry.source || "—", "job-metadata"),
      );
      const row = element("tr");
      row.append(
        nameCell,
        cell(
          "Aliases",
          textInput("aliases", (entry.aliases || []).join(", "), 300),
        ),
        cell(
          "Gender",
          pickSelect(
            "gender",
            ["male", "female", "unknown"],
            entry.gender,
            "unknown",
          ),
        ),
        cell(
          "Age",
          pickSelect(
            "age",
            ["child", "young", "adult", "mature", "unknown"],
            entry.age,
            "unknown",
          ),
        ),
        cell(
          "Prominence",
          pickSelect(
            "prominence",
            ["main", "secondary", "minor"],
            entry.prominence,
            "minor",
          ),
        ),
        cell("Description", textInput("description", entry.description, 300)),
        confidenceCell,
      );
      return row;
    }),
  );
}
async function loadCastTable() {
  if (!projectId) return;
  const id = projectId,
    force = castLoadedFor !== id;
  try {
    const data = await api("/projects/" + id + "/cast");
    if (projectId !== id) return;
    castLoadedFor = id;
    if (force) castDirty = false;
    drawCastTable(data, force || !castDirty);
  } catch (error) {
    showCastTableError(error.message);
  }
}
$("cast-table-form").oninput = () => {
  castDirty = true;
};
$("cast-table-form").onsubmit = async (event) => {
  event.preventDefault();
  if (busy || castExtracting) return;
  busy = true;
  showCastTableError("");
  try {
    await api(
      "/projects/" + projectId + "/cast",
      { rows: buildCastRows() },
      false,
      "PUT",
    );
    castDirty = false;
    notice("Cast table saved.");
    await loadCastTable();
    await loadPipeline();
  } catch (error) {
    showCastTableError(error.message);
  } finally {
    busy = false;
  }
};
$("cast-extract").onclick = () => {
  if (castExtracting) return;
  if (
    castRows.length &&
    !castStale &&
    !window.confirm(
      "Re-extracting replaces the saved cast table with freshly extracted data. Continue?",
    )
  )
    return;
  const id = projectId,
    provider = $("cast-provider").value,
    model = $("cast-model").value.trim(),
    note = $("cast-extract-note");
  castExtracting = true;
  $("cast-extract").disabled = true;
  $("cast-save").disabled = true;
  note.hidden = false;
  showCastTableError("");
  (async () => {
    try {
      await api("/projects/" + id + "/cast/extract", {
        provider,
        ...(model ? { model } : {}),
      });
      if (projectId !== id) return;
      castDirty = false;
      notice("Cast extracted.");
      await loadCastTable();
      await loadPipeline();
    } catch (error) {
      showCastTableError(error.message);
    } finally {
      castExtracting = false;
      $("cast-extract").disabled = false;
      $("cast-save").disabled = false;
      note.hidden = true;
    }
  })();
};
/* Review queue: attribution items below the confidence threshold */
let reviewItems = [],
  reviewThreshold = 0.5,
  reviewLoadedFor = null,
  reviewSignature = "";
const reviewFor = (clip) =>
  reviewItems.find(
    (item) =>
      String(item.chapter_id) === String(clip.chapter_id) &&
      String(item.source_id) === String(clip.id),
  );
const lowConfidence = (item) => {
  if (
    item.confidence === null ||
    item.confidence === undefined ||
    item.confidence === ""
  )
    return false;
  const number = Number(item.confidence);
  return Number.isFinite(number) && number < reviewThreshold;
};
async function loadReviewQueue() {
  if (!projectId) return;
  const id = projectId;
  try {
    const data = await api("/projects/" + id + "/review");
    if (projectId !== id) return;
    reviewItems = Array.isArray(data.items) ? data.items : [];
    const threshold = Number(data.threshold);
    if (Number.isFinite(threshold)) reviewThreshold = threshold;
    reviewLoadedFor = id;
    const signature = JSON.stringify([reviewItems, reviewThreshold]);
    if (signature === reviewSignature) return;
    reviewSignature = signature;
    drawReviewQueue();
    if (book && book.id === id && !$("editor-view").hidden) drawBook();
  } catch (error) {
    if (projectId !== id || reviewLoadedFor === id) return;
    reviewLoadedFor = id;
    const row = element("tr"),
      cell = element("td", error.message, "empty");
    cell.colSpan = 6;
    row.append(cell);
    $("review-queue-rows").replaceChildren(row);
  }
}
function drawReviewQueue() {
  const body = $("review-queue-rows");
  $("review-queue-count").textContent = reviewItems.length
    ? AppUI.number(reviewItems.length) + " clips"
    : "";
  if (!reviewItems.length) {
    const row = element("tr"),
      cell = element("td", "No clips queued for review", "empty");
    cell.colSpan = 6;
    row.append(cell);
    body.replaceChildren(row);
    return;
  }
  body.replaceChildren(
    ...reviewItems.map((item) => {
      const status = item.status || "pending";
      const row = element("tr");
      const excerptCell = element("td");
      excerptCell.dataset.label = "Excerpt";
      const text = item.excerpt || "";
      excerptCell.append(
        element(
          "small",
          "“" + (text.length > 240 ? text.slice(0, 240) + "…" : text) + "”",
          "job-metadata",
        ),
      );
      const speakerCell = element("td");
      speakerCell.dataset.label = "Suggested speaker";
      speakerCell.append(element("strong", item.suggested_speaker || "—"));
      if (item.corrected_speaker)
        speakerCell.append(
          element("small", "→ " + item.corrected_speaker, "job-metadata"),
        );
      const methodCell = element("td");
      methodCell.dataset.label = "Method";
      if (item.method)
        methodCell.append(element("span", item.method, "state-badge"));
      const confidenceCell = element("td");
      confidenceCell.dataset.label = "Confidence";
      const confidence = formatConfidence(item.confidence);
      if (confidence)
        confidenceCell.append(
          element(
            "span",
            confidence,
            "state-badge" + (lowConfidence(item) ? " state-failed" : ""),
          ),
        );
      const statusCell = element("td");
      statusCell.dataset.label = "Status";
      statusCell.append(
        AppUI.statusBadge(
          status,
          status === "confirmed"
            ? "completed"
            : status === "corrected"
              ? "running"
              : "queued",
        ),
      );
      const actionsCell = element("td");
      actionsCell.dataset.label = "Actions";
      if (status === "pending") {
        const buttons = element("div", undefined, "row-actions");
        const confirmButton = element("button", "Confirm", "mini");
        confirmButton.type = "button";
        confirmButton.onclick = () =>
          action(async () => {
            await api(
              "/projects/" +
                projectId +
                "/review/" +
                item.chapter_id +
                "/" +
                item.source_id +
                "/confirm",
              {},
            );
            notice("Speaker confirmed.");
            await loadReviewQueue();
          });
        const correctButton = element("button", "Correct", "mini");
        correctButton.type = "button";
        correctButton.onclick = () => revealCorrectForm(row, item);
        buttons.append(confirmButton, correctButton);
        actionsCell.append(buttons);
      }
      row.append(
        excerptCell,
        speakerCell,
        methodCell,
        confidenceCell,
        statusCell,
        actionsCell,
      );
      return row;
    }),
  );
}
function revealCorrectForm(row, item) {
  const open = row.nextElementSibling;
  if (open?.classList.contains("review-correct-row")) {
    open.remove();
    return;
  }
  for (const other of document.querySelectorAll(".review-correct-row"))
    other.remove();
  const editRow = element("tr", undefined, "review-correct-row"),
    cell = element("td");
  cell.colSpan = 6;
  const form = element("form"),
    fields = element("div", undefined, "fields"),
    field = element("div", undefined, "field"),
    label = element("label", "Corrected speaker"),
    input = element("input");
  input.value = item.corrected_speaker || item.suggested_speaker || "";
  input.maxLength = 100;
  input.required = true;
  input.setAttribute("aria-label", "Corrected speaker");
  input.setAttribute("list", "review-speaker-options");
  label.append(input);
  field.append(label);
  fields.append(field);
  const actions = element("div", undefined, "row-actions"),
    submit = element("button", "Save correction", "primary"),
    cancel = element("button", "Cancel", "outline");
  submit.type = "submit";
  cancel.type = "button";
  cancel.onclick = () => editRow.remove();
  actions.append(submit, cancel);
  form.append(fields, actions);
  form.onsubmit = (event) => {
    event.preventDefault();
    const speaker = input.value.trim();
    if (!speaker) return;
    action(async () => {
      await api(
        "/projects/" +
          projectId +
          "/review/" +
          item.chapter_id +
          "/" +
          item.source_id +
          "/correct",
        { speaker },
      );
      notice("Speaker corrected to " + speaker + ".");
      await loadReviewQueue();
    });
  };
  cell.append(form);
  editRow.append(cell);
  row.after(editRow);
  input.focus();
  reviewCastNames().then((names) =>
    $("review-speaker-options").replaceChildren(
      ...names.map((name) => {
        const option = element("option");
        option.value = name;
        return option;
      }),
    ),
  );
}
const reviewCastNames = async () => {
  const names = castRows.map((row) => row.name).filter(Boolean);
  if (names.length || !projectId) return names;
  try {
    const data = await api("/projects/" + projectId + "/cast");
    return (Array.isArray(data?.rows) ? data.rows : [])
      .map((row) => row.name)
      .filter(Boolean);
  } catch {
    return [];
  }
};
$("sound-form").oninput = () => {
  soundDirty = true;
  drawSoundLevels();
};
$("sound-form").onsubmit = (event) => {
  event.preventDefault();
  action(async () => {
    await api("/projects/" + projectId + "/sound", {
      enabled: $("sound-enabled").checked,
      music: Number($("music-level").value) / 100,
      ambience: Number($("ambience-level").value) / 100,
      effect: Number($("effect-level").value) / 100,
    });
    soundDirty = false;
  });
};
$("cue-form").onsubmit = (event) => {
  event.preventDefault();
  action(async () => {
    await api("/segments/" + clipId + "/cue", {
      ambient: $("ambient").value,
      effect: $("effect").value,
      offset_ms: Number($("offset").value),
    });
    $("clip-form").dataset.clip = "";
  });
};
$("render-chapter").onclick = () => queue({ chapter_id: chapterId });
$("play-chapter").onclick = () => {
  if (chapterPlaybackActive()) return stopPlayback();
  const clips = chapterClips()
    .filter(playable)
    .sort((a, b) => a.ordinal - b.ordinal);
  if (!clips.length)
    return notice("No rendered clips to play in this chapter.");
  playClip(
    clips[0],
    "chapter",
    clips.slice(1).map((clip) => clip.id),
  );
};
$("render-clip").onclick = () => {
  if (!clipId) return notice("Select a clip in step 1 (Book & chapters) first.");
  queue({ segment_id: clipId });
};
$("cancel").onclick = () =>
  action(() => api("/projects/" + projectId + "/cancel", {}));
$("export").onclick = () =>
  action(() => api("/projects/" + projectId + "/export", {}));
$("clip-form").onsubmit = (event) => {
  event.preventDefault();
  action(save);
};
$("clip-form").oninput = () => {
  dirty = true;
  drawInspector();
};
/* Prosody toolbar handlers: ´ stress mark, [speed] tag insert, presets.
   All operate on #clip-text and mark the clip dirty for the existing save. */
$("prosody-stress").onclick = () => {
  const text = $("clip-text");
  const pos = text.selectionStart;
  const before = text.value.slice(0, pos);
  let vowelIndex = -1;
  for (let i = before.length - 1; i >= 0; i--) {
    if (PROSODY_VOWELS.has(before[i])) {
      vowelIndex = i;
      break;
    }
  }
  if (vowelIndex < 0) {
    prosodyHint(
      "No vowel before the cursor — place the cursor right after a vowel first.",
    );
    return;
  }
  const insertAt = vowelIndex + 1;
  text.setRangeText(PROSODY_ACUTE, insertAt, insertAt, "end");
  text.focus();
  text.selectionStart = text.selectionEnd = insertAt + 1;
  prosodyDirty();
};
$("prosody-tempo").oninput = () => {
  $("prosody-tempo-value").textContent = Number(
    $("prosody-tempo").value,
  ).toFixed(2);
};
$("prosody-tempo-insert").onclick = () => {
  const text = $("clip-text");
  const start = text.selectionStart,
    end = text.selectionEnd;
  const chosen = text.value.slice(start, end);
  const opening = "[speed=" + Number($("prosody-tempo").value) + "]";
  text.setRangeText(opening + chosen + "[/speed]", start, end, "end");
  if (!chosen) text.selectionStart = text.selectionEnd = start + opening.length;
  text.focus();
  prosodyDirty();
};
for (const button of document.querySelectorAll("[data-prosody-preset]")) {
  button.onclick = () => {
    const preset = PROSODY_PRESETS[button.dataset.prosodyPreset];
    if (!preset) return;
    $("clip-text").value = preset;
    $("clip-text").focus();
    prosodyDirty();
  };
}
$("engine").onchange = () => {
  voiceOptions();
  dirty = true;
  drawInspector();
};
function showNew(show) {
  $("create-panel").hidden = !show;
  $("new-book").setAttribute("aria-expanded", String(show));
  if (show) $("title").focus();
}
$("new-book").onclick = () => showNew($("create-panel").hidden);
$("close-create").onclick = () => showNew(false);
$("import-button").onclick = () => $("book-file").click();
$("new-form").onsubmit = (event) => {
  event.preventDefault();
  action(async () => {
    const chapterTitle = /^(?:#{1,3}\s+.+|(?:Chapter|Розділ|Частина)\s+.+)$/i;
    const chapters = [];
    let title = "Chapter 1",
      lines = [];
    for (const line of $("book-text").value.split(/\r?\n/)) {
      if (chapterTitle.test(line.trim())) {
        if (lines.join("\n").trim())
          chapters.push({ title, text: lines.join("\n") });
        title = line.trim().replace(/^#+\s*/, "");
        lines = [];
      } else lines.push(line);
    }
    if (lines.join("\n").trim())
      chapters.push({ title, text: lines.join("\n") });
    const result = await api("/projects", {
      title: $("title").value,
      author: $("author").value,
      chapters,
    });
    showNew(false);
    $("new-form").reset();
    currentStep = "book";
    pipeline = null;
    projectId = result.id;
    chapterId = null;
    clipId = null;
    dirty = false;
    currentStep = "book";
    pipeline = null;
  });
};
$("book-file").onchange = () => {
  const file = $("book-file").files[0];
  if (!file) return;
  action(async () => {
    const result = await api(
      "/import?filename=" + encodeURIComponent(file.name),
      file,
      true,
    );
    projectId = result.id;
    chapterId = null;
    clipId = null;
    dirty = false;
    currentStep = "book";
    pipeline = null;
  });
  $("book-file").value = "";
};
$("project-search").oninput = () => {
  libraryKey = "";
  drawLibrary();
};
$("project-filter").onchange = () => {
  editingProject = null;
  libraryKey = "";
  drawLibrary();
};
$("chapter-select").onchange = () => {
  if (dirty && !window.confirm("Discard unsaved clip edits?")) {
    $("chapter-select").value = chapterId;
    return;
  }
  chapterId = $("chapter-select").value;
  clipId = chapterClips()[0]?.id;
  dirty = false;
  drawBook();
  drawInspector(true);
};
for (const button of document.querySelectorAll("[data-step]"))
  button.onclick = () => showStep(button.dataset.step);
$("step-back").onclick = () => {
  const index = PIPELINE_STEPS.indexOf(currentStep);
  if (index > 0) showStep(PIPELINE_STEPS[index - 1]);
};
$("step-next").onclick = () => {
  const next = PIPELINE_STEPS[PIPELINE_STEPS.indexOf(currentStep) + 1];
  if (!next) return;
  const status = stepStatus(next);
  if (status && status.status === "blocked") return;
  showStep(next);
};
function setStudioTab(tab) {
  const casting = tab === "casting";
  $("projects-section").hidden = casting;
  $("casting-view").hidden = !casting;
  for (const button of document.querySelectorAll("[data-page-tab]")) {
    const active = button.dataset.pageTab === tab;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", String(active));
  }
  if (casting) {
    loadCasting();
    loadEnginesConfig();
  }
}
for (const button of document.querySelectorAll("[data-page-tab]"))
  button.onclick = () => setStudioTab(button.dataset.pageTab);
$("restore-project").onclick = () =>
  action(() => api("/projects/" + projectId + "/archive", { archived: false }));
window.addEventListener("beforeunload", (event) => {
  if (dirty) {
    event.preventDefault();
    event.returnValue = "";
  }
});
(async () => {
  try {
    await loadLibrary();
    /* The casting catalog also feeds gender prefixes for the cast editor. */
    await Promise.all([loadDirectionProviders(), loadFixtures(), loadCasting()]);
    const params = new URLSearchParams(location.search),
      requested = params.get("project");
    const requestedStep =
      params.get("step") || LEGACY_VIEWS[params.get("view")] || "book";
    currentStep = PIPELINE_STEPS.includes(requestedStep)
      ? requestedStep
      : "book";
    if (requested) await selectProject(requested);
    else if (params.has("new")) showNew(true);
  } catch (error) {
    notice(error.message);
  }
  setInterval(async () => {
    if (busy) return;
    try {
      await loadLibrary();
      const current = library.find((item) => item.id === projectId);
      if (
        !book ||
        book.id !== projectId ||
        book.segments.some(active) ||
        exportActive() ||
        analyzing() ||
        current?.queued ||
        current?.completed !== ready(book.segments) ||
        current?.export_state !== book.export_state
      )
        await refresh();
    } catch (error) {
      notice(error.message);
    }
  }, 3000);
})();
