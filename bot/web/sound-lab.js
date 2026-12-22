"use strict";
const $ = (id) => document.getElementById(id);
let ready = false,
  mixing = false,
  mixUrl = null;
function controls() {
  $("mix-render").disabled = mixing || !ready;
}
async function refresh() {
  try {
    const state = await window.AppUI.json("/api/state");
    ready = state.cm5_online && state.cm5?.mix_demo;
    if (!mixing && !mixUrl)
      $("mix-status").textContent = ready
        ? "Reference mixer ready"
        : "Reference mixer unavailable";
  } catch (error) {
    ready = false;
    window.AppUI.notify(error.message, true);
  }
  controls();
}
for (const name of ["music", "ambience", "effect", "offset"]) {
  $(name).oninput = () => {
    $(name + "-value").textContent =
      name === "offset"
        ? (Number($(name).value) / 1000).toFixed(1) + " s"
        : $(name).value + "%";
  };
}
$("mix-render").onclick = async () => {
  mixing = true;
  controls();
  $("mix-status").textContent = "Mixing on the Orange Pi…";
  try {
    const start = performance.now();
    const response = await window.AppUI.request("/api/sandbox/mix", {
      music: Number($("music").value) / 100,
      ambience: Number($("ambience").value) / 100,
      effect: Number($("effect").value) / 100,
      offset_ms: Number($("offset").value),
    });
    const blob = await response.blob();
    if (mixUrl) URL.revokeObjectURL(mixUrl);
    mixUrl = URL.createObjectURL(blob);
    $("adjusted-audio").src = mixUrl;
    $("mixed-download").href = mixUrl;
    $("mixed-output").hidden = false;
    $("mix-status").textContent =
      "Mix ready · " + ((performance.now() - start) / 1000).toFixed(2) + " s";
  } catch (error) {
    $("mix-status").textContent = error.message;
  } finally {
    mixing = false;
    refresh();
  }
};
refresh();
setInterval(() => {
  if (!document.hidden) refresh();
}, 5000);
