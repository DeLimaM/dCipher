/* Position, playback, selection and zoom of the open trip. */

import { S } from "./state.js";
import { clamp } from "./formats.js";
import { playSpan } from "./plot.js";
import { paintFollow, paintTransport, render, writeHash } from "./view.js";
import { openSession } from "./trips.js";

/* ---------- position, selection, zoom ---------- */
export function seek(t) {
  S.t = clamp(t, 0, S.duration);
  S.dirty = true;
}
export function togglePlay() {
  if (!S.info || S.scope === "all") return;
  const [start, end] = playSpan();
  if (!S.playing && S.t >= end - 0.05) S.t = start;
  S.playing = !S.playing;
  S.dirty = true;
  paintTransport();
}
export function setSelection(a, b) {
  const low = Math.max(0, Math.min(a, b)), high = Math.min(S.duration, Math.max(a, b));
  S.sel = high - low >= 1 ? [low, high] : null;
  afterSelection();
}
export function clearSelection() { S.sel = null; afterSelection(); }
function afterSelection() {
  if (S.page === "stats") render();
  else { S.dirty = true; paintTransport(); }
  writeHash();
}
/* The instant of a min or a max: in the open trip, or in the one where it happened. */
export function openMoment(tripId, t) {
  S.page = "dash";
  if (S.info && S.info.id === tripId) {
    if (S.scope === "all") S.scope = "trip";
    S.playing = false;
    if (S.zoom && (t < S.zoom[0] || t > S.zoom[1])) S.zoom = null;
    seek(t);
    render();
    return;
  }
  S.scope = "trip";
  openSession(tripId, { t }).catch(() => {});
}
/* Tracks and maps: hover = cursor, drag = selection, click = position. Overview: drag = zoom. */
/* The tracks follow the playback, `seconds` around it; 0: the whole trip again. */
export function setFollow(seconds) {
  S.follow = seconds;
  S.zoom = null;
  S.dirty = true;
  paintFollow();
  writeHash();
}
export function resetZoom() {
  S.zoom = null;
  S.follow = 0;
  S.sel = null;
  paintFollow();
  afterSelection();
}
