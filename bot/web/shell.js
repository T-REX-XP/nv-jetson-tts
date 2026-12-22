"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const root = document.documentElement;
  const sidebar = $("app-sidebar");
  function readPref(name, fallback) {
    try {
      return localStorage.getItem(name) || fallback;
    } catch {
      return fallback;
    }
  }
  function savePref(name, value) {
    try {
      localStorage.setItem(name, value);
    } catch {}
  }
  function icon(name) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "icon");
    svg.setAttribute("aria-hidden", "true");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "/icons.svg#" + name);
    svg.append(use);
    return svg;
  }
  function element(tag, text, cls) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  }
  function setTheme(theme) {
    root.dataset.theme = theme;
    const dark = theme === "dark";
    $("theme-icon").firstElementChild.setAttribute(
      "href",
      "/icons.svg#" + (dark ? "sun" : "moon"),
    );
    $("theme-toggle").title =
      "Switch to " + (dark ? "light" : "dark") + " theme";
    $("theme-toggle").setAttribute("aria-label", $("theme-toggle").title);
    savePref("tts-theme", theme);
  }
  function setRail(compact) {
    document.body.classList.toggle("compact-nav", compact);
    $("rail-toggle").querySelector("span").textContent = compact
      ? "Expand"
      : "Collapse";
    $("rail-toggle").title = compact
      ? "Expand navigation"
      : "Collapse navigation";
    $("rail-toggle").setAttribute("aria-label", $("rail-toggle").title);
    savePref("tts-compact-nav", compact ? "1" : "0");
  }
  let mobileOpen = false;
  function toggleMobile(open) {
    mobileOpen = open;
    document.body.classList.toggle("mobile-nav-open", open);
    $("app-backdrop").hidden = !open;
    sidebar.inert = matchMedia("(max-width: 760px)").matches && !open;
    $("menu-toggle").setAttribute("aria-expanded", String(open));
    $("menu-toggle").setAttribute(
      "aria-label",
      open ? "Close navigation" : "Open navigation",
    );
    if (open)
      sidebar.querySelector(".nav-link.active")?.focus({ preventScroll: true });
  }
  const initialTheme = readPref("tts-theme", "light");
  setTheme(initialTheme === "dark" ? "dark" : "light");
  setRail(readPref("tts-compact-nav", "0") === "1");
  $("theme-toggle").onclick = () =>
    setTheme(root.dataset.theme === "dark" ? "light" : "dark");
  $("rail-toggle").onclick = () =>
    setRail(!document.body.classList.contains("compact-nav"));
  $("menu-toggle").onclick = () => toggleMobile(!mobileOpen);
  $("app-backdrop").onclick = () => toggleMobile(false);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && mobileOpen) {
      toggleMobile(false);
      $("menu-toggle").focus();
    }
  });
  matchMedia("(min-width: 761px)").addEventListener("change", () =>
    toggleMobile(false),
  );
  toggleMobile(false);
  for (const link of document.querySelectorAll(".nav-link")) {
    if (link.dataset.nav === document.body.dataset.page) {
      link.classList.add("active");
      link.setAttribute("aria-current", "page");
    }
  }
  async function request(path, data, raw = false) {
    const headers =
      data === undefined
        ? {}
        : {
            "X-TTS-Admin": "1",
            "Content-Type": raw
              ? "application/octet-stream"
              : "application/json",
          };
    const response = await fetch(path, {
      method: data === undefined ? "GET" : "POST",
      headers,
      body: data === undefined ? undefined : raw ? data : JSON.stringify(data),
      cache: "no-store",
    });
    if (!response.ok) {
      let message = "Request failed (" + response.status + ")";
      try {
        message = (await response.json()).error || message;
      } catch {}
      throw new Error(message);
    }
    return response;
  }
  async function json(path, data, raw = false) {
    return (await request(path, data, raw)).json();
  }
  function statusBadge(text, state) {
    const el = element("span", undefined, "state-badge state-" + state);
    el.append(
      element("span", undefined, "status-dot"),
      document.createTextNode(text),
    );
    return el;
  }
  let noticeTimer;
  function notify(message, error = false) {
    const box = $("notice");
    if (!box) return;
    box.textContent = message;
    box.hidden = !message;
    box.classList.toggle("error", error);
    clearTimeout(noticeTimer);
    if (message && !error)
      noticeTimer = setTimeout(() => {
        box.hidden = true;
      }, 6500);
  }
  const number = (value) => Number(value || 0).toLocaleString();
  function duration(seconds) {
    if (!Number.isFinite(seconds)) return "—";
    if (seconds >= 3600)
      return (
        Math.floor(seconds / 3600) +
        "h " +
        Math.floor((seconds % 3600) / 60) +
        "m"
      );
    if (seconds >= 60)
      return Math.floor(seconds / 60) + "m " + Math.floor(seconds % 60) + "s";
    return seconds.toFixed(1) + "s";
  }
  const timestamp = (seconds) =>
    seconds
      ? new Date(seconds * 1000).toLocaleString(undefined, {
          month: "short",
          day: "numeric",
          hour: "2-digit",
          minute: "2-digit",
        })
      : "—";
  window.AppUI = {
    icon,
    element,
    request,
    json,
    notify,
    statusBadge,
    number,
    duration,
    timestamp,
  };
  async function refreshHealth() {
    try {
      const state = await json("/api/status");
      const total = state.cm5_configured ? 2 : 1,
        online =
          Number(state.worker_ready) +
          Number(state.cm5_configured && state.cm5_online);
      const label = online + " of " + total + " nodes online";
      $("shell-health").textContent =
        online === total ? "Cluster online" : label;
      $("shell-health-short").textContent = online + "/" + total + " online";
      $("shell-health").parentElement.setAttribute("aria-label", label);
      $("cluster-label").textContent = label;
      for (const id of ["cluster-dot", "shell-health-dot"])
        $(id).className =
          "status-dot " +
          (online === total
            ? "is-online"
            : online
              ? "is-warning"
              : "is-offline");
      $("shell-count").textContent = number(state.active_jobs);
      $("shell-count").hidden = state.active_jobs === 0;
    } catch {
      $("shell-health").textContent = "Connection unavailable";
      $("shell-health-short").textContent = "Offline";
      $("shell-health").parentElement.setAttribute(
        "aria-label",
        "Connection unavailable",
      );
      $("cluster-label").textContent = "Disconnected";
      $("cluster-dot").className = "status-dot is-offline";
      $("shell-health-dot").className = "status-dot is-offline";
    }
  }
  refreshHealth();
  setInterval(() => {
    if (!document.hidden) refreshHealth();
  }, 7000);
})();
