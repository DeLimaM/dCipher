/* Dessin sur canvas : pistes, mini-courbes, cadrans, cercle des g, vue d'ensemble, carte moteur.
   Une piste garde son fond (grille, courbes) dans un canvas hors écran, refait seulement quand la vue bouge d'un pixel,
   que les données ou la taille changent : à chaque image, on ne redessine que le curseur et la sélection par-dessus. */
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
const font = (px, weight = 500) => `${weight} ${px}px "Barlow Semi Condensed", Barlow, system-ui, sans-serif`;
const clamp = (v, a, b) => (v < a ? a : v > b ? b : v);

/* Taille d'affichage des canvas, suivie par un observateur : la lire à chaque image forcerait la mise en page. */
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

/* La portion montrée : en direct, la fenêtre qui finit à l'instant suivi ; sinon tout le trajet ou le zoom. */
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
  // En direct, les bornes avancent à chaque image : arrondies à la demi-seconde, les statistiques restent en cache.
  return S.scope === "live" ? [Math.floor(v0 * 2) / 2, Math.floor(v1 * 2) / 2] : [v0, v1];
}

/* ---------- pistes ---------- */
const LAYOUT = { strip: { labels: true }, card: { labels: false }, spark: { labels: false, bare: true } };
function stripScale(ids) {
  const scales = ids.map(scaleOf);
  if (scales.length === 1) return scales[0];
  const low = Math.min(...scales.map((s) => s.low)), high = Math.max(...scales.map((s) => s.high));
  return { low, high, ticks: niceTicks(low, high, 3) };
}
function geometry(canvas, w, h) {
  const kind = LAYOUT[canvas.dataset.k];
  const axis = canvas.dataset.axis === "1";
  if (kind.bare) return { padL: 0, padR: 0, padT: 3, padB: 1 };
  return { padL: kind.labels ? 2.5 * REM : 0.25 * REM, padR: kind.labels ? 0.5 * REM : 0.25 * REM, padT: 0.55 * REM, padB: axis ? 1.2 * REM : 0.3 * REM };
}
/* Points d'une courbe, réduits à la colonne de pixels : premier, min, max, dernier. Les extrêmes restent visibles. */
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
      if (step && had) seg.push(x, held); // trame à changement : la valeur tient jusqu'à la suivante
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
function strokeSegments(ctx, segments, color, primary, baseY) {
  for (const seg of segments) {
    if (seg.length < 2) continue;
    ctx.beginPath();
    ctx.moveTo(seg[0], seg[1]);
    for (let i = 2; i < seg.length; i += 2) ctx.lineTo(seg[i], seg[i + 1]);
    if (seg.length === 2) ctx.lineTo(seg[0] + 1, seg[1]);
    ctx.strokeStyle = color;
    if (primary) {
      ctx.lineWidth = 2;
      ctx.setLineDash([]);
      ctx.stroke();
      ctx.lineTo(seg[seg.length - 2], baseY);
      ctx.lineTo(seg[0], baseY);
      ctx.closePath();
      ctx.globalAlpha = 0.14;
      ctx.fillStyle = color;
      ctx.fill();
      ctx.globalAlpha = 1;
    } else {
      ctx.lineWidth = 1.6;
      ctx.setLineDash([5, 4]);
      ctx.stroke();
      ctx.setLineDash([]);
    }
  }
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
  const { low, high, ticks } = stripScale(ids);
  const X = (t) => padL + ((t - v0) / (v1 - v0)) * pw;
  const Y = (v) => padT + ph - ((clamp(v, low, high) - low) / (high - low)) * ph;
  ctx.lineWidth = 1;
  ctx.font = font(0.7 * REM);
  ctx.textBaseline = "middle";
  if (!kind.bare) {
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
  }
  if (canvas.dataset.axis === "1") {
    const step = timeStep(v1 - v0, pw);
    ctx.fillStyle = C.ink3;
    ctx.textBaseline = "alphabetic";
    for (let t = Math.ceil(v0 / step) * step; t <= v1; t += step) {
      const x = X(t);
      ctx.textAlign = x < padL + 1.2 * REM ? "left" : x > w - padR - 1.2 * REM ? "right" : "center";
      ctx.fillText(elapsed(t), x, h - 0.25 * REM);
    }
  }
  const baseY = Y(clamp(0, low, high));
  ids.forEach((id, index) => {
    const line = resolve(id);
    if (!line) {
      if (index === 0 && !kind.bare) {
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
    strokeSegments(ctx, tracePoints(line, v0, v1, X, Y), colorOf(id), index === 0, baseY);
  });
  canvas._geo = { ...geo, w, v0, v1, X, Y };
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
  const bare = LAYOUT[canvas.dataset.k].bare;
  if (S.sel && !bare) {
    const a = clamp(X(S.sel[0]), padL, w - padR), b = clamp(X(S.sel[1]), padL, w - padR);
    if (b > a) { ctx.fillStyle = C.ink; ctx.globalAlpha = 0.09; ctx.fillRect(a, padT, b - a, h - padT - padB); ctx.globalAlpha = 1; }
  }
  const t = cursorT();
  if (t < view[0] || t > view[1]) return;
  const x = Math.round(X(t)) + 0.5;
  ctx.strokeStyle = C.ink;
  ctx.lineWidth = bare ? 1.2 : 1.5;
  ctx.beginPath();
  ctx.moveTo(x, bare ? 0 : padT - 2);
  ctx.lineTo(x, h - (bare ? 0 : padB));
  ctx.stroke();
  if (bare) return;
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
/* Instant sous le pointeur, d'après la géométrie du dernier dessin. */
function timeAtPointer(canvas, event) {
  const geo = canvas._geo;
  const box = canvas.getBoundingClientRect();
  if (!geo) return null;
  const f = clamp((event.clientX - box.left - geo.padL) / (geo.w - geo.padL - geo.padR), 0, 1);
  return geo.v0 + f * (geo.v1 - geo.v0);
}

/* ---------- cadrans ---------- */
// Fin d'échelle et graduations des cadrans du tableau de bord.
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
/* Cercle des g : le point courant et sa traînée des 8 dernières secondes. */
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

/* ---------- vue d'ensemble du trajet (barre du bas) ---------- */
function drawOverviewBase(canvas) {
  if (!canvas._base) canvas._base = document.createElement("canvas");
  const box = prep(canvas, canvas._base);
  if (!box) return;
  const { ctx, w, h } = box;
  const line = resolve("speed") || resolve("rpm");
  if (!line || !S.duration) return;
  const extent = extentOf(line);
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
  const zoom = drag.zoom || S.zoom; // pendant le glisser, le zoom à venir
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

/* ---------- carte moteur : temps passé par case régime × couple (ou charge, ou suralimentation) ---------- */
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
