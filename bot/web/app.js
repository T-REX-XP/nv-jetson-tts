"use strict";
const $ = (id) => document.getElementById(id);
const ui = window.AppUI;
const page = document.body.dataset.page;
const remote = (engine) => /-(rknn|cm5)-/.test(engine);
const {
  element,
  icon,
  json,
  notify,
  statusBadge,
  number,
  duration,
  timestamp,
} = ui;
let state = null,
  refreshing = false,
  lastJobsKey = "",
  lastUsersKey = "",
  lastEngineKey = "";
const expandedJobs = new Set();
function text(id, value) {
  const node = $(id);
  if (node) node.textContent = value;
}
function actionButton(label, iconName, callback, cls = "mini") {
  const button = element("button", undefined, cls);
  button.type = "button";
  if (iconName) button.append(icon(iconName));
  button.append(document.createTextNode(label));
  button.onclick = callback;
  return button;
}
function actionLink(label, href, iconName) {
  const a = element("a", undefined, "mini");
  a.href = href;
  if (iconName) a.append(icon(iconName));
  a.append(document.createTextNode(label));
  return a;
}
async function action(control, path, body, message) {
  control.disabled = true;
  try {
    await json(path, body);
    notify(message);
    await refresh();
  } catch (error) {
    notify(error.message, true);
    control.disabled = false;
  }
}
function empty(tbody, cols, message) {
  const row = element("tr"),
    cell = element("td", message, "empty");
  cell.colSpan = cols;
  row.append(cell);
  tbody.replaceChildren(row);
}
function stateText(value) {
  return value ? value.charAt(0).toUpperCase() + value.slice(1) : "Unknown";
}
function cell(value, label) {
  const td = element("td");
  if (label) td.dataset.label = label;
  if (value instanceof Node) td.append(value);
  else if (value !== undefined) td.textContent = value;
  return td;
}
function owner(job) {
  return job.user_id === 0
    ? "Local admin"
    : state.users.find((u) => u.id === job.user_id)?.name ||
        "Telegram user " + job.user_id;
}
function jobInfo(job, full = false) {
  const div = element("div");
  div.append(
    element("span", owner(job) + " · " + job.id.slice(0, 8), "job-name"),
  );
  div.append(
    element("span", job.prefs.engine + " · " + job.prefs.voice, "job-metadata"),
  );
  if (job.preview)
    div.append(
      element(
        "span",
        job.preview + (job.chars > 105 ? "…" : ""),
        "job-preview",
      ),
    );
  if (full) {
    const details = element("details", undefined, "job-detail-toggle");
    details.open = expandedJobs.has(job.id);
    details.append(element("summary", "View script & details"));
    details.append(
      element(
        "div",
        job.text || job.preview || "Text unavailable",
        "job-details",
      ),
    );
    details.append(
      element(
        "p",
        number(job.chars) +
          " characters · " +
          timestamp(job.created) +
          " · " +
          job.prefs.style +
          " · " +
          job.prefs.speed +
          "×",
        "job-metadata",
      ),
    );
    details.ontoggle = () => {
      if (details.open) expandedJobs.add(job.id);
      else expandedJobs.delete(job.id);
    };
    div.append(details);
  }
  return div;
}
function jobStatus(job) {
  const div = element("div");
  div.append(statusBadge(stateText(job.state), job.state));
  if (job.state === "running") {
    const value = job.work_total
      ? (100 * job.work_completed) / job.work_total
      : job.total
        ? (100 * job.completed) / job.total
        : 0;
    const p = element("progress");
    p.max = 100;
    p.value = Math.min(100, value);
    p.style.marginTop = "8px";
    div.append(
      p,
      element(
        "span",
        Math.round(value) +
          "% · " +
          stateText(job.phase) +
          " · " +
          duration(job.rendered_seconds || 0),
        "job-metadata",
      ),
    );
  }
  if (job.error) div.append(element("span", job.error, "error-text"));
  return div;
}
function size(bytes) {
  return bytes == null
    ? "—"
    : bytes >= 1048576
      ? (bytes / 1048576).toFixed(1) + " MB"
      : Math.round(bytes / 1024) + " KB";
}
function jobOutput(job) {
  const div = element("div");
  div.append(
    element("span", job.prefs.format.toUpperCase(), "job-name"),
    element(
      "span",
      duration(job.duration) + " · " + size(job.bytes),
      "job-metadata",
    ),
  );
  if (job.delivery)
    div.append(element("span", stateText(job.delivery), "job-metadata"));
  if (job.delivery_error)
    div.append(element("span", job.delivery_error, "error-text"));
  return div;
}
function renderJobs() {
  if (!state) return;
  const search = $("job-search").value.trim().toLowerCase(),
    filter = $("job-filter").value;
  const jobs = state.jobs.filter(
    (job) =>
      (filter === "all" || job.state === filter) &&
      [
        job.id,
        owner(job),
        job.prefs.engine,
        job.prefs.voice,
        job.preview,
        job.text,
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase()
        .includes(search),
  );
  const key = JSON.stringify([search, filter, jobs]);
  if (key === lastJobsKey) return;
  lastJobsKey = key;
  const body = $("job-rows");
  body.replaceChildren();
  if (!jobs.length)
    empty(
      body,
      4,
      search || filter !== "all"
        ? "No matching jobs."
        : "The queue is empty. Create a synthesis job to begin.",
    );
  for (const job of jobs) {
    const row = element("tr"),
      actions = element("div", undefined, "row-actions");
    if (["queued", "running"].includes(job.state))
      actions.append(
        actionButton(
          "Cancel",
          "x",
          (e) =>
            action(
              e.currentTarget,
              "/api/jobs/" + job.id + "/cancel",
              {},
              "Cancellation requested.",
            ),
          "mini danger",
        ),
      );
    if (
      ["failed", "cancelled"].includes(job.state) &&
      job.preview &&
      job.delivery !== "expired" &&
      job.synthesis_attempts < 3
    )
      actions.append(
        actionButton("Retry", "refresh", (e) =>
          action(
            e.currentTarget,
            "/api/jobs/" + job.id + "/retry",
            {},
            "Job returned to the queue.",
          ),
        ),
      );
    if (job.state === "completed" && job.bytes !== null) {
      actions.append(
        actionLink("Download", "/api/jobs/" + job.id + "/audio", "download"),
      );
      if (job.delivery === "failed")
        actions.append(
          actionButton("Resend", "refresh", (e) =>
            action(
              e.currentTarget,
              "/api/jobs/" + job.id + "/resend",
              {},
              "Delivery queued.",
            ),
          ),
        );
    }
    if (!actions.children.length)
      actions.append(element("span", "—", "job-metadata"));
    row.append(
      cell(jobInfo(job, true)),
      cell(jobStatus(job), "Status"),
      cell(jobOutput(job), "Output"),
      cell(actions),
    );
    body.append(row);
  }
  text(
    "job-total",
    "Showing " +
      number(jobs.length) +
      " of " +
      number(state.jobs.length) +
      " recent jobs",
  );
}
function fillOptions(select, values, previous) {
  select.replaceChildren(
    ...values.map((value) => {
      const option = element(
        "option",
        typeof value === "string" ? value : value.label,
      );
      option.value = typeof value === "string" ? value : value.id;
      return option;
    }),
  );
  if ([...select.options].some((o) => o.value === String(previous)))
    select.value = String(previous);
}
function engineSettings() {
  const engine = state?.engines.find((e) => e.id === $("engine").value);
  if (!engine) return;
  fillOptions($("voice"), engine.voices, $("voice").value);
  fillOptions($("style"), engine.styles, $("style").value);
  fillOptions(
    $("speed"),
    (engine.speeds || state.speeds).map((speed) => ({
      id: speed,
      label: speed.toFixed(1) + "×",
    })),
    $("speed").value || "1",
  );
}
function showCompose(show) {
  $("compose").hidden = !show;
  $("new-synthesis").setAttribute("aria-expanded", String(show));
  if (show) $("text").focus();
}
function updateJobs() {
  const c = state.counts;
  $("pause").disabled = false;
  $("pause").replaceChildren(
    icon(state.paused ? "play" : "pause"),
    document.createTextNode(state.paused ? "Resume queue" : "Pause queue"),
  );
  text(
    "queue-summary",
    state.paused
      ? "Queue paused · current work may finish."
      : number(c.queued) +
          " waiting · " +
          number(c.running) +
          " active · " +
          number(c.failed) +
          " failed",
  );
  if (!$("engine").dataset.ready) {
    fillOptions(
      $("engine"),
      state.engines.map((e) => ({
        id: e.id,
        label: e.name + " · " + e.backend + " · " + e.language,
      })),
      "liltts-gpu",
    );
    $("engine").dataset.ready = "1";
    engineSettings();
  }
  $("text").maxLength = state.limits.max_chars * 2;
  renderJobs();
}
function renderUsers() {
  const query = $("user-search").value.trim().toLowerCase(),
    filter = $("user-filter").value;
  const users = state.users.filter(
    (u) =>
      (filter === "all" || (filter === "blocked") === u.blocked) &&
      [u.id, u.name, u.username].join(" ").toLowerCase().includes(query),
  );
  const key = JSON.stringify([users, query, filter]);
  if (lastUsersKey === key) return;
  lastUsersKey = key;
  const body = $("user-rows");
  body.replaceChildren();
  if (!users.length)
    empty(
      body,
      5,
      query || filter !== "all"
        ? "No matching accounts."
        : "No Telegram users yet.",
    );
  for (const user of users) {
    const row = element("tr"),
      identity = element("div", undefined, "user-identity"),
      avatar = element(
        "span",
        (user.name?.match(/[\p{L}\p{N}]/u)?.[0] || "U").toUpperCase(),
        "user-avatar",
      ),
      name = element("div");
    name.append(
      element("strong", user.name || "Telegram user", "job-name"),
      element(
        "small",
        (user.username ? "@" + user.username + " · " : "") + user.id,
        "job-metadata",
      ),
    );
    identity.append(avatar, name);
    const actions = element("div", undefined, "row-actions");
    actions.append(
      statusBadge(
        user.blocked ? "Blocked" : "Allowed",
        user.blocked ? "blocked" : "allowed",
      ),
      actionButton(
        user.blocked ? "Unblock" : "Block",
        user.blocked ? "check" : "x",
        (e) =>
          action(
            e.currentTarget,
            "/api/users/" + user.id + "/block",
            { blocked: !user.blocked },
            user.blocked ? "Account unblocked." : "Account blocked.",
          ),
        user.blocked ? "mini" : "mini danger",
      ),
    );
    row.append(
      cell(identity),
      cell(user.prefs.engine, "Engine"),
      cell(user.prefs.format.toUpperCase(), "Format"),
      cell(timestamp(user.seen), "Last seen"),
      cell(actions),
    );
    body.append(row);
  }
  text(
    "user-total",
    number(users.length) + " of " + number(state.users.length) + " accounts",
  );
}
function updateUsers() {
  text(
    "users-summary",
    number(state.users.length) +
      " registered · " +
      number(state.users.filter((u) => u.blocked).length) +
      " blocked",
  );
  $("telegram-connection").replaceChildren(
    statusBadge(
      state.telegram_online
        ? "Telegram online"
        : state.telegram_configured
          ? "Connecting"
          : "Token pending",
      state.telegram_online ? "online" : "paused",
    ),
  );
  renderUsers();
}
function nodeData(isRemote) {
  const hardware = isRemote ? state.cm5?.hardware || {} : state.hardware || {};
  const jobs = state.jobs.filter(
      (job) => remote(job.prefs.engine) === isRemote,
    ),
    name = isRemote ? "cm5" : "jetson";
  const online = isRemote ? state.cm5_online : state.worker_ready,
    configured = !isRemote || state.cm5_configured,
    paused = state.node_paused?.[name];
  const running = jobs.filter((j) => j.state === "running").length,
    queued = jobs.filter((j) => j.state === "queued").length;
  const load = isRemote
    ? hardware.npu_percent?.length
      ? Math.max(...hardware.npu_percent)
      : null
    : hardware.gpu_percent;
  const temp = isRemote
    ? hardware.temperatures_c?.["npu-thermal"]
    : hardware.cpu_temp_c;
  const memory = hardware.ram_total_mib
    ? Math.round((100 * hardware.ram_used_mib) / hardware.ram_total_mib)
    : null;
  return {
    name,
    title: isRemote ? "Orange Pi CM5" : "Jetson Nano",
    backend: isRemote ? "RK3588 NPU" : "Maxwell CUDA",
    hardware,
    online,
    configured,
    paused,
    running,
    queued,
    load,
    temp,
    memory,
    label: !configured
      ? "Not configured"
      : !online
        ? isRemote
          ? "Offline"
          : "Starting worker"
        : paused || state.paused
          ? "Paused"
          : running
            ? "Rendering"
            : "Ready",
    status:
      !configured || !online
        ? isRemote
          ? "offline"
          : "paused"
        : paused || state.paused
          ? "paused"
          : running
            ? "running"
            : "ready",
  };
}
const percent = (n) => (Number.isFinite(n) ? Math.round(n) + "%" : "—");
const temperature = (n) => (Number.isFinite(n) ? n.toFixed(1) + "°C" : "—");
function updateNodes() {
  for (const isRemote of [false, true]) {
    const n = nodeData(isRemote),
      id = n.name;
    $(id + "-status").replaceChildren(statusBadge(n.label, n.status));
    text(
      id + "-load",
      isRemote && n.hardware.npu_percent?.length
        ? n.hardware.npu_percent.join(" / ") + "%"
        : percent(n.load),
    );
    $(id + "-bar").value = n.load || 0;
    text(id + "-temp", temperature(n.temp));
    text(
      id + "-ram",
      n.hardware.ram_total_mib
        ? number(n.hardware.ram_used_mib) +
            " / " +
            number(n.hardware.ram_total_mib) +
            " MiB"
        : "—",
    );
    $(id + "-ram-bar").value = n.memory || 0;
    text(id + "-active", number(n.running));
    text(
      id + "-queue",
      number(n.queued) + " queued · " + number(n.running) + " active",
    );
    const control = $(id + "-pause");
    control.disabled = !n.configured;
    control.replaceChildren(
      icon(n.paused ? "play" : "pause"),
      document.createTextNode(n.paused ? "Resume node" : "Pause node"),
    );
  }
  text(
    "nodes-updated",
    "Updated at " +
      new Date().toLocaleTimeString() +
      " · Telemetry refreshes automatically",
  );
}
function renderEngines() {
  const query = $("engine-search").value.trim().toLowerCase(),
    filter = $("engine-node-filter").value;
  const engines = state.engines.filter(
    (e) =>
      (filter === "all" || (filter === "cm5") === remote(e.id)) &&
      [e.name, e.backend, e.language, e.id, ...e.voices]
        .join(" ")
        .toLowerCase()
        .includes(query),
  );
  const key = JSON.stringify([engines, query, filter]);
  if (key === lastEngineKey) return;
  lastEngineKey = key;
  const body = $("engine-list");
  body.replaceChildren();
  if (!engines.length) empty(body, 4, "No matching speech engines.");
  for (const engine of engines) {
    const row = element("tr"),
      name = element("div");
    name.append(
      element("strong", engine.name, "job-name"),
      element("span", engine.language + " · " + engine.id, "job-metadata"),
    );
    row.append(
      cell(name),
      cell(element("span", engine.backend, "backend-tag"), "Backend"),
      cell(engine.voices.join(", "), "Voice profiles"),
      cell(
        engine.styles.length === 1
          ? "Neutral"
          : engine.styles.length + " styles",
        "Expression",
      ),
    );
    body.append(row);
  }
  text(
    "engine-summary",
    number(engines.length) +
      " of " +
      number(state.engines.length) +
      " engines available",
  );
}
function updateEngines() {
  renderEngines();
  const l = state.limits,
    list = $("limit-list");
  list.replaceChildren();
  for (const [label, value] of [
    ["Text per job", number(l.max_chars) + " characters"],
    ["Daily allowance", number(l.daily_chars) + " characters/user"],
    ["Active jobs per user", l.per_user_limit],
    ["Queue capacity", l.queue_limit],
    ["Output retention", l.retention_hours + " hours"],
    ["Synthesis concurrency", state.cm5_configured ? "2 devices" : "1 device"],
  ]) {
    const row = element("div", undefined, "limit-row");
    row.append(element("dt", label), element("dd", value));
    list.append(row);
  }
}
function overviewNode(n) {
  const row = element("div", undefined, "overview-node"),
    head = element("div", undefined, "overview-node-head"),
    name = element("div", undefined, "node-name");
  name.append(icon("cpu"), element("strong", n.title));
  head.append(name, statusBadge(n.label, n.status));
  const metrics = element("div", undefined, "overview-node-meta");
  for (const [label, value] of [
    [n.name === "cm5" ? "NPU load" : "GPU load", percent(n.load)],
    ["Temperature", temperature(n.temp)],
    ["Memory", percent(n.memory)],
  ]) {
    const m = element("div");
    m.append(element("span", label), element("strong", value));
    metrics.append(m);
  }
  const bar = element("progress");
  bar.max = 100;
  bar.value = n.load || 0;
  row.append(head, metrics, bar);
  return row;
}
async function updateOverview() {
  const counts = state.counts;
  for (const name of ["queued", "running", "completed"])
    text("count-" + name, number(counts[name]));
  text("count-audio", duration(counts.audio_seconds));
  text(
    "queue-note",
    state.paused ? "Global queue paused" : "Waiting for synthesis",
  );
  text(
    "worker-note",
    state.cm5_configured ? "Across both nodes" : "Local synthesis",
  );
  text("failed-note", number(counts.failed) + " failed jobs");
  text("user-note", number(counts.users) + " registered users");
  text(
    "overview-cluster-label",
    state.cm5_configured
      ? "Jetson Nano and Orange Pi CM5"
      : "Jetson Nano coordinator",
  );
  const nodes = [
    nodeData(false),
    ...(state.cm5_configured ? [nodeData(true)] : []),
  ];
  $("overview-nodes").replaceChildren(...nodes.map(overviewNode));
  const body = $("recent-jobs"),
    jobs = state.jobs.slice(0, 5);
  body.replaceChildren();
  if (!jobs.length) empty(body, 4, "No synthesis jobs yet.");
  for (const job of jobs) {
    const row = element("tr");
    row.append(
      cell(jobInfo(job)),
      cell(jobStatus(job), "Status"),
      cell(jobOutput(job), "Output"),
      cell(timestamp(job.created), "Created"),
    );
    body.append(row);
  }
  text(
    "recent-summary",
    number(counts.queued) +
      " queued · " +
      number(counts.running) +
      " active · latest " +
      jobs.length +
      " jobs",
  );
  try {
    const response = await json("/api/studio/projects"),
      projects = response.projects.filter((p) => !p.archived).slice(0, 3),
      list = $("overview-projects");
    list.replaceChildren();
    if (!projects.length)
      list.append(element("p", "No audiobook projects yet.", "panel-body"));
    for (const project of projects) {
      const row = element("a", undefined, "overview-project-row");
      row.href = "/studio?project=" + project.id;
      const title = element("div");
      title.append(
        element("strong", project.title),
        element("small", project.author || "Audiobook project"),
      );
      const status = element(
        "span",
        number(project.completed) + " / " + number(project.total) + " clips",
        "project-count",
      );
      const progress = element("progress");
      progress.max = project.total || 1;
      progress.value = project.completed;
      row.append(title, status, progress);
      list.append(row);
    }
  } catch (error) {
    $("overview-projects").replaceChildren(
      element("p", error.message, "panel-body"),
    );
  }
}
async function refresh() {
  if (refreshing) return;
  refreshing = true;
  const button = $("refresh");
  if (button) button.disabled = true;
  try {
    state = await json("/api/state");
    if (page === "overview") await updateOverview();
    else if (page === "jobs") updateJobs();
    else if (page === "nodes") updateNodes();
    else if (page === "users") updateUsers();
    else if (page === "engines") updateEngines();
  } catch (error) {
    notify(error.message, true);
  } finally {
    refreshing = false;
    if (button) button.disabled = false;
  }
}
if ($("refresh")) $("refresh").onclick = refresh;
if (page === "jobs") {
  $("new-synthesis").onclick = () => showCompose($("compose").hidden);
  $("close-compose").onclick = () => showCompose(false);
  if (new URLSearchParams(location.search).has("new")) showCompose(true);
  $("job-search").oninput = renderJobs;
  $("job-filter").onchange = renderJobs;
  $("engine").onchange = engineSettings;
  $("text").oninput = () =>
    text("chars", number([...$("text").value].length) + " characters");
  $("pause").onclick = () => {
    if (state)
      action(
        $("pause"),
        "/api/queue",
        { paused: !state.paused },
        state.paused ? "Queue resumed." : "Queue paused.",
      );
  };
  $("synthesis-form").onsubmit = async (event) => {
    event.preventDefault();
    const button = $("submit");
    button.disabled = true;
    text("form-feedback", "Submitting…");
    try {
      const result = await json("/api/jobs", {
        text: $("text").value,
        prefs: {
          engine: $("engine").value,
          voice: $("voice").value,
          style: $("style").value,
          format: $("format").value,
          speed: Number($("speed").value),
        },
      });
      text("form-feedback", "");
      $("text").value = "";
      text("chars", "0 characters");
      showCompose(false);
      $("job-filter").value = "all";
      $("job-search").value = "";
      notify("Job " + result.id.slice(0, 8) + " queued.");
      await refresh();
    } catch (error) {
      text("form-feedback", error.message);
      $("form-feedback").classList.add("error");
    } finally {
      button.disabled = false;
    }
  };
} else if (page === "users") {
  $("user-search").oninput = () => state && renderUsers();
  $("user-filter").onchange = () => state && renderUsers();
} else if (page === "nodes") {
  for (const node of ["jetson", "cm5"])
    $(node + "-pause").onclick = (e) => {
      if (state)
        action(
          e.currentTarget,
          "/api/nodes/" + node + "/pause",
          { paused: !state.node_paused?.[node] },
          "Node queue updated.",
        );
    };
} else if (page === "engines") {
  $("engine-search").oninput = () => state && renderEngines();
  $("engine-node-filter").onchange = () => state && renderEngines();
}
refresh();
setInterval(() => {
  if (!document.hidden) refresh();
}, 3500);
