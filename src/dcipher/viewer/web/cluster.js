/* The dashboard's instrument cluster, drawn after the Sandero 2 one: rev counter and speedometer pods, trip
   computer face, and the gauges the car does not show (boost, coolant, battery, consumption, power, torque), then
   the telltale lanes under the tracks' time axis. Each canvas keeps a static layer (face, scale) in an off-screen
   canvas and redraws only the needle and the figures when its value moves. */
"use strict";

/* Static layer redrawn when the size, the theme or `baseKey` change; the rest on each change of `dynKey`. */
function layered(canvas, baseKey, base, dynKey, dyn) {
  const size = sizes.get(canvas);
  if (!size || size.w < 2 || size.h < 2) return;
  const key = [size.w, size.h, devicePixelRatio, themeStamp, REM, baseKey].join("|");
  if (canvas._baseKey !== key) {
    if (!canvas._base) canvas._base = document.createElement("canvas");
    const box = prep(canvas, canvas._base);
    if (!box) return;
    base(box.ctx, box.w, box.h);
    canvas._baseKey = key;
    canvas._key = null;
  }
  const full = `${key}|${dynKey}`;
  if (canvas._key === full) return;
  const box = prep(canvas);
  if (!box) return;
  canvas._key = full;
  box.ctx.drawImage(canvas._base, 0, 0, box.w, box.h);
  dyn(box.ctx, box.w, box.h);
}
/* Diagonal hatching: the second state of a mark (lag, engine braking, alert zone) without a second colour. */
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
const quantize = (value, low, high, steps = 600) => (value === null ? "-" : Math.round(((value - low) / (high - low)) * steps));

