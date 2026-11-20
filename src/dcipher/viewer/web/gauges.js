/* Canvas drawing: gauges, g circle, trip overview, engine map, and the DRAW table that picks a drawing per canvas. */
"use strict";

/* ----------- gauges ---------- */
// Full scale and ticks of the dashboard gauges.
const DIALS = {
  speed: { max: 140, ticks: [0, 40, 80, 120] },
  rpm: { max: 5000, ticks: [0, 1000, 2000, 3000, 4000] },
  power: { max: 90, ticks: [0, 30, 60, 90] },
  torque: { max: 220, ticks: [0, 100, 200] },
};
function drawDial(canvas) {
  const id = canvas.dataset.m;
  const dial = DIALS[id];
  const value = valueOf(id, cursorT());
  const [a, b] = statsRange();
  const stats = rangeStats(id, a, b);
  const size = sizes.get(canvas);
  const key = [size && size.w, size && size.h, themeStamp, value === null ? "-" : Math.round((value / dial.max) * 400), stats ? Math.round((stats.max / dial.max) * 400) : "-"].join("|");
  if (canvas._key === key) return;
  const box = prep(canvas);
  if (!box) return;
  canvas._key = key;
  const { ctx, w, h } = box;
  const cx = w / 2, cy = h * 0.54, r = Math.min(w, h) * 0.32, lw = Math.min(w, h) * 0.062;
  const a0 = Math.PI * 0.75, a1 = Math.PI * 2.25;
  const angle = (v) => a0 + (clamp(v, 0, dial.max) / dial.max) * (a1 - a0);
  ctx.lineCap = "round";
  ctx.lineWidth = lw;
  ctx.strokeStyle = C.grid;
  ctx.beginPath();
  ctx.arc(cx, cy, r, a0, a1);
  ctx.stroke();
  if (value !== null) {
    ctx.strokeStyle = colorOf(id);
    ctx.beginPath();
    ctx.arc(cx, cy, r, a0, Math.max(a0 + 0.001, angle(value)));
    ctx.stroke();
  }
  if (stats) {
    const m = angle(stats.max);
    ctx.strokeStyle = C.ink;
    ctx.lineWidth = 2.5;
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(m) * (r - lw * 0.85), cy + Math.sin(m) * (r - lw * 0.85));
    ctx.lineTo(cx + Math.cos(m) * (r + lw * 0.85), cy + Math.sin(m) * (r + lw * 0.85));
    ctx.stroke();
  }
  ctx.fillStyle = C.ink3;
  ctx.font = font(Math.max(10, r * 0.12));
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  for (const tick of dial.ticks) {
    const m = angle(tick), rr = r + lw * 1.55;
    ctx.fillText(String(tick), cx + Math.cos(m) * rr, cy + Math.sin(m) * rr);
  }
}
/* g circle: the current point and its trail over the last 8 seconds. */
const G_RANGE = 0.6;
function drawG(canvas) {
  const t = cursorT();
  const size = sizes.get(canvas);
  const key = [size && size.w, size && size.h, themeStamp, Math.round(t * 10), S.version].join("|");
  if (canvas._key === key) return;
  const box = prep(canvas);
  if (!box) return;
  canvas._key = key;
  const { ctx, w, h } = box;
  const cx = w / 2, cy = h * 0.46, r = Math.min(w, h * 0.86) * 0.4;
  ctx.lineWidth = 1.2;
  ctx.strokeStyle = C.grid;
  for (const f of [1, 0.5]) { ctx.beginPath(); ctx.arc(cx, cy, r * f, 0, 7); ctx.stroke(); }
  ctx.beginPath();
  ctx.moveTo(cx - r, cy); ctx.lineTo(cx + r, cy); ctx.moveTo(cx, cy - r); ctx.lineTo(cx, cy + r);
  ctx.stroke();
  ctx.fillStyle = C.ink3;
  ctx.font = font(Math.max(10, r * 0.13));
  ctx.textAlign = "left";
  ctx.textBaseline = "bottom";
  ctx.fillText(`${G_RANGE / 2} g`, cx + r * 0.5 + 3, cy - 3);
  const color = colorOf("lat_g");
  for (let k = 8; k >= 0; k--) {
    const lx = valueOf("lat_g", t - k), ly = valueOf("long_g", t - k);
    if (lx === null || ly === null) continue;
    const px = cx + (clamp(lx, -G_RANGE, G_RANGE) / G_RANGE) * r, py = cy - (clamp(ly, -G_RANGE, G_RANGE) / G_RANGE) * r;
    ctx.globalAlpha = k === 0 ? 1 : 0.5 * (1 - k / 9);
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(px, py, k === 0 ? r * 0.07 : r * 0.045, 0, 7);
    ctx.fill();
  }
  ctx.globalAlpha = 1;
}

