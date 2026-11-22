/* The dashboard's dials (rev counter, speedometer) and the gauges the car does not show (boost, coolant, battery,
   consumption, power, torque). Each canvas keeps a static layer (scale) in an off-screen canvas and redraws only the
   needle and the figures when its value moves. */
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
const quantize = (value, low, high, steps = 600) => (value === null ? "-" : Math.round(((value - low) / (high - low)) * steps));

/* ---------- dials: rev counter and speedometer, on the cards' own colours ---------- */
const A0 = (Math.PI * 5) / 6, SWEEP = (Math.PI * 4) / 3; // 240 degrees, zero at eight o'clock
// Scales of the Sandero 2 cluster: rev counter 0 to 7000 rpm without a red zone, speedometer 0 to 220 km/h.
const DIALS = {
  rpm: { max: 7000, minor: 250, major: 1000, label: 1000, text: (x) => String(x / 1000), unit: "rpm × 1000" },
  speed: { max: 220, minor: 10, major: 20, label: 40, text: (x) => String(x), unit: "km/h" },
};
// Drawn in a 220 × 196 box scaled to the canvas: arc of radius 86 around (110, 100), the figure below the hub.
const DIAL_W = 220, DIAL_H = 196, DIAL_CX = 110, DIAL_CY = 100, DIAL_R = 86;
const onStep = (x, step) => Math.abs(x / step - Math.round(x / step)) < 1e-6;
function dialFrame(ctx, w, h) {
  const s = Math.min(w / DIAL_W, h / DIAL_H);
  ctx.translate((w - DIAL_W * s) / 2, (h - DIAL_H * s) / 2);
  ctx.scale(s, s);
}
function drawDial(canvas) {
  const id = canvas.dataset.m;
  const dial = DIALS[id];
  const value = valueOf(id, cursorT());
  const [a, b] = statsRange();
  const stats = rangeStats(id, a, b);
  const angle = (x) => A0 + clamp(x / dial.max, 0, 1.01) * SWEEP;
  const at = (r, m) => [DIAL_CX + Math.cos(m) * r, DIAL_CY + Math.sin(m) * r];
  const base = (ctx, w, h) => {
    dialFrame(ctx, w, h);
    ctx.lineCap = "round";
    ctx.strokeStyle = C.grid;
    ctx.lineWidth = 9;
    ctx.beginPath(); ctx.arc(DIAL_CX, DIAL_CY, DIAL_R, A0, A0 + SWEEP); ctx.stroke();
    ctx.lineCap = "butt";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.font = font(11);
    for (let x = 0; x <= dial.max + 1e-9; x += dial.minor) {
      const m = angle(x), major = onStep(x, dial.major);
      ctx.strokeStyle = major ? C.ink2 : C.ink3;
      ctx.lineWidth = major ? 1.6 : 1;
      ctx.beginPath(); ctx.moveTo(...at(DIAL_R - 9, m)); ctx.lineTo(...at(DIAL_R - (major ? 17 : 13), m)); ctx.stroke();
      if (major && onStep(x, dial.label)) { ctx.fillStyle = C.ink2; ctx.fillText(dial.text(x), ...at(DIAL_R - 28, m)); }
    }
    ctx.fillStyle = C.ink3;
    ctx.fillText(resolve(id) ? dial.unit : "no signal", DIAL_CX, DIAL_CY + 91);
  };
  const dyn = (ctx, w, h) => {
    dialFrame(ctx, w, h);
    const color = colorOf(id);
    if (value !== null) {
      ctx.lineCap = "round";
      ctx.strokeStyle = color;
      ctx.lineWidth = 9;
      ctx.beginPath(); ctx.arc(DIAL_CX, DIAL_CY, DIAL_R, A0, Math.max(A0 + 0.001, angle(value))); ctx.stroke();
    }
    if (stats) { // maximum of the window or the selection, as a notch outside the scale
      const m = angle(stats.max);
      ctx.save();
      ctx.translate(...at(DIAL_R + 6, m));
      ctx.rotate(m + Math.PI / 2);
      ctx.fillStyle = C.ink;
      ctx.beginPath(); ctx.moveTo(0, 2.5); ctx.lineTo(-3.5, -4); ctx.lineTo(3.5, -4); ctx.closePath(); ctx.fill();
      ctx.restore();
    }
    ctx.fillStyle = C.ink;
    ctx.font = font(38, 700);
    ctx.textAlign = "center";
    ctx.textBaseline = "alphabetic";
    ctx.fillText(fmt(id, value), DIAL_CX, DIAL_CY + 74);
    if (value === null) return;
    ctx.lineCap = "round";
    ctx.strokeStyle = C.ink;
    ctx.lineWidth = 2.4;
    ctx.beginPath(); ctx.moveTo(DIAL_CX, DIAL_CY); ctx.lineTo(...at(DIAL_R - 6, angle(value))); ctx.stroke();
    ctx.fillStyle = C.surface;
    ctx.lineWidth = 2;
    ctx.beginPath(); ctx.arc(DIAL_CX, DIAL_CY, 5, 0, 7); ctx.fill(); ctx.stroke();
  };
  layered(canvas, String(!!resolve(id)), base, [quantize(value, 0, dial.max, 1000), stats ? quantize(stats.max, 0, dial.max, 400) : "-"].join("|"), dyn);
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
  return ctx.measureText(text).width;
}
/* Whether a note of width noteW fits on the figure's line, right-aligned at right, a gap after the figure. */
function fitsBeside(figureRight, noteW, right, gap) {
  return figureRight + gap + noteW <= right;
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
/* Coolant: a thermometer with the catalogue's warning and critical thresholds; the temperature at the start. */
const COOLANT = [20, 120];
function drawCoolant(canvas) {
  const m = S.measures.coolant || {};
  const c = valueOf("coolant", cursorT());
  const start = firstValue("coolant");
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
/* Bar gauges (battery, consumption, power, torque): the figure on top, the bar and its scale at the bottom, and in
   between the last minute of the measure up to the cursor, on the bar's own scale, so the card shows the trend and
   not only the value. Each one's note (threshold, average, peak) sits on the line above that curve. */
const RECENT_S = 60;
const recentKey = () => `${Math.round(cursorT() * 4)}|${S.version}`;
function barGeo(low, high) {
  return (w, h) => {
    const L = 0.7 * REM, Rr = 0.7 * REM, bh = 1.1 * REM;
    return { y0: h - bh - 1.45 * REM, bh, X: (x) => L + ((clamp(x, low, high) - low) / (high - low)) * (w - L - Rr) };
  };
}
function barTicks(ctx, X, y0, bh, ticks) {
  ctx.fillStyle = C.ink3;
  ctx.font = small();
  ctx.textAlign = "center";
  ctx.textBaseline = "alphabetic";
  for (const x of ticks) ctx.fillText(String(x), X(x), y0 + bh + 1 * REM);
}
function drawRecent(ctx, id, w, y0, labelY, [low, high], side) {
  const x0 = 0.7 * REM, x1 = w - 0.7 * REM, top = labelY + 0.45 * REM, bottom = y0 - 0.6 * REM;
  note(ctx, side, x1, labelY, "right");
  const line = resolve(id);
  if (!line || bottom - top < 1.5 * REM) return;
  const label = `last ${RECENT_S} s`; // left out when the note needs the whole line
  if (!side || fitsBeside(x0 + ctx.measureText(label).width, ctx.measureText(side).width, x1, 0.8 * REM)) {
    ctx.fillStyle = C.ink3;
    ctx.textAlign = "left";
    ctx.fillText(label, x0, labelY);
  }
  const t1 = cursorT(), t0 = t1 - RECENT_S;
  const X = (t) => x0 + ((t - t0) / RECENT_S) * (x1 - x0);
  const Y = (v) => bottom - ((clamp(v, low, high) - low) / (high - low)) * (bottom - top);
  const signed = low < 0 && high > 0;
  const baseY = Y(signed ? 0 : low);
  ctx.save();
  ctx.beginPath(); ctx.rect(x0, top - 2, x1 - x0, bottom - top + 4); ctx.clip();
  drawZones(ctx, id, Y, x0, x1);
  ctx.fillStyle = C.line;
  ctx.fillRect(x0, Math.round(baseY), x1 - x0, 1);
  strokeSegments(ctx, tracePoints(line, t0, t1, X, Y), colorOf(id), signed ? "signed" : "area", baseY, [x0, top, x1, bottom]);
  ctx.restore();
}
/* Battery: a voltmeter, the catalogue's low threshold hatched; the current beside it. */
const VOLTS = [11, 15.5];
function drawBattery(canvas) {
  const low = (S.measures.battery || {}).low;
  const v = valueOf("battery", cursorT()), amps = valueOf("battery_current", cursorT());
  const geo = barGeo(...VOLTS);
  const base = (ctx, w, h) => {
    const { y0, bh, X } = geo(w, h);
    ctx.fillStyle = C.grid;
    ctx.fillRect(X(VOLTS[0]), y0, X(VOLTS[1]) - X(VOLTS[0]), bh);
    if (low !== undefined) {
      ctx.fillStyle = hatch(ctx, C.alert, 4, 1.2);
      ctx.fillRect(X(VOLTS[0]), y0, X(low) - X(VOLTS[0]), bh);
    }
    barTicks(ctx, X, y0, bh, [11, 12, 13, 14, 15]);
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
    drawRecent(ctx, "battery", w, y0, 3.1 * REM, VOLTS, low === undefined ? "" : `low ${low}`);
  };
  layered(canvas, String(low), base, [quantize(v, VOLTS[0], VOLTS[1]), Math.round(amps ?? 0), recentKey()].join("|"), dyn);
}
/* Consumption: instant figure as a bar, the trip computer average as a notch, the flow in L/h beside it. */
function drawFuel(canvas) {
  const scale = (S.measures.fuel_l100 || {}).range || [0, 20];
  const [low, high] = scale;
  const l100 = valueOf("fuel_l100", cursorT()), avg = valueOf("trip_l100", cursorT()), lh = valueOf("fuel_lh", cursorT());
  const geo = barGeo(low, high);
  const base = (ctx, w, h) => {
    const { y0, bh, X } = geo(w, h);
    ctx.fillStyle = C.grid;
    ctx.fillRect(X(low), y0, X(high) - X(low), bh);
    barTicks(ctx, X, y0, bh, niceTicks(low, high, 4));
  };
  const dyn = (ctx, w, h) => {
    const { y0, bh, X } = geo(w, h);
    if (l100 !== null) { ctx.fillStyle = C["c-fuel"]; ctx.fillRect(X(low), y0 + 2, X(l100) - X(low), bh - 4); }
    if (avg !== null) {
      const x = X(avg);
      ctx.fillStyle = C.ink;
      ctx.beginPath(); ctx.moveTo(x, y0 - 1); ctx.lineTo(x - 0.3 * REM, y0 - 0.5 * REM); ctx.lineTo(x + 0.3 * REM, y0 - 0.5 * REM); ctx.closePath(); ctx.fill();
      ctx.fillRect(x - 1, y0, 2, bh);
    }
    figure(ctx, fmt("fuel_l100", l100), 0.7 * REM, 2 * REM);
    note(ctx, lh === null ? "" : `${fmt("fuel_lh", lh)} L/h`, w - 0.7 * REM, 1.9 * REM, "right");
    drawRecent(ctx, "fuel_l100", w, y0, 3.1 * REM, scale, avg === null ? "" : `▼ average ${fmt("trip_l100", avg)}`);
  };
  layered(canvas, `${low}|${high}`, base, [quantize(l100, low, high), quantize(avg, low, high), quantize(lh, 0, 20, 200), recentKey()].join("|"), dyn);
}
/* Power or torque: a bar either side of zero, engine braking hatched; for torque, the requested torque as a notch.
   Above the curve, the peak of the window or the selection. */
function drawBipolar(canvas) {
  const id = canvas.dataset.m, ref = canvas.dataset.ref || null;
  const scale = (S.measures[id] || {}).range || [0, 100];
  const [low, high] = scale;
  const t = cursorT();
  const value = valueOf(id, t), wanted = ref ? valueOf(ref, t) : null;
  const [a, b] = statsRange();
  const stats = rangeStats(id, a, b);
  const geo = barGeo(low, high);
  const base = (ctx, w, h) => {
    const { y0, bh, X } = geo(w, h);
    ctx.fillStyle = C.grid;
    ctx.fillRect(X(low), y0, X(high) - X(low), bh);
    ctx.strokeStyle = C.ink2;
    ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.moveTo(Math.round(X(0)) + 0.5, y0 - 0.3 * REM); ctx.lineTo(Math.round(X(0)) + 0.5, y0 + bh + 0.2 * REM); ctx.stroke();
    barTicks(ctx, X, y0, bh, niceTicks(low, high, 4));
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
    const fw = figure(ctx, fmt(id, value), 0.7 * REM, 2 * REM);
    const unit = (S.measures[id] || {}).unit || "";
    const side = value !== null && value < -0.5 ? "engine braking" : ref && wanted !== null ? `requested ${fmt(ref, wanted)}` : "";
    ctx.font = small();
    const beside = fitsBeside(0.7 * REM + fw, ctx.measureText(side).width, w - 0.7 * REM, 0.8 * REM);
    if (beside) note(ctx, side, w - 0.7 * REM, 1.9 * REM, "right");
    else note(ctx, side, 0.7 * REM, 3.1 * REM);
    const peak = stats ? `↑ ${fmt(id, stats.max)} ${unit} at ${elapsed(stats.maxT)}` : "";
    drawRecent(ctx, id, w, y0, (beside || !side ? 3.1 : 4.2) * REM, scale, peak);
  };
  layered(canvas, `${id}|${low}|${high}`, base, [quantize(value, low, high), quantize(wanted, low, high), stats ? Math.round(stats.max) : "-", stats ? Math.round(stats.maxT) : "-", recentKey()].join("|"), dyn);
}