/* ---------- binnacle: always dark, its colours read on its own element ---------- */
const BN = { stamp: -1 };
function binnacleColors(canvas) {
  if (BN.stamp !== themeStamp) {
    const style = getComputedStyle(canvas.closest(".binnacle") || document.documentElement);
    for (const name of ["bn-face", "bn-ring", "bn-ring2", "bn-ink", "bn-ink2", "bn-mark", "c-speed", "c-rpm"]) {
      BN[name] = style.getPropertyValue(`--${name}`).trim();
    }
    BN.stamp = themeStamp;
  }
  return BN;
}
const A0 = (Math.PI * 5) / 6, SWEEP = (Math.PI * 4) / 3; // 240 degrees, zero at eight o'clock
// Scales of the Sandero 2 cluster: speedometer labelled on the odd tens, rev counter 0 to 7000 without a red zone.
const PODS = {
  speed: { max: 220, minor: 5, mid: 10, label: (x) => (x % 20 === 10 ? String(x) : null), unit: "km/h", size: 0.1 },
  rpm: { max: 7000, minor: 250, mid: 500, label: (x) => (x % 1000 === 0 ? String(x / 1000) : null), unit: "rpm × 1000", size: 0.13 },
};
const podGeom = (w, h) => ({ cx: w / 2, cy: h / 2, R: Math.min(w, h) / 2 - 2 });
function podFace(ctx, w, h, B) {
  const { cx, cy, R } = podGeom(w, h);
  ctx.fillStyle = B["bn-ring2"];
  ctx.beginPath(); ctx.arc(cx, cy, R, 0, 7); ctx.fill();
  const ring = ctx.createLinearGradient(0, cy - R, 0, cy + R);
  ring.addColorStop(0, B["bn-ring"]); ring.addColorStop(0.45, B["bn-ring2"]); ring.addColorStop(0.8, B["bn-ring"]); ring.addColorStop(1, B["bn-ring2"]);
  ctx.strokeStyle = ring;
  ctx.lineWidth = Math.max(2, R * 0.04);
  ctx.beginPath(); ctx.arc(cx, cy, R - ctx.lineWidth / 2, 0, 7); ctx.stroke();
  ctx.fillStyle = B["bn-face"];
  ctx.beginPath(); ctx.arc(cx, cy, R * 0.92, 0, 7); ctx.fill();
}
function drawFace(canvas) {
  const B = binnacleColors(canvas);
  layered(canvas, "", (ctx, w, h) => podFace(ctx, w, h, B), "", () => {});
}
function drawPod(canvas) {
  const id = canvas.dataset.m;
  const pod = PODS[id];
  const B = binnacleColors(canvas);
  const value = valueOf(id, cursorT());
  const [a, b] = statsRange();
  const stats = rangeStats(id, a, b);
  const angle = (x) => A0 + clamp(x / pod.max, 0, 1.01) * SWEEP;
  const base = (ctx, w, h) => {
    podFace(ctx, w, h, B);
    const { cx, cy, R } = podGeom(w, h), r0 = R * 0.86;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (let x = 0; x <= pod.max + 0.1; x += pod.minor) {
      const m = angle(x), label = pod.label(x), mid = x % pod.mid === 0;
      const len = R * (label ? 0.11 : mid ? 0.07 : 0.035);
      ctx.strokeStyle = label || mid ? B["bn-ink"] : B["bn-ink2"];
      ctx.lineWidth = label ? 2.4 : mid ? 1.6 : 1;
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(m) * r0, cy + Math.sin(m) * r0);
      ctx.lineTo(cx + Math.cos(m) * (r0 - len), cy + Math.sin(m) * (r0 - len));
      ctx.stroke();
      if (label) {
        ctx.fillStyle = B["bn-ink"];
        ctx.font = font(R * pod.size, 600);
        ctx.fillText(label, cx + Math.cos(m) * R * 0.63, cy + Math.sin(m) * R * 0.63);
      }
    }
    ctx.fillStyle = B["bn-ink2"];
    ctx.font = font(R * 0.065);
    ctx.fillText(pod.unit, cx, cy + R * 0.2);
    if (!resolve(id)) ctx.fillText("no signal", cx, cy + R * 0.32);
  };
  const dyn = (ctx, w, h) => {
    const { cx, cy, R } = podGeom(w, h);
    if (stats) { // maximum of the window or the selection, as a notch outside the scale
      const m = angle(stats.max);
      ctx.save();
      ctx.translate(cx + Math.cos(m) * R * 0.9, cy + Math.sin(m) * R * 0.9);
      ctx.rotate(m + Math.PI / 2);
      ctx.fillStyle = B["bn-mark"];
      ctx.beginPath(); ctx.moveTo(0, R * 0.035); ctx.lineTo(-R * 0.03, -R * 0.02); ctx.lineTo(R * 0.03, -R * 0.02); ctx.closePath(); ctx.fill();
      ctx.restore();
    }
    ctx.fillStyle = B["bn-ink"];
    ctx.font = font(R * 0.15, 600);
    ctx.textAlign = "center";
    ctx.textBaseline = "alphabetic";
    ctx.fillText(fmt(id, value), cx, cy - R * 0.3);
    if (value === null) return;
    const m = angle(value);
    ctx.lineCap = "round";
    ctx.strokeStyle = B["bn-ink"];
    ctx.lineWidth = Math.max(2.5, R * 0.022);
    ctx.beginPath();
    ctx.moveTo(cx - Math.cos(m) * R * 0.14, cy - Math.sin(m) * R * 0.14);
    ctx.lineTo(cx + Math.cos(m) * R * 0.56, cy + Math.sin(m) * R * 0.56);
    ctx.stroke();
    ctx.strokeStyle = B[`c-${id}`];
    ctx.lineWidth = Math.max(3, R * 0.028);
    ctx.beginPath();
    ctx.moveTo(cx + Math.cos(m) * R * 0.56, cy + Math.sin(m) * R * 0.56);
    ctx.lineTo(cx + Math.cos(m) * R * 0.84, cy + Math.sin(m) * R * 0.84);
    ctx.stroke();
    ctx.lineCap = "butt";
    ctx.fillStyle = B["bn-ring"];
    ctx.beginPath(); ctx.arc(cx, cy, R * 0.065, 0, 7); ctx.fill();
    ctx.fillStyle = B["bn-face"];
    ctx.beginPath(); ctx.arc(cx, cy, R * 0.025, 0, 7); ctx.fill();
  };
  layered(canvas, String(!!resolve(id)), base, [quantize(value, 0, pod.max, 1000), stats ? quantize(stats.max, 0, pod.max, 400) : "-"].join("|"), dyn);
}

