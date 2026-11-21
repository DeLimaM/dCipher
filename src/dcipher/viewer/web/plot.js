/* Canvas drawing, shared helpers and tracks (strips, cards); the cluster: cluster.js; the rest: gauges.js.
   A track keeps its background (grid, curves) in an off-screen canvas, redrawn only when the view moves by a pixel,
   or the data or size change: on each frame, only the cursor and the selection are redrawn on top. */
"use strict";

const TYPES = ["speed", "rpm", "power", "pedal", "pressure", "fuel", "temperature", "neutral"];
const C = {};
let themeStamp = 0;
let REM = 16;
function readColors() {
  const style = getComputedStyle(document.documentElement);
  for (const name of ["ink", "ink2", "ink3", "grid", "line", "surface", "surface2", "alert", ...TYPES.map((t) => `c-${t}`)]) {
    C[name] = style.getPropertyValue(`--${name}`).trim();
  }
  REM = parseFloat(style.fontSize) || 16;
  themeStamp += 1;
}
function typeColor(type) { return C[`c-${type}`] || C.ink; }
function colorOf(id) { return typeColor(typeOf(id)); }
const font = (px, weight = 400) => `${weight} ${px}px B612, system-ui, sans-serif`;
const clamp = (v, a, b) => (v < a ? a : v > b ? b : v);
/* Diagonal hatching: the second state of a mark (lag, engine braking, negative part, alert zone) without a second colour. */
const hatchTiles = new Map();
function hatch(ctx, color, gap = 4, width = 1.4) {
  const ratio = devicePixelRatio || 1;
  const key = [color, gap, width, ratio].join("|");
  if (!hatchTiles.has(key)) {
    const size = Math.max(2, Math.round(gap * 2 * ratio));
    const tile = document.createElement("canvas");
    tile.width = tile.height = size;
    const g = tile.getContext("2d");
    g.strokeStyle = color;
    g.lineWidth = width * ratio;
    g.beginPath();
    for (const o of [-size, 0, size]) { g.moveTo(o, size); g.lineTo(o + size, 0); }
    g.stroke();
    hatchTiles.set(key, tile);
  }
  const pattern = ctx.createPattern(hatchTiles.get(key), "repeat");
  pattern.setTransform(new DOMMatrix().scale(1 / ratio));
  return pattern;
}

/* Display size of the canvases, followed by an observer: reading it on each frame would force a layout. */
const sizes = new WeakMap();
const sizeWatch = new ResizeObserver((entries) => {
  for (const entry of entries) {
    const box = entry.contentRect;
    sizes.set(entry.target, { w: box.width, h: box.height });
  }
  S.dirty = true;
});
function watchSize(canvas) { sizeWatch.observe(canvas); }
function prep(canvas, target = canvas) {
  const size = sizes.get(canvas);
  if (!size || size.w < 2 || size.h < 2) return null;
  const ratio = devicePixelRatio || 1;
  const bw = Math.round(size.w * ratio), bh = Math.round(size.h * ratio);
  if (target.width !== bw || target.height !== bh) { target.width = bw; target.height = bh; }
  const ctx = target.getContext("2d");
  ctx.setTransform(bw / size.w, 0, 0, bh / size.h, 0, 0);
  ctx.clearRect(0, 0, size.w, size.h);
  return { ctx, w: size.w, h: size.h, bw, bh };
}

/* The span shown: live, the window ending at the followed instant; otherwise the whole trip or the zoom. */
function currentView() {
  if (S.scope === "live") {
    const end = S.follow ? S.duration : S.t;
    return [end - S.win, end];
  }
  return S.zoom || [0, Math.max(S.duration, 1)];
}
function cursorT() { return S.hoverT !== null ? S.hoverT : S.t; }
function statsRange() {
  const [v0, v1] = currentView();
  if (S.sel) return S.sel;
  // Live, the bounds move on each frame: rounded to half a second, the statistics stay cached.
  return S.scope === "live" ? [Math.floor(v0 * 2) / 2, Math.floor(v1 * 2) / 2] : [v0, v1];
}

