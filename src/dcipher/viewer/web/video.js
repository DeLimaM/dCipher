/* Export d'un trajet en vidéo : dessinée et encodée par le NAS (iGPU), gardée dans son cache.
   Ici, seulement le choix des options, le suivi et la lecture : le navigateur n'encode rien. */
"use strict";

const VIDEO_SPEEDS = [1, 2, 4, 8, 16, 32];
const VIDEO_WINDOWS = [[60, "1 min"], [120, "2 min"], [300, "5 min"]];
const VIDEO_BITRATES = { 1080: 5e6, 720: 3e6 };
const VIDEO_MAX_BYTES = 1.5e9;
const VIDEO_POLL_MS = 700;

function videoSizeText(bytes) {
  return bytes >= 1e9 ? `${num(bytes / 1e9, 1)} GB` : `${num(bytes / 1e6, 0)} MB`;
}
async function videoCall(url, init) {
  const response = await fetch(url, init);
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.error || `error ${response.status}`);
  return body;
}
function openVideoDialog() {
  if (!S.info) return;
  const dialog = $("videodialog");
  const body = $("videobody");
  const close = el("button", { type: "button", class: "btn", text: "Close" });
  let watching = 0; // chaque suivi a son numéro : fermer ou relancer arrête le précédent
  close.addEventListener("click", () => { watching++; dialog.close(); });
  dialog.onclose = () => { watching++; };
  const start = S.sel ? S.sel[0] : 0;
  const end = S.sel ? S.sel[1] : S.duration;
  const length = end - start;
  const choice = { speed: VIDEO_SPEEDS.find((speed) => length / speed <= 180) || 32, quality: 1080, window: 120 };
  let job = null;

  const group = (label, entries, key, refresh) => {
    const buttons = el("div", { class: "seg", role: "group", "aria-label": label });
    for (const [value, text] of entries) {
      const button = el("button", { type: "button", text, class: choice[key] === value ? "on" : "" });
      button.addEventListener("click", () => {
        choice[key] = value;
        buttons.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b === button));
        refresh();
      });
      buttons.append(button);
    }
    return el("label", { class: "vrow" }, el("span", { text: label }), buttons);
  };
  const estimate = el("p", { class: "muted" });
  const action = el("button", { type: "button", class: "btn primary", text: "Create video" });
  const progress = el("progress", { max: "1", value: "0", hidden: true });
  const message = el("p", { "aria-live": "polite" });
  const refresh = () => {
    const seconds = length / choice.speed;
    const bytes = (seconds * VIDEO_BITRATES[choice.quality]) / 8;
    const tooBig = bytes > VIDEO_MAX_BYTES;
    estimate.textContent = `${duration(seconds)} video, ${videoSizeText(bytes)} at most.${tooBig ? " Too large: raise the speed or shorten the section." : ""}`;
    action.disabled = tooBig;
  };
  const idle = () => {
    job = null;
    action.textContent = "Create video";
    progress.hidden = true;
  };
  const showReady = (state) => {
    const file = `/api/video/${state.key}/file`;
    const link = el("a", { href: `${file}?download=1`, download: state.name, class: "btn primary", text: `Save (${videoSizeText(state.size)})` });
    message.replaceChildren(
      el("p", { text: `${state.cached ? "Already rendered" : "Video ready"}: ${state.name}.` }),
      el("video", { src: file, controls: true, preload: "metadata", class: "preview" }),
      link,
    );
  };
  const follow = async (first) => {
    const mine = ++watching;
    const began = performance.now();
    let state = first;
    job = state.key;
    action.textContent = "Cancel";
    progress.hidden = false;
    message.textContent = "Waiting for the NAS…";
    try {
      while (mine === watching) {
        if (state.state === "ready") { showReady(state); return; }
        if (state.state === "failed") throw new Error(state.error || "rendering failed");
        if (state.state === "cancelled") { message.textContent = "Export cancelled."; return; }
        if (state.state === "rendering") {
          progress.value = state.progress;
          const spent = (performance.now() - began) / 1000;
          message.textContent = `Rendering on the NAS ${num(100 * state.progress, 0)}%${state.progress > 0.05 ? `, about ${duration(spent / state.progress - spent)} left` : ""}. You can close this window: the NAS keeps going.`;
        }
        await new Promise((resolve) => { setTimeout(resolve, VIDEO_POLL_MS); });
        if (mine === watching) state = await videoCall(`/api/video/${state.key}`);
      }
    } catch (error) {
      if (mine === watching) message.textContent = `Export failed: ${error.message}`;
    } finally {
      if (mine === watching) idle();
    }
  };

  const scope = S.sel ? `Section ${elapsed(start)} – ${elapsed(end)} (${duration(length)})` : `Whole trip (${duration(length)})`;
  body.replaceChildren(
    el("h2", { text: "Export video" }),
    el("p", {}, el("strong", { text: scope }), S.sel ? null : el("span", { class: "muted", text: " · select a section in Charts to limit it" })),
    group("Speed", VIDEO_SPEEDS.map((v) => [v, `×${v}`]), "speed", refresh),
    group("Quality", [[1080, "1080p"], [720, "720p"]], "quality", refresh),
    group("Chart window", VIDEO_WINDOWS, "window", refresh),
    estimate, progress, message,
    el("div", { class: "toolbar" }, action, close),
  );
  refresh();
  action.addEventListener("click", async () => {
    if (job) {
      await videoCall(`/api/video/${job}`, { method: "DELETE" }).catch(() => {});
      return; // le suivi voit l'état « cancelled » à son prochain passage
    }
    try {
      follow(await videoCall("/api/video", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session: S.info.id, start, end, ...choice, utc_offset_min: -new Date((S.t0 + start) * 1000).getTimezoneOffset() }),
      }));
    } catch (error) {
      message.textContent = `Export failed: ${error.message}`;
    }
  });
  dialog.showModal();
}
$("exportvideo").addEventListener("click", openVideoDialog);