/* ---------- trip overview (bottom bar) ---------- */
function drawOverviewBase(canvas) {
  if (!canvas._base) canvas._base = document.createElement("canvas");
  const box = prep(canvas, canvas._base);
  if (!box) return;
  const { ctx, w, h } = box;
  const line = resolve("speed") || resolve("rpm");
  if (!line || !S.duration) return;
  const extent = extentOf(line) || [0, 1];
  const top = Math.max(extent[1], 1);
  const X = (t) => (t / S.duration) * w, Y = (v) => h - 2 - (Math.max(v, 0) / top) * (h - 6);
  const segments = tracePoints(line, 0, S.duration, X, Y);
  const color = colorOf(line.measure.id);
  ctx.globalAlpha = 0.3;
  ctx.fillStyle = color;
  for (const seg of segments) {
    ctx.beginPath();
    ctx.moveTo(seg[0], h);
    for (let i = 0; i < seg.length; i += 2) ctx.lineTo(seg[i], seg[i + 1]);
    ctx.lineTo(seg[seg.length - 2], h);
    ctx.closePath();
    ctx.fill();
  }
  ctx.globalAlpha = 1;
  ctx.lineWidth = 1.5;
  ctx.strokeStyle = color;
  for (const seg of segments) {
    ctx.beginPath();
    ctx.moveTo(seg[0], seg[1]);
    for (let i = 2; i < seg.length; i += 2) ctx.lineTo(seg[i], seg[i + 1]);
    ctx.stroke();
  }
}
function drawOverview(canvas) {
  const size = sizes.get(canvas);
  if (!size) return;
  const key = [size.w, size.h, devicePixelRatio, themeStamp, S.version, S.info && S.info.id].join("|");
  if (canvas._key !== key) { drawOverviewBase(canvas); canvas._key = key; }
  const box = prep(canvas);
  if (!box) return;
  const { ctx, w, h } = box;
  if (canvas._base.width) ctx.drawImage(canvas._base, 0, 0, w, h);
  canvas._geo = { padL: 0, padR: 0, w, v0: 0, v1: Math.max(S.duration, 1) };
  const X = (t) => (t / Math.max(S.duration, 1)) * w;
  ctx.fillStyle = C.ink;
  const zoom = drag.zoom || S.zoom; // while dragging, the upcoming zoom
  if (zoom) {
    const a = X(zoom[0]), b = X(zoom[1]);
    ctx.globalAlpha = 0.12;
    ctx.fillRect(a, 0, b - a, h);
    ctx.globalAlpha = 1;
    ctx.strokeStyle = C.ink;
    ctx.lineWidth = 1.5;
    ctx.strokeRect(a + 0.75, 0.75, Math.max(b - a - 1.5, 1), h - 1.5);
  }
  if (S.sel) {
    ctx.globalAlpha = 0.09;
    ctx.fillRect(X(S.sel[0]), 0, X(S.sel[1]) - X(S.sel[0]), h);
    ctx.globalAlpha = 1;
  }
  const x = Math.round(X(cursorT())) + 0.5;
  ctx.strokeStyle = C.ink;
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.moveTo(x, 0);
  ctx.lineTo(x, h);
  ctx.stroke();
}

/* ---------- engine map: time spent per engine speed × torque cell (or load, or boost) ---------- */
function drawHeat(canvas) {
  const heat = canvas._heat;
  const size = sizes.get(canvas);
  const key = [size && size.w, size && size.h, themeStamp, REM].join("|");
  if (!heat || canvas._key === key) return;
  const box = prep(canvas);
  if (!box) return;
  canvas._key = key;
  const { ctx, w, h } = box;
  const rows = heat.cells.length;
  let cols = 12;
  heat.cells.forEach((row) => row.forEach((v, i) => { if (v && i + 1 > cols) cols = i + 1; }));
  const padL = 2.2 * REM, padB = 1.1 * REM;
  const cw = (w - padL) / cols, ch = (h - padB) / rows;
  const top = Math.log1p(heat.max || 1);
  ctx.fillStyle = colorOf("rpm");
  heat.cells.forEach((row, ri) => row.forEach((v, ci) => {
    if (!v || ci >= cols) return;
    ctx.globalAlpha = 0.12 + (0.88 * Math.log1p(v)) / top;
    ctx.fillRect(padL + ci * cw + 0.5, h - padB - (ri + 1) * ch + 0.5, cw - 1, ch - 1);
  }));
  ctx.globalAlpha = 1;
  ctx.fillStyle = C.ink3;
  ctx.font = font(0.7 * REM);
  ctx.textBaseline = "alphabetic";
  ctx.textAlign = "center";
  const xStep = niceStep(cols * heat.x_step, 4);
  for (let v = 0; v <= cols * heat.x_step; v += xStep) {
    const x = padL + (v / heat.x_step) * cw;
    if (x < w - 8) ctx.fillText(String(v), x, h - 2);
  }
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  const yHigh = heat.y_min + rows * heat.y_step;
  for (const v of niceTicks(heat.y_min, yHigh, 3)) {
    const y = h - padB - ((v - heat.y_min) / heat.y_step) * ch;
    if (y > 6 && y < h - padB) ctx.fillText(num(v, heat.y_step < 0.5 ? 1 : 0), padL - 5, y);
  }
  canvas._geo = { padL, padB, cw, ch, cols, rows };
}

const DRAW = { strip: drawStrip, card: drawStrip, spark: drawStrip, dial: drawDial, g: drawG, mini: drawOverview, heat: drawHeat };