/* ---------- tracks ---------- */
const LAYOUT = { strip: { labels: true }, card: { labels: false } };
function stripScale(ids) {
  const scales = ids.map(scaleOf);
  if (scales.length === 1) return scales[0];
  const low = Math.min(...scales.map((s) => s.low)), high = Math.max(...scales.map((s) => s.high));
  return { low, high, ticks: niceTicks(low, high, 3) };
}
function geometry(canvas, w, h) {
  const kind = LAYOUT[canvas.dataset.k];
  const axis = canvas.dataset.axis === "1";
  return { padL: kind.labels ? 2.5 * REM : 0.25 * REM, padR: kind.labels ? 0.5 * REM : 0.25 * REM, padT: 0.55 * REM, padB: axis ? 1.2 * REM : 0.3 * REM };
}
/* Points of a curve, reduced to the pixel column: first, min, max, last. Extremes stay visible. */
function tracePoints(line, v0, v1, X, Y) {
  const { t, v } = S.data[line.s];
  const step = isOnChange(line.s);
  const first = Math.max(indexAt(t, v0), 0);
  const last = Math.min(indexAt(t, v1) + 1, t.length - 1);
  const segments = [];
  let seg = null, col = NaN, fy = 0, lo = 0, hi = 0, ly = 0, prevT = -Infinity;
  const flush = () => {
    if (Number.isNaN(col)) return;
    seg.push(col, fy);
    if (lo !== fy) seg.push(col, lo);
    if (hi !== lo) seg.push(col, hi);
    if (ly !== hi) seg.push(col, ly);
  };
  for (let i = first; i <= last; i++) {
    const value = scaledOf(line, v[i]);
    if (value === null || Number.isNaN(value)) continue;
    const x = Math.round(X(t[i])), y = Y(value);
    if (!seg || (!step && t[i] - prevT > HOLD_CAP)) { flush(); seg = []; segments.push(seg); col = NaN; }
    prevT = t[i];
    if (x !== col) {
      const held = ly;
      const had = !Number.isNaN(col);
      flush();
      if (step && had) seg.push(x, held); // on-change frame: the value holds until the next one
      col = x; fy = lo = hi = ly = y;
    } else {
      if (y < lo) lo = y;
      if (y > hi) hi = y;
      ly = y;
    }
  }
  flush();
  if (step && seg && seg.length) seg.push(Math.round(X(Math.min(v1, S.duration))), ly);
  return segments;
}
/* A curve: `fill` "area" (line and a light area down to the base), "signed" (the area above the base light, below it
   hatched), "line" (line only), "dashed" (a second measure overlaid). */
