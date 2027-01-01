/* Pointer interactions on the canvases. Tracks and maps: hover = cursor, drag = selection, click = position. Overview:
   drag = zoom. */

import { S } from "./state.js";
import { clamp } from "./formats.js";
import { timeAtPointer } from "./plot.js";
import { paintFollow, writeHash } from "./view.js";
import { seek, setSelection } from "./playback.js";
import { togglePick } from "./dash.js";

/** @type {{ canvas: HTMLCanvasElement | null, x: number, from: number, moved: boolean }} */
const drag = { canvas: null, x: 0, from: 0, moved: false };
const DRAGGABLE = new Set(["lane", "card", "when", "mini"]);
function pointerCanvas(event) {
  const canvas = event.target.closest && event.target.closest("canvas[data-k]");
  return canvas && DRAGGABLE.has(canvas.dataset.k) ? canvas : null;
}
export function onPointerDown(event) {
  const canvas = pointerCanvas(event);
  if (!canvas || event.button !== 0 || !S.info) return;
  const t = timeAtPointer(canvas, event);
  if (t === null) return;
  event.preventDefault();
  canvas.setPointerCapture(event.pointerId);
  Object.assign(drag, { canvas, x: event.clientX, from: t, moved: false });
  S.dragZoom = null;
}
export function onPointerMove(event) {
  if (drag.canvas) {
    if (Math.abs(event.clientX - drag.x) > 4) drag.moved = true;
    if (!drag.moved) return;
    const t = timeAtPointer(drag.canvas, event);
    if (drag.canvas.dataset.k === "mini") S.dragZoom = [Math.min(drag.from, t), Math.max(drag.from, t)];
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
export function onPointerUp(event) {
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
    const [a, b] = S.dragZoom || [0, 0];
    S.dragZoom = null;
    if (b - a >= 2) { S.zoom = [a, b]; S.follow = 0; if (S.t < a || S.t > b) S.t = a; }
    S.dirty = true;
    paintFollow();
    writeHash();
  } else setSelection(drag.from, t);
}
// The browser took the gesture over (vertical swipe = scroll): neither a selection nor a jump in time.
export function onPointerCancel() {
  if (!drag.canvas) return;
  drag.canvas = null;
  S.dragZoom = null;
  S.hoverT = null;
  S.dirty = true;
}
export function onPointerLeave(event) {
  if (drag.canvas || !pointerCanvas(event)) return;
  S.hoverT = null;
  S.dirty = true;
}
export function onViewClick(event) {
  const jump = event.target.closest(".jump[data-t]");
  if (jump && jump.dataset.t !== "") { S.playing = false; seek(Number(jump.dataset.t)); return; }
  const pick = event.target.closest("[data-pick]");
  if (pick) togglePick(pick.dataset.pick);
}