/* ---------- add-on gauges, one form each ---------- */
const big = () => font(1.7 * REM, 600);
const small = () => font(0.72 * REM);
function figure(ctx, text, x, y, align = "left") {
  ctx.fillStyle = C.ink;
  ctx.font = big();
  ctx.textAlign = align;
  ctx.textBaseline = "alphabetic";
  ctx.fillText(text, x, y);
}
function note(ctx, text, x, y, align = "left") {
  ctx.fillStyle = C.ink2;
  ctx.font = small();
  ctx.textAlign = align;
  ctx.textBaseline = "alphabetic";
  ctx.fillText(text, x, y);
}
/* Boost: a manometer, the target as a hollow triangle; the gap to the target hatched while the turbo lags. */
const BOOST = [-0.2, 1.4];
function drawBoost(canvas) {
  const b = valueOf("boost", cursorT()), sp = valueOf("boost_sp", cursorT());
  const geo = (w, h) => {
    const R = Math.max(10, Math.min(w / 2 - REM, (h - 2.8 * REM) / 1.5));
    return { cx: w / 2, cy: 0.6 * REM + R, R };
  };
  const angle = (x) => A0 + ((clamp(x, BOOST[0], BOOST[1]) - BOOST[0]) / (BOOST[1] - BOOST[0])) * SWEEP;
  const base = (ctx, w, h) => {
    const { cx, cy, R } = geo(w, h);
    ctx.strokeStyle = C.line;
    ctx.lineWidth = 1;
    ctx.beginPath(); ctx.arc(cx, cy, R, A0, A0 + SWEEP); ctx.stroke();
    ctx.font = small();
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    for (let i = 0; i <= 16; i++) {
      const x = BOOST[0] + i / 10, m = angle(x), label = (i - 2) % 4 === 0;
      ctx.strokeStyle = label ? C.ink : C.ink3;
      ctx.lineWidth = label ? 1.6 : 1;
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(m) * R, cy + Math.sin(m) * R);
      ctx.lineTo(cx + Math.cos(m) * R * (label ? 0.86 : 0.92), cy + Math.sin(m) * R * (label ? 0.86 : 0.92));
      ctx.stroke();
      if (label) { ctx.fillStyle = C.ink2; ctx.fillText(num(x, i === 2 ? 0 : 1), cx + Math.cos(m) * R * 0.7, cy + Math.sin(m) * R * 0.7); }
    }
  };
  const dyn = (ctx, w, h) => {
    const { cx, cy, R } = geo(w, h);
    const color = colorOf("boost");
    if (b !== null && sp !== null) {
      const a1 = angle(b), a2 = angle(sp);
      ctx.strokeStyle = b < sp - 0.02 ? hatch(ctx, color, 3, 1.4) : C.grid;
      ctx.lineWidth = R * 0.12;
      ctx.beginPath(); ctx.arc(cx, cy, R * 0.94, Math.min(a1, a2), Math.max(a1, a2)); ctx.stroke();
    }
    if (sp !== null) {
      const m = angle(sp);
      ctx.save();
      ctx.translate(cx + Math.cos(m) * R * 1.03, cy + Math.sin(m) * R * 1.03);
      ctx.rotate(m + Math.PI / 2);
      ctx.strokeStyle = C.ink;
      ctx.lineWidth = 1.5;
      ctx.beginPath(); ctx.moveTo(0, -1); ctx.lineTo(-0.32 * REM, -0.6 * REM); ctx.lineTo(0.32 * REM, -0.6 * REM); ctx.closePath(); ctx.stroke();
      ctx.restore();
    }
    if (b !== null) {
      const m = angle(b);
      ctx.strokeStyle = color;
      ctx.lineWidth = 3;
      ctx.lineCap = "round";
      ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + Math.cos(m) * R * 0.82, cy + Math.sin(m) * R * 0.82); ctx.stroke();
      ctx.lineCap = "butt";
    }
    ctx.fillStyle = C.ink;
    ctx.beginPath(); ctx.arc(cx, cy, 0.25 * REM, 0, 7); ctx.fill();
    figure(ctx, fmt("boost", b), cx, cy + R * 0.5 + 0.6 * REM, "center");
    note(ctx, sp === null ? "" : `▽ target ${fmt("boost_sp", sp)}`, w - 0.6 * REM, h - 0.5 * REM, "right");
    note(ctx, "bar", 0.6 * REM, h - 0.5 * REM);
  };
  layered(canvas, "", base, [quantize(b, BOOST[0], BOOST[1]), quantize(sp, BOOST[0], BOOST[1])].join("|"), dyn);
}
/* First value of the trip at or below `ceiling`: at key-on, some frames carry their "not available" value first
   (0xFF, 215 °C for the coolant). */