function strokeSegments(ctx, segments, color, fill, baseY, clipBox) {
  for (const seg of segments) {
    if (seg.length < 2) continue;
    ctx.beginPath();
    ctx.moveTo(seg[0], seg[1]);
    for (let i = 2; i < seg.length; i += 2) ctx.lineTo(seg[i], seg[i + 1]);
    if (seg.length === 2) ctx.lineTo(seg[0] + 1, seg[1]);
    ctx.strokeStyle = color;
    if (fill === "dashed") {
      ctx.lineWidth = 1.6;
      ctx.setLineDash([5, 4]);
      ctx.stroke();
      ctx.setLineDash([]);
      continue;
    }
    ctx.lineWidth = 2;
    ctx.setLineDash([]);
    ctx.stroke();
    if (fill === "line") continue;
    ctx.lineTo(seg[seg.length - 2], baseY);
    ctx.lineTo(seg[0], baseY);
    ctx.closePath();
    ctx.fillStyle = color;
    if (fill === "signed") {
      const [x0, top, x1, bottom] = clipBox;
      ctx.save();
      ctx.clip();
      ctx.globalAlpha = 0.14;
      ctx.fillRect(x0, top, x1 - x0, baseY - top);
      ctx.globalAlpha = 1;
      ctx.fillStyle = hatch(ctx, color, 4, 1.2);
      ctx.fillRect(x0, baseY, x1 - x0, bottom - baseY);
      ctx.restore();
      continue;
    }
    ctx.globalAlpha = 0.14;
    ctx.fill();
    ctx.globalAlpha = 1;
  }
}
/* Threshold zones of a measure, hatched behind the curve: warning, critical, low. */
function drawZones(ctx, id, Y, x0, x1) {
  const m = S.measures[id] || {};
  const band = (a, b, color) => {
    const ya = Y(a), yb = Y(b);
    if (Math.abs(ya - yb) < 1) return;
    ctx.fillStyle = hatch(ctx, color, 4, 1);
    ctx.fillRect(x0, Math.min(ya, yb), x1 - x0, Math.abs(ya - yb));
  };
  if (m.warn !== undefined) band(m.warn, m.crit ?? Infinity, C.ink3);
  if (m.crit !== undefined) band(m.crit, Infinity, C.alert);
  if (m.low !== undefined) band(-Infinity, m.low, C.alert);
}
/* Actual against its setpoint: hatched where the actual lags below it by more than `tol`. */
function hatchGap(ctx, id, ref, X0, x1, v0, v1, Y, tol, color) {
  ctx.beginPath();
  for (let x = Math.ceil(X0); x < x1; x++) {
    const t = v0 + ((x - X0) / (x1 - X0)) * (v1 - v0);
    const a = valueOf(id, t), r = valueOf(ref, t);
    if (a !== null && r !== null && r - a > tol) ctx.rect(x, Y(r), 1, Y(a) - Y(r));
  }
  ctx.fillStyle = hatch(ctx, color, 3, 1.2);
  ctx.fill();
}
/* Samples as dots, then their median per 10 px column. */
function drawCloud(ctx, line, v0, v1, X, Y, color) {
  const { t, v } = S.data[line.s];
  const xs = [], ys = [];
  for (let i = Math.max(indexAt(t, v0), 0); i < t.length && t[i] <= v1; i++) {
    const value = scaledOf(line, v[i]);
    if (value === null) continue;
    xs.push(X(t[i])); ys.push(Y(value));
  }
  ctx.fillStyle = color;
  ctx.globalAlpha = 0.3;
  for (let i = 0; i < xs.length; i++) ctx.fillRect(xs[i] - 1, ys[i] - 1, 2, 2);
  ctx.globalAlpha = 1;
  const med = bucketMedians(xs, ys, 10);
  if (med.length < 4) return;
  ctx.beginPath();
  ctx.moveTo(med[0], med[1]);
  for (let i = 2; i < med.length; i += 2) ctx.lineTo(med[i], med[i + 1]);
  ctx.strokeStyle = color;
  ctx.lineWidth = 2;
  ctx.stroke();
}
/* Form of the first measure of a canvas; "ref" only drawn alone, the strips already overlay a second measure. */
function formOf(ids) {
  const form = (S.measures[ids[0]] || {}).form || "area";
  return ids.length > 1 && (form === "ref" || form === "step") ? "area" : form;
}
function timeStep(span, width) {
  const wanted = span / Math.max(width / (5.5 * REM), 1);
  return [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200].find((s) => s >= wanted) || 14400;
}
function drawStripBase(canvas, ids, view, geo) {
  if (!canvas._base) canvas._base = document.createElement("canvas");
  const box = prep(canvas, canvas._base);
  if (!box) return;
  const { ctx, w, h } = box;
  const [v0, v1] = view;
  const kind = LAYOUT[canvas.dataset.k];
  const { padL, padR, padT, padB } = geo;
  const pw = w - padL - padR, ph = h - padT - padB;
  const form = formOf(ids);
  const ref = form === "ref" && resolve(S.measures[ids[0]].ref) ? S.measures[ids[0]].ref : null;
  const span = form === "step" ? windowSpan(ids[0], v0, v1) : null;
  let scale = stripScale(ref ? [ids[0], ref] : ids);
  if (span) {
    const pad = Math.max((span.high - span.low) * 0.15, 10 ** -((S.measures[ids[0]].digits) || 0));
    scale = { low: span.low - pad, high: span.high + pad, ticks: niceTicks(span.low - pad, span.high + pad, 3) };
  }
  const { low, high, ticks } = scale;
  const X = (t) => padL + ((t - v0) / (v1 - v0)) * pw;
  const Y = (v) => padT + ph - ((clamp(v, low, high) - low) / (high - low)) * ph;
  ctx.lineWidth = 1;
  ctx.font = font(0.7 * REM);
  ctx.textBaseline = "middle";
  for (const tick of ticks) {
    const y = Math.round(Y(tick)) + 0.5;
    ctx.strokeStyle = C.grid;
    ctx.beginPath();
    ctx.moveTo(padL, y);
    ctx.lineTo(w - padR, y);
    ctx.stroke();
    if (kind.labels) {
      ctx.fillStyle = C.ink3;
      ctx.textAlign = "right";
      ctx.fillText(num(tick, Math.max(0, -Math.floor(Math.log10(niceStep(high - low, 3)) + 1e-9))), padL - 0.4 * REM, y);
    }
  }
  if (canvas.dataset.axis === "1") {
    const step = timeStep(v1 - v0, pw);
    ctx.fillStyle = C.ink3;
    ctx.textBaseline = "alphabetic";
    for (let t = Math.max(Math.ceil(v0 / step) * step, 0); t <= v1; t += step) { // live: no label before the start
      const x = X(t);
      ctx.textAlign = x < padL + 1.2 * REM ? "left" : x > w - padR - 1.2 * REM ? "right" : "center";
      ctx.fillText(elapsed(t), x, h - 0.25 * REM);
    }
  }
  const baseY = Y(clamp(0, low, high));
  drawZones(ctx, ids[0], Y, padL, w - padR);
  if (form === "signed" && low < 0 && high > 0) {
    ctx.strokeStyle = C.ink3;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(padL, Math.round(baseY) + 0.5);
    ctx.lineTo(w - padR, Math.round(baseY) + 0.5);
    ctx.stroke();
  }
  ids.forEach((id, index) => {
    const line = resolve(id);
    if (!line) {
      if (index === 0) {
        ctx.save();
        ctx.setLineDash([5, 5]);
        ctx.strokeStyle = C.grid;
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.moveTo(padL, padT + ph / 2);
        ctx.lineTo(w - padR, padT + ph / 2);
        ctx.stroke();
        ctx.restore();
        ctx.fillStyle = C.ink3;
        ctx.textAlign = "center";
        ctx.textBaseline = "bottom";
        ctx.font = font(0.75 * REM);
        ctx.fillText("no signal", padL + pw / 2, padT + ph / 2 - 4);
      }
      return;
    }
    const color = colorOf(id);
    if (index > 0) { strokeSegments(ctx, tracePoints(line, v0, v1, X, Y), color, "dashed", baseY); return; }
    if (form === "switch") {
      ctx.fillStyle = color;
      ctx.globalAlpha = 0.85;
      for (const [a, b] of runsWhere(id, v0, v1, (value) => value > (low + high) / 2)) {
        ctx.fillRect(X(a), padT, Math.max(X(b) - X(a), 1), ph);
      }
      ctx.globalAlpha = 1;
    } else if (form === "cloud") drawCloud(ctx, line, v0, v1, X, Y, color);
    else {
      if (ref) {
        hatchGap(ctx, id, ref, padL, w - padR, v0, v1, Y, (high - low) * 0.02, color);
        strokeSegments(ctx, tracePoints(resolve(ref), v0, v1, X, Y), C.ink2, "dashed", baseY);
      }
      const fill = form === "signed" ? "signed" : form === "area" ? "area" : "line";
      strokeSegments(ctx, tracePoints(line, v0, v1, X, Y), color, fill, baseY, [padL, padT, w - padR, padT + ph]);
    }
    if (index === 0) drawFormNote(ctx, id, form, ref, span, padL, w - padR, padT);
  });
  canvas._geo = { ...geo, w, v0, v1, X, Y };
}
/* A line of text inside the plot: the setpoint drawn dashed, or the change of a counter over the window. */
function drawFormNote(ctx, id, form, ref, span, x0, x1, top) {
  let text = "";
  if (ref) text = `┄ ${S.measures[ref].short || S.measures[ref].title}`;
  else if (span && form === "step") {
    const delta = span.last - span.first;
    text = `${delta >= 0 ? "+" : "−"}${fmt(id, Math.abs(delta))} ${S.measures[id].unit || ""}`.trim();
  }
  if (!text) return;
  ctx.font = font(0.68 * REM);
  ctx.textBaseline = "top";
  const right = form === "step";
  ctx.textAlign = right ? "right" : "left";
  const x = right ? x1 - 2 : x0 + 2;
  ctx.fillStyle = C.surface;
  ctx.globalAlpha = 0.8;
  const width = ctx.measureText(text).width;
  ctx.fillRect(right ? x - width - 2 : x - 2, top, width + 4, 0.85 * REM);
  ctx.globalAlpha = 1;
  ctx.fillStyle = C.ink2;
  ctx.fillText(text, x, top + 0.05 * REM);
}
function drawStrip(canvas) {
  const ids = canvas.dataset.m.split(",");
  const size = sizes.get(canvas);
  if (!size || size.w < 2) return;
  const view = currentView();
  const geo = geometry(canvas, size.w, size.h);
  const perSecond = (size.w - geo.padL - geo.padR) / (view[1] - view[0]);
  const key = [size.w, size.h, devicePixelRatio, themeStamp, S.version, S.info && S.info.id, Math.round(view[0] * perSecond), Math.round(view[1] * perSecond), REM].join("|");
  if (canvas._key !== key) { drawStripBase(canvas, ids, view, geo); canvas._key = key; }
  const box = prep(canvas);
  if (!box || !canvas._geo) return;
  const { ctx, w, h } = box;
  ctx.drawImage(canvas._base, 0, 0, w, h);
  const { padT, padB, padL, padR, X, Y } = canvas._geo;
  if (S.sel) {
    const a = clamp(X(S.sel[0]), padL, w - padR), b = clamp(X(S.sel[1]), padL, w - padR);
    if (b > a) { ctx.fillStyle = C.ink; ctx.globalAlpha = 0.09; ctx.fillRect(a, padT, b - a, h - padT - padB); ctx.globalAlpha = 1; }
  }
  const t = cursorT();
  if (t < view[0] || t > view[1]) return;
  const x = Math.round(X(t)) + 0.5;
  ctx.strokeStyle = C.ink;
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  ctx.moveTo(x, padT - 2);
  ctx.lineTo(x, h - padB);
  ctx.stroke();
  for (const id of ids) {
    const value = valueOf(id, t);
    if (value === null) continue;
    ctx.fillStyle = C.surface;
    ctx.strokeStyle = colorOf(id);
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(x, Y(value), 0.22 * REM, 0, 7);
    ctx.fill();
    ctx.stroke();
  }
}
/* Rows on the time axis (timeline): `drawBase(canvas, view, geo)` once per view, then the selection
   and the cursor over it. */
