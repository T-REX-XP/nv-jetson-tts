"use strict";
const $ = (id) => document.getElementById(id);
const ui = window.AppUI;
const page = document.body.dataset.page;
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
  lastEngineKey = "",
  engineConfig = null,
  engineConfigBusy = false;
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
  if (job.node_id)
    div.append(
      element("span", "Worker: " + nodeName(job.node_id), "job-metadata"),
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
    if (job.encoding_node)
      details.append(
        element("p", "Encoder: " + nodeName(job.encoding_node), "job-metadata"),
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
      (state.selectable_engines || state.engines).map((e) => ({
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
function nodeName(id) {
  return (
    state?.nodes?.find((node) => node.id === id)?.name || id || "Unassigned"
  );
}
function nodeData(node) {
  const hardware = node.hardware || {};
  const roles = node.roles || [];
  const npu = hardware.npu_percent || [];
  const load = npu.length
    ? Math.max(...npu)
    : (hardware.gpu_percent ?? hardware.cpu_percent);
  const temp =
    hardware.temperatures_c?.["npu-thermal"] ??
    hardware.cpu_temp_c ??
    Object.values(hardware.temperatures_c || {})[0];
  const memory = hardware.ram_total_mib
    ? Math.round((100 * (hardware.ram_used_mib || 0)) / hardware.ram_total_mib)
    : null;
  let label = "Ready",
    status = "ready";
  if (!node.online) {
    label = "Offline";
    status = "offline";
  } else if (node.paused || (state.paused && roles.includes("tts"))) {
    label = "Paused";
    status = "paused";
  } else if (node.transcode_busy || node.active_jobs) {
    label = node.transcode_busy ? "Encoding" : "Rendering";
    status = "running";
  } else if (roles.includes("tts") && (!node.ready || !node.engines?.length)) {
    label =
      node.tts_state === "failed"
        ? "Model setup failed"
        : node.tts_state === "no_models"
          ? "No models"
          : "Starting worker";
    status = "paused";
  }
  return {
    ...node,
    title: node.name,
    hardware,
    roles,
    load,
    temp,
    memory,
    label,
    status,
    loadLabel: npu.length
      ? "NPU load"
      : hardware.gpu_percent != null
        ? "GPU load"
        : "CPU load",
  };
}
const percent = (n) => (Number.isFinite(n) ? Math.round(n) + "%" : "—");
const temperature = (n) => (Number.isFinite(n) ? n.toFixed(1) + "°C" : "—");
const gib = (n) =>
  Number.isFinite(n) ? (n / 1073741824).toFixed(1) + " GiB" : "—";
const uptimeLabel = (seconds) => {
  if (!Number.isFinite(seconds) || seconds < 0) return null;
  const n = Math.floor(seconds);
  if (n >= 86400)
    return Math.floor(n / 86400) + "d " + Math.floor((n % 86400) / 3600) + "h";
  if (n >= 3600)
    return Math.floor(n / 3600) + "h " + Math.floor((n % 3600) / 60) + "m";
  if (n >= 60) return Math.floor(n / 60) + "m";
  return "<1m";
};
const roleLabels = {
  coordinator: "Coordinator",
  tts: "Speech synthesis",
  transcode: "Transcoding",
  storage: "Storage",
};
let enrollment = null;
const nodeCards = new Map();
function nodeCard(n) {
  let card = nodeCards.get(n.id);
  if (!card) {
    card = element("article", undefined, "panel node-card");
    card.dataset.node = n.id;
    card.innerHTML =
      '<div class="node-card-head"><div class="node-icon"></div><div><h2></h2><p></p></div><span class="node-status"></span></div><div class="node-role-tags"></div><div class="node-metrics"></div><div class="node-extra"></div><div class="node-card-foot"><span class="node-seen"></span><div class="row-actions"></div></div>';
    card.querySelector(".node-icon").append(icon("cpu"));
    nodeCards.set(n.id, card);
  }
  const heading = card.querySelector("h2");
  heading.textContent = n.name;
  const platform = n.platform || {};
  const chipLabel = [
    platform.arch,
    String(platform.accelerator || "").toUpperCase(),
  ]
    .filter(Boolean)
    .join(" · ");
  if (chipLabel) {
    const chip = element("span", chipLabel, "backend-tag");
    if (platform.soc) chip.title = "SoC: " + platform.soc;
    heading.append(document.createTextNode(" "), chip);
  }
  card.querySelector(".node-card-head p").textContent = n.coordinator
    ? "Master coordinator"
    : (n.managed ? "Enrolled worker" : "Configured worker") +
      " · " +
      n.address.replace(/^https?:\/\//, "");
  card
    .querySelector(".node-status")
    .replaceChildren(statusBadge(n.label, n.status));
  card
    .querySelector(".node-role-tags")
    .replaceChildren(
      ...n.roles.map((role) =>
        element("span", roleLabels[role] || role, "backend-tag"),
      ),
    );
  const metrics = card.querySelector(".node-metrics");
  metrics.replaceChildren();
  function metric(label, value, progress) {
    const box = element("div", undefined, "node-metric");
    box.append(element("span", label), element("strong", value));
    if (Number.isFinite(progress)) {
      const meter = element("progress");
      meter.max = 100;
      meter.value = Math.max(0, Math.min(100, progress));
      box.append(meter);
    }
    metrics.append(box);
  }
  metric(n.loadLabel, percent(n.load), n.load);
  metric("Temperature", temperature(n.temp));
  metric(
    "Memory",
    n.hardware.ram_total_mib
      ? number(n.hardware.ram_used_mib) +
          " / " +
          number(n.hardware.ram_total_mib) +
          " MiB"
      : "—",
    n.memory,
  );
  metric("Active jobs", number(n.active_jobs));
  if (n.roles.includes("storage")) {
    metric(
      "Free storage",
      gib(n.storage?.free_bytes),
      n.storage?.total_bytes
        ? 100 * (1 - n.storage.free_bytes / n.storage.total_bytes)
        : null,
    );
    metric("Disk capacity", gib(n.storage?.total_bytes));
  }
  const extra = card.querySelector(".node-extra");
  const wasOpen = extra.querySelector(
    "details.node-capabilities:not(.node-system-report)",
  )?.open;
  const reportOpen = extra.querySelector("details.node-system-report")?.open;
  extra.replaceChildren();
  const report = element(
    "details",
    undefined,
    "node-system-report node-capabilities",
  );
  report.open = reportOpen ?? true;
  report.append(element("summary", "System report"));
  const reportRows = [
    [
      "Version",
      typeof n.version === "string" && n.version.trim() ? n.version : "—",
    ],
  ];
  // The header chip already shows arch · accelerator; the live tiles above
  // cover memory and disk, so the report only adds what they cannot show.
  if (platform.soc) reportRows.push(["Platform", platform.soc]);
  const uptime = uptimeLabel(n.uptime_seconds ?? n.hardware?.uptime_seconds);
  if (uptime) reportRows.push(["Uptime", uptime]);
  for (const [label, value] of reportRows)
    report.append(element("p", label + ": " + value, "job-metadata"));
  extra.append(report);
  if (n.engines?.length || n.formats?.length || n.hardware_encoders?.length) {
    const details = element("details", undefined, "node-capabilities");
    details.open = !!wasOpen;
    details.append(
      element(
        "summary",
        [
          n.engines?.length
            ? n.engines.length +
              (n.engines.length === 1 ? " speech engine" : " speech engines")
            : "",
          n.formats?.length ? n.formats.length + " audio codecs" : "",
        ]
          .filter(Boolean)
          .join(" · ") || "Capabilities",
      ),
    );
    if (n.engines?.length) {
      const chips = element("div", undefined, "row-actions");
      for (const engine of n.engines)
        chips.append(element("span", engine, "backend-tag"));
      details.append(chips);
    }
    if (n.formats?.length)
      details.append(
        element(
          "p",
          "Audio: " + n.formats.map((f) => f.toUpperCase()).join(", "),
          "job-metadata",
        ),
      );
    if (n.hardware_encoders?.length)
      details.append(
        element(
          "p",
          "FFmpeg video encoders advertised: " + n.hardware_encoders.join(", "),
          "job-metadata",
        ),
      );
    extra.append(details);
  }
  if (n.tts_error) extra.append(element("p", n.tts_error, "error-text"));
  card.querySelector(".node-seen").textContent = n.online
    ? "Connected"
    : n.last_seen
      ? "Last seen " + timestamp(n.last_seen)
      : "Never connected";
  const actions = card.querySelector(".node-card-foot .row-actions");
  actions.replaceChildren();
  if (n.roles.includes("tts") || n.roles.includes("transcode")) {
    const control = actionButton(
      n.paused ? "Resume node" : "Pause node",
      n.paused ? "play" : "pause",
      (e) =>
        action(
          e.currentTarget,
          "/api/nodes/" + n.id + "/pause",
          { paused: !n.paused },
          "Node queue updated.",
        ),
      "outline",
    );
    actions.append(control);
  }
  if (n.managed)
    actions.append(
      actionButton(
        "Remove",
        "x",
        (e) => {
          if (
            confirm(
              "Revoke access for " +
                n.name +
                "? It can be enrolled again with a new identity.",
            )
          )
            action(
              e.currentTarget,
              "/api/cluster/nodes/" + n.id + "/revoke",
              {},
              "Node removed.",
            );
        },
        "mini danger",
      ),
    );
  return card;
}
function updateNodes() {
  const nodes = (state.nodes || []).map(nodeData);
  const known = new Set(nodes.map((n) => n.id));
  for (const [id, card] of nodeCards)
    if (!known.has(id)) {
      card.remove();
      nodeCards.delete(id);
    }
  const container = $("nodes");
  if (!nodeCards.size) container.replaceChildren();
  for (const n of nodes) {
    const card = nodeCard(n);
    if (!card.isConnected) container.append(card);
  }
  text(
    "cluster-online",
    nodes.filter((node) => node.online).length + " / " + nodes.length,
  );
  text("cluster-slots", number(state.synthesis_slots));
  text(
    "cluster-transcoders",
    number(
      nodes.filter(
        (n) => n.online && n.roles.includes("transcode") && n.formats?.length,
      ).length,
    ),
  );
  text(
    "cluster-storage",
    number(
      nodes.filter(
        (n) => n.online && n.roles.includes("storage") && n.storage?.available,
      ).length,
    ),
  );
  text(
    "cluster-storage-mode",
    state.shared_artifacts
      ? "Separate artifact volume configured"
      : "Coordinator artifact directory",
  );
  refreshInvitation();
  text(
    "nodes-updated",
    "Updated at " +
      new Date().toLocaleTimeString() +
      " · Telemetry refreshes automatically",
  );
}
async function refreshInvitation() {
  const invite = enrollment;
  if (!invite || invite.checking || invite.finished) return;
  invite.checking = true;
  try {
    const result = await json("/api/cluster/ticket-status", {
      token: invite.token,
    });
    if (enrollment !== invite) return;
    if (result.state === "enrolled") {
      invite.finished = true;
      text("enroll-status", invite.name + " enrolled");
      text("enroll-expiry", "Invitation used");
      $("enroll-env").value = $("enroll-env").value.replace(
        /^TTS_JOIN_TOKEN=.*$/m,
        "TTS_JOIN_TOKEN=",
      );
    } else if (result.state === "expired") {
      invite.finished = true;
      text("enroll-status", "Invitation expired");
    }
  } catch {
    // The next normal refresh retries a transient coordinator connection error.
  } finally {
    invite.checking = false;
  }
}
function showEnrollment(open) {
  $("enroll-panel").hidden = !open;
  $("enroll-open").setAttribute("aria-expanded", String(open));
  if (open) $("enroll-name").focus();
}
async function createInvitation(event) {
  event.preventDefault();
  const auto = $("enroll-auto").checked;
  const roles = auto
    ? ["*"]
    : [
        ...$("enroll-form").querySelectorAll('input[name="role"]:checked'),
      ].map((e) => e.value);
  const name = $("enroll-name")
    .value.replace(/['"\r\n]/g, " ")
    .trim();
  if (!name) {
    text("enroll-error", "Enter a node name.");
    return;
  }
  if (!auto && !roles.length) {
    text("enroll-error", "Select at least one capability.");
    return;
  }
  $("enroll-create").disabled = true;
  try {
    const result = await json("/api/cluster/tickets", { roles });
    enrollment = { name, token: result.token };
    const tts = auto || roles.includes("tts");
    $("enroll-env").value = [
      "TTS_NODE_NAME='" + name + "'",
      "TTS_NODE_ROLES=" + (auto ? "auto" : roles.join(",")),
      "TTS_JOIN_TOKEN=" + result.token,
      "TTS_COORDINATOR_URL=" + (result.discovery_port ? "" : location.origin),
      "# Discovery fallback: TTS_COORDINATOR_URL=" + location.origin,
      "TTS_DISCOVERY_PORT=" + result.discovery_port,
      "TTS_NODE_PORT=8099",
      "TTS_NODE_EXPORTER_PORT=9100",
      tts ? "TTS_PREPARE_SUPERTONIC=1" : "TTS_PREPARE_SUPERTONIC=0",
    ].join("\n");
    $("enroll-command").value =
      "docker compose --env-file node.env " +
      (tts ? "-f compose.yaml -f compose.rk3588.yaml " : "") +
      "--profile worker --profile exporter up -d --build";
    $("enroll-output").hidden = false;
    text("enroll-expiry", "Expires " + timestamp(result.expires));
    text("enroll-status", "Waiting for " + name);
    text("enroll-error", "");
  } catch (error) {
    text("enroll-error", error.message);
  } finally {
    $("enroll-create").disabled = false;
  }
}
function renderEngines() {
  const query = $("engine-search").value.trim().toLowerCase(),
    filter = $("engine-node-filter").value;
  const ignored = new Set(engineConfig?.ignorelist || []);
  const engines = state.engines.filter(
    (e) =>
      !ignored.has(e.id) &&
      (filter === "all" ||
        state.nodes
          .find((node) => node.id === filter)
          ?.engines.includes(e.id)) &&
      [e.name, e.backend, e.language, e.id, ...e.voices]
        .join(" ")
        .toLowerCase()
        .includes(query),
  );
  const key = JSON.stringify([
    engines,
    query,
    filter,
    [...ignored].sort(),
    engineConfig?.tuning || {},
  ]);
  if (key === lastEngineKey) return;
  lastEngineKey = key;
  const body = $("engine-list");
  body.replaceChildren();
  if (!engines.length) empty(body, 7, "No matching speech engines.");
  for (const engine of engines) {
    const row = element("tr"),
      name = element("div");
    name.append(
      element("strong", engine.name, "job-name"),
      element("span", engine.language + " · " + engine.id, "job-metadata"),
    );
    const available = engine.available_on || [];
    const actions = element("div", undefined, "row-actions");
    for (const node of engine.managed_on || [])
      actions.append(
        modelControlButton(engine.id, node, available.includes(node)),
      );
    const ignore = element("button", "Ignore", "outline mini");
    ignore.type = "button";
    ignore.disabled = engineConfigBusy;
    ignore.onclick = () => ignoreEngine(engine.id);
    actions.append(ignore);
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
      available.length
        ? cell(available.join(", "), "Available on")
        : cell(element("span", "not deployed", "job-metadata"), "Available on"),
      cell(tuningPanel(engine), "Tuning"),
      cell(actions, "Actions"),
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
  drawIgnoredEngines(ignored);
}
function drawIgnoredEngines(ignored) {
  $("ignored-section").hidden = !ignored.size;
  const body = $("ignored-engine-list");
  body.replaceChildren();
  const list = state.engines.filter((engine) => ignored.has(engine.id));
  if (!list.length) return;
  for (const engine of list) {
    const row = element("tr"),
      name = element("div"),
      available = engine.available_on || [];
    name.append(
      element("strong", engine.name, "job-name"),
      element("span", engine.language + " · " + engine.id, "job-metadata"),
    );
    const actions = element("div", undefined, "row-actions");
    const restore = element("button", "Restore", "outline mini");
    restore.type = "button";
    restore.disabled = engineConfigBusy;
    restore.onclick = () => restoreEngine(engine.id);
    actions.append(restore);
    row.append(
      cell(name),
      available.length
        ? cell(available.join(", "), "Available on")
        : cell(element("span", "not deployed", "job-metadata"), "Available on"),
      cell(actions, "Actions"),
    );
    body.append(row);
  }
}
// Model load/unload controls (openspec model-load-unload 2.3): one button
// per node whose health lists the engine in managed_engines. A node counts
// as loaded while it advertises the engine, so the label flips once the
// poll reflects the load/unload. Busy tracking is per button so one slow
// node never locks the other controls.
const modelBusy = new Set();
function modelControlButton(engineId, node, loaded) {
  const key = JSON.stringify([engineId, node]);
  const verb = loaded ? "unload" : "load";
  const button = element(
    "button",
    (loaded ? "Unload on " : "Load on ") + node,
    "outline mini",
  );
  button.type = "button";
  button.disabled = modelBusy.has(key);
  button.onclick = () =>
    modelControl(
      button,
      key,
      engineId,
      state.nodes.find((n) => n.name === node)?.id || node,
      verb,
    );
  return button;
}
async function modelControl(button, key, engineId, node, verb) {
  if (modelBusy.has(key)) return;
  modelBusy.add(key);
  button.disabled = true;
  try {
    await ui.request(
      "/api/studio/nodes/" +
        encodeURIComponent(node) +
        "/engines/" +
        encodeURIComponent(engineId) +
        "/" +
        verb,
      {},
    );
    ui.notify(
      (state.engines.find((e) => e.id === engineId)?.name || engineId) +
        " " +
        verb +
        " requested on " +
        node +
        ".",
    );
    await refresh();
  } catch (error) {
    ui.notify(error.message, true);
  } finally {
    modelBusy.delete(key);
    button.disabled = false;
  }
}
async function putIgnorelist(ids) {
  const response = await fetch("/api/studio/engines/config", {
    method: "PUT",
    headers: { "X-TTS-Admin": "1", "Content-Type": "application/json" },
    body: JSON.stringify({ ignorelist: [...ids] }),
  });
  if (!response.ok) {
    let message = "Request failed (" + response.status + ")";
    try {
      message = (await response.json()).error || message;
    } catch {}
    throw new Error(message);
  }
  engineConfig = await response.json();
}
async function ignoreEngine(id) {
  if (engineConfigBusy) return;
  engineConfigBusy = true;
  lastEngineKey = null;
  try {
    await putIgnorelist([...(engineConfig?.ignorelist || []), id]);
    ui.notify(
      (state.engines.find((e) => e.id === id)?.name || id) +
        " hidden from studio dropdowns.",
    );
  } catch (error) {
    ui.notify(error.message, true);
  } finally {
    engineConfigBusy = false;
  }
  // After the busy reset, outside try/catch/finally: redrawing inside try
  // drew the buttons while the lock was held, leaving them disabled until
  // the next poll.
  renderEngines();
}
async function restoreEngine(id) {
  if (engineConfigBusy) return;
  engineConfigBusy = true;
  lastEngineKey = null;
  try {
    await putIgnorelist(
      (engineConfig?.ignorelist || []).filter((item) => item !== id),
    );
    ui.notify(
      (state.engines.find((e) => e.id === id)?.name || id) + " restored.",
    );
  } catch (error) {
    ui.notify(error.message, true);
  } finally {
    engineConfigBusy = false;
  }
  renderEngines();
}
// Per-engine tuning panel (openspec engine-tuning-ui 3.1): controls rendered
// from the EngineView.tuning capabilities map carried in /api/state. Values
// are the stored tuning (GET /api/studio/engines/config) merged over the spec
// defaults; unset keys keep the workers' env-derived behavior, and Reset
// clears the engine's entry back to that. Save PUTs this engine's entry;
// success re-fetches the config, failure notifies inline in the panel. Busy
// tracking is per engine, and the re-render happens after the busy reset —
// the same lock fix as the ignore/restore buttons.
const tuningBusy = new Set();
const tuningDrafts = new Map(); // engine id -> pending {key: value} edits
const tuningStatus = new Map(); // engine id -> { text, error } inline feedback

function tuningSame(a, b) {
  const norm = (obj) =>
    JSON.stringify(Object.keys(obj).sort().map((k) => [k, obj[k]]));
  return norm(a) === norm(b);
}

function tuningPanel(engine) {
  const spec = engine.tuning || [];
  const panel = element("div");
  if (!spec.length) {
    panel.append(element("span", "not tunable", "job-metadata"));
    return panel;
  }
  const stored = (engineConfig?.tuning || {})[engine.id] || {};
  const draft = tuningDrafts.get(engine.id);
  const values = { ...stored, ...(draft || {}) };
  const busy = tuningBusy.has(engine.id);
  for (const key of spec) {
    const row = element("label", undefined, "inline-check");
    const input = element("input");
    input.type = key.kind === "bool" ? "checkbox" : "number";
    if (key.kind === "bool") {
      input.checked = Boolean(values[key.key] ?? key.default);
    } else {
      input.min = "0";
      input.step = "10";
      input.size = 6;
      input.value = values[key.key] ?? key.default;
    }
    input.disabled = busy;
    input.setAttribute("aria-label", key.label + " for " + engine.id);
    input.onchange = () => {
      const next = { ...(tuningDrafts.get(engine.id) || stored) };
      if (key.kind === "bool") {
        next[key.key] = input.checked;
      } else {
        const parsed = Number(input.value);
        if (!Number.isFinite(parsed) || parsed < 0) {
          tuningStatus.set(engine.id, {
            text: key.label + " must be a non-negative number.",
            error: true,
          });
          lastEngineKey = null;
          renderEngines();
          return;
        }
        next[key.key] = parsed;
      }
      tuningDrafts.set(engine.id, next);
      tuningStatus.delete(engine.id);
      lastEngineKey = null;
      renderEngines();
    };
    row.append(input, document.createTextNode(" " + key.label));
    if (key.key in stored || (draft && key.key in draft)) {
      row.append(element("span", "set", "job-metadata"));
    }
    panel.append(row);
  }
  const actions = element("div", undefined, "row-actions");
  const save = element("button", "Save", "outline mini");
  save.type = "button";
  save.disabled = busy || !draft || tuningSame(draft, stored);
  save.onclick = () => saveTuning(engine, save);
  const reset = element("button", "Reset", "outline mini");
  reset.type = "button";
  reset.disabled =
    busy ||
    (!Object.keys(stored).length && !(draft && Object.keys(draft).length));
  reset.onclick = () => {
    tuningDrafts.set(engine.id, {});
    tuningStatus.delete(engine.id);
    lastEngineKey = null;
    renderEngines();
  };
  actions.append(save, reset);
  panel.append(actions);
  const status = tuningStatus.get(engine.id);
  if (status) {
    panel.append(
      element("p", status.text, status.error ? "form-feedback error" : "form-feedback"),
    );
  }
  return panel;
}

async function saveTuning(engine, button) {
  if (tuningBusy.has(engine.id)) return;
  tuningBusy.add(engine.id);
  lastEngineKey = null;
  button.disabled = true;
  const draft = tuningDrafts.get(engine.id) || {};
  try {
    const response = await fetch("/api/studio/engines/config", {
      method: "PUT",
      headers: { "X-TTS-Admin": "1", "Content-Type": "application/json" },
      body: JSON.stringify({ tuning: { [engine.id]: draft } }),
    });
    if (!response.ok) {
      let message = "Request failed (" + response.status + ")";
      try {
        message = (await response.json()).error || message;
      } catch {}
      throw new Error(message);
    }
    engineConfig = await response.json();
    tuningDrafts.delete(engine.id);
    tuningStatus.delete(engine.id);
    ui.notify(
      (state.engines.find((e) => e.id === engine.id)?.name || engine.id) +
        " tuning saved.",
    );
  } catch (error) {
    tuningStatus.set(engine.id, { text: error.message, error: true });
  } finally {
    tuningBusy.delete(engine.id);
  }
  // After the busy reset, outside try/catch/finally: re-render so no control
  // stays locked (the ignore/restore lock fix). Success re-fetches the config.
  lastEngineKey = null;
  if (tuningStatus.get(engine.id)?.error) {
    renderEngines();
  } else {
    await updateEngines();
  }
}

async function updateEngines() {
  try {
    engineConfig = await ui.json("/api/studio/engines/config");
  } catch (error) {
    engineConfig = null;
    ui.notify(error.message, true);
  }
  const filter = $("engine-node-filter"),
    selected = filter.value;
  const options = [
    ["all", "All nodes"],
    ...(state.nodes || [])
      .filter((n) => n.roles.includes("tts"))
      .map((n) => [n.id, n.name]),
  ];
  if (
    JSON.stringify([...filter.options].map((o) => [o.value, o.textContent])) !==
    JSON.stringify(options)
  ) {
    filter.replaceChildren(
      ...options.map(([id, label]) => new Option(label, id)),
    );
    if (options.some(([id]) => id === selected)) filter.value = selected;
  }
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
    ["Synthesis concurrency", state.synthesis_slots + " available slots"],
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
    [n.loadLabel, percent(n.load)],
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
  text("worker-note", state.synthesis_slots + " available synthesis slots");
  text("failed-note", number(counts.failed) + " failed jobs");
  text("user-note", number(counts.users) + " registered users");
  text(
    "overview-cluster-label",
    (state.nodes || []).filter((node) => node.online).length +
      " of " +
      (state.nodes || []).length +
      " devices online",
  );
  const nodes = (state.nodes || []).map(nodeData);
  $("overview-nodes").replaceChildren(...nodes.slice(0, 4).map(overviewNode));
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
      const poster = element("span", undefined, "overview-project-poster");
      if (project.has_cover && project.book_id != null) {
        const img = element("img");
        img.src = "/api/books/" + project.book_id + "/cover";
        img.alt = "";
        img.loading = "lazy";
        poster.append(img);
      } else {
        poster.append(ui.icon("book"));
      }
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
      row.append(poster, title, status, progress);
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
  $("enroll-open").onclick = () => showEnrollment($("enroll-panel").hidden);
  $("enroll-close").onclick = () => showEnrollment(false);
  $("enroll-auto").onchange = () => {
    $("enroll-roles").disabled = $("enroll-auto").checked;
  };
  $("enroll-roles").disabled = $("enroll-auto").checked;
  $("enroll-form").onsubmit = createInvitation;
  $("enroll-copy").onclick = async () => {
    const field = $("enroll-env");
    try {
      await navigator.clipboard.writeText(field.value);
    } catch {
      field.select();
      if (!document.execCommand("copy")) {
        notify("Configuration selected. Copy it using your browser.");
        return;
      }
    }
    notify("Node configuration copied.");
  };
} else if (page === "engines") {
  $("engine-search").oninput = () => state && renderEngines();
  $("engine-node-filter").onchange = () => state && renderEngines();
}
refresh();
setInterval(() => {
  if (!document.hidden) refresh();
}, 3500);