function startValue(id, ceiling) {
  const line = resolve(id);
  if (!line) return null;
  for (const raw of S.data[line.s].v) {
    const value = scaledOf(line, raw);
    if (value !== null && value <= ceiling) return value;
  }
  return null;
}
/* Coolant: a thermometer with the catalogue's warning and critical thresholds; the temperature at the start. */
const COOLANT = [20, 120];
function drawCoolant(canvas) {
  const m = S.measures.coolant || {};
  const c = valueOf("coolant", cursorT());
  const start = startValue("coolant", COOLANT[1]);
  const geo = (w, h) => {
    const top = 0.7 * REM, bot = h - 2 * REM, x = Math.min(w * 0.28, 4 * REM);
    return { x, top, bot, y: (v) => bot - ((clamp(v, COOLANT[0], COOLANT[1]) - COOLANT[0]) / (COOLANT[1] - COOLANT[0])) * (bot - top) };
  };
  const base = (ctx, w, h) => {
    const { x, top, bot, y } = geo(w, h), tw = 0.75 * REM;
    const alert = C["c-temperature"];
    if (m.warn !== undefined && m.crit !== undefined) {
      ctx.fillStyle = hatch(ctx, alert, 3, 1.2);
      ctx.fillRect(x - tw / 2 - 5, y(m.crit), tw + 10, y(m.warn) - y(m.crit));
      ctx.fillStyle = alert;
      ctx.fillRect(x - tw / 2 - 5, y(COOLANT[1]), tw + 10, y(m.crit) - y(COOLANT[1]));
    }
    ctx.strokeStyle = C.ink2;
    ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.roundRect(x - tw / 2, top, tw, bot - top + 4, tw / 2); ctx.stroke();
    ctx.beginPath(); ctx.arc(x, bot + 0.6 * REM, 0.62 * REM, 0, 7); ctx.stroke();
    ctx.font = small();
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillStyle = C.ink3;
    for (const v of [20, 40, 60, 80]) { ctx.fillRect(x + tw / 2 + 2, Math.round(y(v)), 5, 1); ctx.fillText(String(v), x + tw / 2 + 0.6 * REM, y(v)); }
    ctx.fillStyle = C.ink2;
    if (m.warn !== undefined) ctx.fillText(`${m.warn} warn`, x + tw / 2 + 0.6 * REM, y(m.warn));
    if (m.crit !== undefined) ctx.fillText(`${m.crit} crit`, x + tw / 2 + 0.6 * REM, y(m.crit) - 2);
  };
  const dyn = (ctx, w, h) => {
    const { x, bot, y } = geo(w, h);
    if (c !== null) {
      ctx.fillStyle = C["c-temperature"];
      ctx.fillRect(x - 0.22 * REM, y(c), 0.44 * REM, bot + 4 - y(c));
      ctx.beginPath(); ctx.arc(x, bot + 0.6 * REM, 0.44 * REM, 0, 7); ctx.fill();
    }
    figure(ctx, c === null ? "–" : `${fmt("coolant", c)}°`, w - 0.7 * REM, h * 0.45, "right");
    note(ctx, start === null ? "" : `start ${fmt("coolant", start)}°`, w - 0.7 * REM, h * 0.45 + 1.1 * REM, "right");
  };
  layered(canvas, String(start), base, quantize(c, COOLANT[0], COOLANT[1], 200), dyn);
}
/* Battery: a voltmeter, the catalogue's low threshold hatched; the current beside it. */
const VOLTS = [11, 15.5];
function drawBattery(canvas) {
  const low = (S.measures.battery || {}).low;
  const v = valueOf("battery", cursorT()), amps = valueOf("battery_current", cursorT());
  const geo = (w, h) => {
    const L = 0.7 * REM, Rr = 0.7 * REM, y0 = h * 0.52;
    return { y0, bh: 1.3 * REM, X: (x) => L + ((clamp(x, VOLTS[0], VOLTS[1]) - VOLTS[0]) / (VOLTS[1] - VOLTS[0])) * (w - L - Rr) };
  };
  const base = (ctx, w, h) => {
    const { y0, bh, X } = geo(w, h);
    ctx.fillStyle = C.grid;
    ctx.fillRect(X(VOLTS[0]), y0, X(VOLTS[1]) - X(VOLTS[0]), bh);
    if (low !== undefined) {
      ctx.fillStyle = hatch(ctx, C.alert, 4, 1.2);
      ctx.fillRect(X(VOLTS[0]), y0, X(low) - X(VOLTS[0]), bh);
      note(ctx, `low ${low}`, X(VOLTS[0]), y0 - 0.35 * REM);
    }
    ctx.fillStyle = C.ink3;
    ctx.font = small();
    ctx.textAlign = "center";
    for (const x of [11, 12, 13, 14, 15]) ctx.fillText(String(x), X(x), y0 + bh + 1 * REM);
  };
  const dyn = (ctx, w, h) => {
    const { y0, bh, X } = geo(w, h);
    if (v !== null) {
      const x = X(v);
      ctx.fillStyle = C.ink;
      ctx.fillRect(x - 1, y0 - 0.2 * REM, 2, bh + 0.4 * REM);
    }
    figure(ctx, fmt("battery", v), 0.7 * REM, 2 * REM);
    note(ctx, amps === null ? "" : `${amps > 0 ? "+" : ""}${fmt("battery_current", amps)} A`, w - 0.7 * REM, 1.9 * REM, "right");
  };
  layered(canvas, String(low), base, [quantize(v, VOLTS[0], VOLTS[1]), Math.round(amps ?? 0)].join("|"), dyn);
}
/* Consumption: instant figure as a bar, the trip computer average as a notch, the flow in L/h beside it. */
function drawFuel(canvas) {
  const [low, high] = (S.measures.fuel_l100 || {}).range || [0, 20];
  const l100 = valueOf("fuel_l100", cursorT()), avg = valueOf("trip_l100", cursorT()), lh = valueOf("fuel_lh", cursorT());
  const geo = (w, h) => {
    const L = 0.7 * REM, Rr = 0.7 * REM, y0 = h * 0.52;
    return { y0, bh: 1.3 * REM, X: (x) => L + ((clamp(x, low, high) - low) / (high - low)) * (w - L - Rr) };
  };
  const base = (ctx, w, h) => {
    const { y0, bh, X } = geo(w, h);
    ctx.fillStyle = C.grid;
    ctx.fillRect(X(low), y0, X(high) - X(low), bh);
    ctx.fillStyle = C.ink3;
    ctx.font = small();
    ctx.textAlign = "center";
    for (let x = low; x <= high; x += 5) ctx.fillText(String(x), X(x), y0 + bh + 1 * REM);
  };
  const dyn = (ctx, w, h) => {
    const { y0, bh, X } = geo(w, h);
    if (l100 !== null) { ctx.fillStyle = C["c-fuel"]; ctx.fillRect(X(low), y0 + 2, X(l100) - X(low), bh - 4); }
    if (avg !== null) {
      const x = X(avg);
      ctx.fillStyle = C.ink;
      ctx.beginPath(); ctx.moveTo(x, y0 - 1); ctx.lineTo(x - 0.35 * REM, y0 - 0.6 * REM); ctx.lineTo(x + 0.35 * REM, y0 - 0.6 * REM); ctx.closePath(); ctx.fill();
      ctx.fillRect(x - 1, y0, 2, bh);
    }
    figure(ctx, fmt("fuel_l100", l100), 0.7 * REM, 2 * REM);
    note(ctx, lh === null ? "" : `${fmt("fuel_lh", lh)} L/h`, w - 0.7 * REM, 1.9 * REM, "right");
    note(ctx, avg === null ? "" : `▼ average ${fmt("trip_l100", avg)}`, w - 0.7 * REM, h - 0.5 * REM, "right");
  };
  layered(canvas, `${low}|${high}`, base, [quantize(l100, low, high), quantize(avg, low, high), quantize(lh, 0, 20, 200)].join("|"), dyn);
}
/* Power or torque: a bar either side of zero, engine braking hatched; for torque, the requested torque as a notch.
   Below, the peak of the window or the selection. */