function drawTimeLayers(canvas, geo, drawBase) {
  const size = sizes.get(canvas);
  if (!size || size.w < 2) return;
  const view = currentView();
  const perSecond = (size.w - geo.padL - geo.padR) / (view[1] - view[0]);
  const key = [size.w, size.h, devicePixelRatio, themeStamp, S.version, S.info && S.info.id, Math.round(view[0] * perSecond), Math.round(view[1] * perSecond), REM].join("|");
  if (canvas._key !== key) { drawBase(canvas, view, geo); canvas._key = key; }
  const box = prep(canvas);
  if (!box || !canvas._geo) return;
  const { ctx, w, h } = box;
  ctx.drawImage(canvas._base, 0, 0, w, h);
  const { padL, padR, padT, padB, X } = canvas._geo;
  if (S.sel) {
    const a = clamp(X(S.sel[0]), padL, w - padR), b = clamp(X(S.sel[1]), padL, w - padR);
    if (b > a) { ctx.fillStyle = C.ink; ctx.globalAlpha = 0.09; ctx.fillRect(a, padT, b - a, h - padT - padB); ctx.globalAlpha = 1; }
  }
  const t = cursorT();
  if (t < view[0] || t > view[1]) return;
  const x = Math.round(X(t)) + 0.5;
  ctx.strokeStyle = C.ink;
  ctx.lineWidth = 1.5;
  ctx.beginPath(); ctx.moveTo(x, padT); ctx.lineTo(x, h - padB); ctx.stroke();
}

