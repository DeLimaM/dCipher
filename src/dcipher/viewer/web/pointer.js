/* Position, playback, selection, zoom and pointer interactions on the canvases. */
"use strict";

/* ---------- position, selection, zoom ---------- */
function seek(t) {
  S.t = clamp(t, 0, S.duration);
  if (S.scope === "live") S.follow = S.t >= S.duration - 1;
  S.dirty = true;
}
function togglePlay() {
  if (!S.info || S.scope === "all") return;
  if (S.scope === "live") {
    S.follow = !S.follow;
    S.playing = false;
    if (S.follow) S.t = S.duration;
  } else {
    const start = S.sel ? S.sel[0] : S.zoom ? S.zoom[0] : 0;
    if (!S.playing && S.t >= (S.sel ? S.sel[1] : S.zoom ? S.zoom[1] : S.duration) - 0.05) S.t = start;
    S.playing = !S.playing;
  }
  S.dirty = true;
  paintTransport();
}
function setSelection(a, b) {
  const low = Math.max(0, Math.min(a, b)), high = Math.min(S.duration, Math.max(a, b));
  S.sel = high - low >= 1 ? [low, high] : null;
  afterSelection();
}
function clearSelection() { S.sel = null; afterSelection(); }
function afterSelection() {
  if (S.page === "stats") render();
  else { S.dirty = true; paintTransport(); }
  writeHash();
}
/* The instant of a min or a max: in the open trip, or in the one where it happened. */
function openMoment(tripId, t) {
  S.page = "dash";
  if (S.info && S.info.id === tripId) {
    if (S.scope === "all") S.scope = S.info.live ? "live" : "trip";
    S.playing = false;
    if (S.zoom && (t < S.zoom[0] || t > S.zoom[1])) S.zoom = null;
    seek(t);
    if (S.scope === "live") S.follow = false;
    render();
    return;
  }
  const trip = S.sessions.find((s) => s.id === tripId);
  S.scope = trip && trip.live ? "live" : "trip";
  openSession(tripId, { t }).catch(() => {});
}

/* Tracks and maps: hover = cursor, drag = selection, click = position. Overview: drag = zoom. */
const drag = { canvas: null, x: 0, from: 0, moved: false, zoom: null };
const DRAGGABLE = new Set(["strip", "card", "mini", "lanes", "chrono"]);
function pointerCanvas(event) {
  const canvas = event.target.closest && event.target.closest("canvas[data-k]");
  return canvas && DRAGGABLE.has(canvas.dataset.k) ? canvas : null;
}
function onPointerDown(event) {
  const canvas = pointerCanvas(event);
  if (!canvas || event.button !== 0 || !S.info) return;
  const t = timeAtPointer(canvas, event);
  if (t === null) return;
  event.preventDefault();
  canvas.setPointerCapture(event.pointerId);
  Object.assign(drag, { canvas, x: event.clientX, from: t, moved: false, zoom: null });
}
function onPointerMove(event) {
  if (drag.canvas) {
    if (Math.abs(event.clientX - drag.x) > 4) drag.moved = true;
    if (!drag.moved) return;
    const t = timeAtPointer(drag.canvas, event);
    if (drag.canvas.dataset.k === "mini") drag.zoom = [Math.min(drag.from, t), Math.max(drag.from, t)];
    else S.sel = [Math.min(drag.from, t), Math.max(drag.from, t)];
    S.hoverT = drag.canvas.dataset.k === "mini" ? null : t;
    S.dirty = true;
    return;
  }
  const canvas = pointerCanvas(event);
  if (!canvas || canvas.dataset.k === "mini") return;
  const t = timeAtPointer(canvas, event);
  if (t !== S.hoverT) { S.hoverT = t; S.dirty = true; }
}
function onPointerUp(event) {
  const canvas = drag.canvas;
  if (!canvas) return;
  drag.canvas = null;
  const t = timeAtPointer(canvas, event);
  if (!drag.moved) {
    if (canvas.dataset.k === "mini" && S.zoom && (t < S.zoom[0] || t > S.zoom[1])) {
      const half = (S.zoom[1] - S.zoom[0]) / 2; // the zoom follows the chosen position
      const centre = clamp(t, half, S.duration - half);
      S.zoom = [centre - half, centre + half];
    }
    seek(t);
    return;
  }
  if (canvas.dataset.k === "mini") {
    const [a, b] = drag.zoom || [0, 0];
    drag.zoom = null;
    if (S.scope !== "live" && b - a >= 2) { S.zoom = [a, b]; if (S.t < a || S.t > b) S.t = a; }
    S.dirty = true;
    writeHash();
  } else setSelection(drag.from, t);
}
// The browser took the gesture over (vertical swipe = scroll): neither a selection nor a jump in time.
function onPointerCancel() {
  if (!drag.canvas) return;
  drag.canvas = null;
  drag.zoom = null;
  S.hoverT = null;
  S.dirty = true;
}
function onPointerLeave(event) {
  if (drag.canvas || !pointerCanvas(event)) return;
  S.hoverT = null;
  S.dirty = true;
}
function onViewClick(event) {
  const jump = event.target.closest(".jump[data-t]");
  if (jump && jump.dataset.t !== "") { S.playing = false; seek(Number(jump.dataset.t)); if (S.scope === "live") S.follow = false; return; }
  if (event.target.closest("[data-lcd]")) { nextLcdPage(); return; }
  const pick = event.target.closest("[data-pick]");
  if (pick && !event.target.closest("button")) togglePick(pick.dataset.pick);
}
function onViewKey(event) {
  if (event.key !== "Enter" && event.key !== " ") return;
  const pick = event.target.closest && event.target.closest("[data-pick]");
  if (!pick || pick !== event.target) return;
  event.preventDefault();
  event.stopPropagation();
  togglePick(pick.dataset.pick);
}
function resetZoom() {
  S.zoom = null;
  S.sel = null;
  afterSelection();
}