function drawBipolar(canvas) {
  const id = canvas.dataset.m, ref = canvas.dataset.ref || null;
  const [low, high] = (S.measures[id] || {}).range || [0, 100];
  const t = cursorT();
  const value = valueOf(id, t), wanted = ref ? valueOf(ref, t) : null;
  const [a, b] = statsRange();
  const stats = rangeStats(id, a, b);
  const geo = (w, h) => {
    const L = 0.7 * REM, Rr = 0.7 * REM, y0 = h * 0.48;
    return { y0, bh: 1.3 * REM, X: (x) => L + ((clamp(x, low, high) - low) / (high - low)) * (w - L - Rr) };
  };
  const base = (ctx, w, h) => {
    const { y0, bh, X } = geo(w, h);
    ctx.fillStyle = C.grid;
    ctx.fillRect(X(low), y0, X(high) - X(low), bh);
    ctx.strokeStyle = C.ink2;
    ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.moveTo(Math.round(X(0)) + 0.5, y0 - 0.3 * REM); ctx.lineTo(Math.round(X(0)) + 0.5, y0 + bh + 0.3 * REM); ctx.stroke();
    ctx.fillStyle = C.ink3;
    ctx.font = small();
    ctx.textAlign = "center";
    for (const x of niceTicks(low, high, 4)) ctx.fillText(String(x), X(x), y0 + bh + 1 * REM);
  };
  const dyn = (ctx, w, h) => {
    const { y0, bh, X } = geo(w, h);
    const color = colorOf(id);
    if (value !== null) {
      const x0 = X(0), x1 = X(value);
      ctx.fillStyle = value >= 0 ? color : hatch(ctx, color, 4, 1.6);
      ctx.fillRect(Math.min(x0, x1), y0 + 2, Math.abs(x1 - x0), bh - 4);
    }
    if (wanted !== null) {
      const x = Math.round(X(wanted)) + 0.5;
      ctx.strokeStyle = C.ink;
      ctx.lineWidth = 2;
      ctx.beginPath(); ctx.moveTo(x, y0 - 0.25 * REM); ctx.lineTo(x, y0 + bh + 0.25 * REM); ctx.stroke();
    }
    figure(ctx, fmt(id, value), 0.7 * REM, 2 * REM);
    const unit = (S.measures[id] || {}).unit || "";
    note(ctx, value !== null && value < -0.5 ? "engine braking" : ref && wanted !== null ? `| requested ${fmt(ref, wanted)}` : "", w - 0.7 * REM, 1.9 * REM, "right");
    note(ctx, stats ? `↑ ${fmt(id, stats.max)} ${unit} at ${elapsed(stats.maxT)}` : "", 0.7 * REM, h - 0.5 * REM);
  };
  layered(canvas, `${id}|${low}|${high}`, base, [quantize(value, low, high), quantize(wanted, low, high), stats ? Math.round(stats.max) : "-", stats ? Math.round(stats.maxT) : "-"].join("|"), dyn);
}