/* ---------- timeline: every state of the trip, one row each ---------- */
const WARNING_LAMPS = ["mil", "coolant_warning", "dpf_warning", "oil_warning", "airbag", "abs_fault", "esp_fault", "battery_warning", "vehicle_warning"];
const CHRONO_ROW = 1.25; // rem per row
const CHRONO_REST = ["Off", "None"]; // a state at rest: a low line, like a square wave
/* The states present in the open trip, in catalogue order. */
function chronoIds() { return Object.values(S.measures).filter((m) => m.state && resolve(m.id)).map((m) => m.id); }
/* Two values: a square wave, high and lightly filled while the state stands out. More: bus segments, each one with
   its label when it fits, the rest value as a low line. */
function drawChronoBase(canvas, view, geo) {
  if (!canvas._base) canvas._base = document.createElement("canvas");
  const box = prep(canvas, canvas._base);
  if (!box) return;
  const { ctx, w } = box;
  const [v0, v1] = view;
  const { padL, padR, padT } = geo;
  const X = (t) => padL + ((t - v0) / (v1 - v0)) * (w - padL - padR);
  const lh = CHRONO_ROW * REM;
  ctx.font = font(0.72 * REM);
  ctx.textBaseline = "middle";
  chronoIds().forEach((id, i) => {
    const m = S.measures[id];
    const top = padT + i * lh, hi = top + lh * 0.18, lo = top + lh * 0.82, mid = top + lh / 2;
    ctx.fillStyle = C.ink2;
    ctx.textAlign = "right";
    ctx.fillText(m.title, padL - 0.5 * REM, mid);
    ctx.fillStyle = C.grid;
    ctx.fillRect(padL, Math.round(top + lh) - 1, w - padL - padR, 1);
    const color = WARNING_LAMPS.includes(id) ? C.alert : C.ink2;
    const segments = segmentsOf(id, v0, v1);
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.3;
    if (Object.keys(m.labels || {}).length <= 2) {
      const on = m.on || [];
      ctx.beginPath();
      let prev = null;
      for (const [a, b, value] of segments) {
        const y = on.includes(value) ? hi : lo, x0 = X(a), x1 = X(b);
        if (prev && Math.abs(prev[0] - x0) < 0.5) ctx.lineTo(x0, y); else ctx.moveTo(x0, y);
        ctx.lineTo(x1, y);
        prev = [x1, y];
        if (y === hi) { ctx.save(); ctx.fillStyle = color; ctx.globalAlpha = 0.16; ctx.fillRect(x0, hi, x1 - x0, lo - hi); ctx.restore(); }
      }
      ctx.stroke();
      return;
    }
    const slant = Math.min(0.2 * REM, 3);
    for (const [a, b, value] of segments) {
      const x0 = X(a), x1 = X(b), s = Math.min(slant, (x1 - x0) / 2);
      const text = stateText(id, value);
      ctx.beginPath();
      if (CHRONO_REST.includes(text)) { ctx.moveTo(x0, lo); ctx.lineTo(x1, lo); ctx.stroke(); continue; }
      ctx.moveTo(x0, mid); ctx.lineTo(x0 + s, hi); ctx.lineTo(x1 - s, hi); ctx.lineTo(x1, mid);
      ctx.lineTo(x1 - s, lo); ctx.lineTo(x0 + s, lo); ctx.closePath();
      ctx.stroke();
      if (ctx.measureText(text).width < x1 - x0 - 2 * s - 4) {
        ctx.fillStyle = C.ink2;
        ctx.textAlign = "center";
        ctx.fillText(text, (x0 + x1) / 2, mid + 0.5);
      }
    }
  });
  canvas._geo = { ...geo, w, v0, v1, X };
}
function drawChrono(canvas) {
  drawTimeLayers(canvas, { padL: 10 * REM, padR: 0.6 * REM, padT: 0.3 * REM, padB: 0.3 * REM }, drawChronoBase);
}

/* Instant under the pointer, from the geometry of the last drawing. */
function timeAtPointer(canvas, event) {
  const geo = canvas._geo;
  const box = canvas.getBoundingClientRect();
  if (!geo) return null;
  const f = clamp((event.clientX - box.left - geo.padL) / (geo.w - geo.padL - geo.padR), 0, 1);
  return geo.v0 + f * (geo.v1 - geo.v0);
}