/* ---------- telltale lanes, on the time axis of the tracks below ---------- */
const WARNING_LAMPS = ["mil", "coolant_warning", "dpf_warning", "oil_warning", "airbag", "abs_fault", "esp_fault", "battery_warning", "vehicle_warning"];
const LANES = [
  { name: "Indicators", ids: ["indicator_lamps"], c: "c-neutral" },
  { name: "Low beam", ids: ["low_beam"], c: "c-neutral" },
  { name: "Clutch", ids: ["clutch_touch"], c: "c-pedal" },
  { name: "Brake", ids: ["brake_switch"], c: "c-pedal" },
  { name: "Reverse", ids: ["reverse"], c: "c-neutral" },
  { name: "Handbrake", ids: ["handbrake"], c: "alert" },
  { name: "Low fuel", ids: ["fuel_low"], c: "c-fuel" },
  { name: "Warnings", ids: WARNING_LAMPS, c: "alert" },
];
/* The lanes canvas spans the name column and the curve column of the strip grid: its curve area starts where the
   tracks' curves start, so that an instant falls at the same x. */
function lanesGeometry(canvas) {
  const cols = getComputedStyle(canvas.parentNode).gridTemplateColumns.split(" ").map(parseFloat);
  const padL = cols.length === 3 ? cols[0] + 2.5 * REM : 5.5 * REM;
  return { padL, padR: 0.5 * REM, padT: 0.3 * REM, padB: 0.3 * REM };
}
function drawLanesBase(canvas, view, geo) {
  if (!canvas._base) canvas._base = document.createElement("canvas");
  const box = prep(canvas, canvas._base);
  if (!box) return;
  const { ctx, w, h } = box;
  const [v0, v1] = view;
  const { padL, padR, padT, padB } = geo;
  const X = (t) => padL + ((t - v0) / (v1 - v0)) * (w - padL - padR);
  const lh = (h - padT - padB) / LANES.length;
  ctx.font = small();
  ctx.textBaseline = "middle";
  LANES.forEach((lane, i) => {
    const y = padT + i * lh;
    const present = lane.ids.some((id) => resolve(id));
    ctx.fillStyle = present ? C.ink2 : C.ink3;
    ctx.textAlign = "right";
    ctx.fillText(present ? lane.name : `${lane.name} · no signal`, padL - 0.5 * REM, y + lh / 2);
    ctx.fillStyle = C.grid;
    ctx.fillRect(padL, Math.round(y + lh / 2), w - padL - padR, 1);
    ctx.fillStyle = C[lane.c];
    for (const [a, b] of unionRuns(lane.ids.map((id) => litRuns(id, v0, v1)))) {
      const x0 = X(a), x1 = Math.max(x0 + 1.5, X(b));
      ctx.fillRect(x0, y + lh * 0.18, x1 - x0, lh * 0.64);
    }
  });
  canvas._geo = { ...geo, w, v0, v1, X };
}
function drawLanes(canvas) {
  const size = sizes.get(canvas);
  if (!size || size.w < 2) return;
  const view = currentView();
  if (!canvas._lanesGeo || canvas._lanesW !== size.w || canvas._lanesRem !== REM) {
    canvas._lanesGeo = lanesGeometry(canvas);
    canvas._lanesW = size.w;
    canvas._lanesRem = REM;
  }
  const geo = canvas._lanesGeo;
  const perSecond = (size.w - geo.padL - geo.padR) / (view[1] - view[0]);
  const key = [size.w, size.h, devicePixelRatio, themeStamp, S.version, S.info && S.info.id, Math.round(view[0] * perSecond), Math.round(view[1] * perSecond), REM].join("|");
  if (canvas._key !== key) { drawLanesBase(canvas, view, geo); canvas._key = key; }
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
