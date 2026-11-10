/* État partagé, fonctions de base, formats, accès aux mesures. */
"use strict";


const SPEEDS = [0.25, 0.5, 1, 2, 4, 8, 16, 32];
const WINDOWS = [[60, "1 min"], [120, "2 min"], [300, "5 min"], [900, "15 min"]];
const HOLD_CAP = 30;
const COCKPIT_MAX = 6;
const HEAD_STEPS = 32;
const HEAD_GAMMA = 1 / 2.2;
const HEAD_HALF_EXTRA = 0.5; // le trait fait 2 px : décalé d'un demi-pixel pour rester centré sur l'instant courant
const CHART_GAP_MIN = 33; // ms entre deux dessins des courbes du tableau de bord : 30 fois par seconde au plus
const CHART_GAP_MAX = 250;
const CHART_BUDGET = 6; // au plus une image sur 6 : mesuré sur l'image qui suit le dessin, peinture des canvas comprise
const HASH_DELAY = 250;
const TRIPS_PAGE = 100;
const MIN_CURVE_SECONDS = 3; // en comparaison : une tranche de pédale vue moins longtemps ne fait pas une moyenne
const STATUS_LABEL = { unverified: "unverified", reduced_scale: "reduced scale", refuted: "refuted" };
const TABS = ["dashboard", "charts", "stats", "overall", "compare", "diagnostics"];
const ECO_LABEL = { eco: "Eco", normal: "Normal", mixed: "Mixed" };
// Dans un panneau, une seule couleur (le type) : les courbes se distinguent par le tracé et une teinte plus claire.
const LINE_DASH = [undefined, [6, 3], [2, 3], [10, 3, 2, 3]];
const LINE_LIGHTEN = [0, 0.35, 0.55, 0.2];

const S = {
  meta: null, measures: {}, sessions: [], info: null, data: {}, catalog: {}, t0: 0, duration: 0, rowid: 0,
  tab: "dashboard", t: 0, playing: false, speed: 1, loop: false, follow: false, win: 300, sel: null,
  charts: [], source: null, tiles: [], lastFrame: 0, lastChartPaint: 0, lastChartT: 0, chartGap: CHART_GAP_MIN, chartsJustPainted: false, lastTilePaint: 0, lastLayout: 0, dirty: false, relayout: false,
  sort: "index", sortDir: 1, overallGroup: "day", statsTimer: null, hashTimer: null, compareWith: null, cache: new Map(), sessionsKey: "", openCount: 0,
};

const $ = (id) => document.getElementById(id);

/* Écrire la même valeur coûte quand même un recalcul de style : ces fonctions n'écrivent que ce qui change. */
function setText(node, text) { if (node.textContent !== text) node.textContent = text; }
function setHidden(node, hidden) { if (node.hidden !== hidden) node.hidden = hidden; }

/* Texte toujours inséré avec textContent : les libellés viennent de fichiers. */
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "text") node.textContent = value;
    else if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value !== undefined && value !== null && value !== false) node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children) if (child !== null && child !== undefined && child !== false) node.append(child);
  return node;
}
const colorCache = new Map();
function css(name) {
  if (!colorCache.has(name)) colorCache.set(name, getComputedStyle(document.documentElement).getPropertyValue(name).trim());
  return colorCache.get(name);
}
const typeColor = (type) => css(`--t-${type}`);
function lineColor(type, index) {
  const hex = typeColor(type), mix = LINE_LIGHTEN[index] || 0;
  if (!mix) return hex;
  const channel = (i) => Math.round(parseInt(hex.slice(i, i + 2), 16) * (1 - mix) + 255 * mix).toString(16).padStart(2, "0");
  return `#${channel(1)}${channel(3)}${channel(5)}`;
}
function typeDot(type) { return el("span", { class: "dot", style: `--c:${typeColor(type)}` }); }
function lineKey(type, index) { return el("span", { class: `key d${index}`, style: `--c:${lineColor(type, index)}` }); }

async function api(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url} : ${response.status}`);
  return response.json();
}
/* ---------- formats ---------- */
const numberFormats = new Map();
function num(value, digits = 1) {
  if (value === null || value === undefined || Number.isNaN(value)) return "–";
  if (!numberFormats.has(digits)) numberFormats.set(digits, new Intl.NumberFormat("en-GB", { maximumFractionDigits: digits, minimumFractionDigits: digits }));
  return numberFormats.get(digits).format(value);
}
function auto(value) {
  if (value === null || value === undefined) return "–";
  const size = Math.abs(value);
  return Number(value).toLocaleString("en-GB", { maximumFractionDigits: size >= 100 ? 0 : size >= 10 ? 1 : 2 });
}
function elapsed(seconds) {
  const total = Math.max(0, Math.floor(seconds));
  const h = Math.floor(total / 3600), m = Math.floor((total % 3600) / 60), s = total % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
}
function duration(seconds) {
  if (seconds === null || seconds === undefined) return "–";
  const rounded = Math.round(seconds);
  if (rounded < 60) return `${rounded} s`;
  if (rounded < 600) return `${Math.floor(rounded / 60)} min ${String(rounded % 60).padStart(2, "0")}`;
  const m = Math.round(seconds / 60);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${String(m % 60).padStart(2, "0")}`;
}
function wall(t) {
  return new Date((S.t0 + t) * 1000).toLocaleTimeString("en-GB");
}
function startOf(info) { return info.t0 ? new Date(info.t0 * 1000) : new Date(info.started); }
const HOUR_FORMAT = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit" });
const DAY_FORMAT = new Intl.DateTimeFormat("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
const SHORT_DAY_FORMAT = new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short" });
function tripHour(info) { return HOUR_FORMAT.format(startOf(info)); }
function tripDay(info) { return DAY_FORMAT.format(startOf(info)); }
function tripName(info) { return `${SHORT_DAY_FORMAT.format(startOf(info))} · ${tripHour(info)}`; }
function tripFacts(info) {
  if (!info.samples) return "no data";
  return info.kind === "trip" ? `${num(info.distance_km, 1)} km · ${duration(info.duration_s)}` : `stationary · ${duration(info.duration_s)}`;
}
/* ---------- données ---------- */
function valueAt(name, t) {
  const series = S.data[name];
  if (!series || !series.t.length) return null;
  const found = indexAt(series.t, t);
  if (found < 0 || (t - series.t[found] > HOLD_CAP && !isOnChange(name))) return null;
  return series.v[found];
}
function indexAt(xs, t) {
  let low = 0, high = xs.length - 1, found = -1;
  while (low <= high) {
    const mid = (low + high) >> 1;
    if (xs[mid] <= t) { found = mid; low = mid + 1; } else high = mid - 1;
  }
  return found;
}
function hasSignal(name) { return !!(S.data[name] && S.data[name].t.length); }
function isOnChange(name) { return String((S.catalog[name] || {}).source || "").startsWith("can:"); }
function statusOf(name) { return (S.catalog[name] || {}).status || ""; }
function statusTag(name) {
  const status = statusOf(name);
  if (!status) return null;
  return el("span", { class: "tag", text: STATUS_LABEL[status] || status, title: "Not confirmed against a reference on the car" });
}
/* La source de cette mesure dans la session ouverte : la première présente. */
function resolve(id) {
  const measure = S.measures[id];
  if (!measure) return null;
  const source = measure.sources.find((x) => hasSignal(x.s));
  return source ? { measure, s: source.s, k: source.k || 1 } : null;
}
function panelLines(panel) {
  const lines = [];
  panel.series.forEach((entry, index) => {
    const line = resolve(entry.m);
    if (line) lines.push({ ...line, n: entry.n || line.measure.short || line.measure.title, index });
  });
  return lines;
}
function joinPanel(panel) {
  const lines = panelLines(panel);
  const tables = lines.map((line) => {
    const data = S.data[line.s];
    let xs = data.t, ys = line.k === 1 ? data.v : data.v.map((v) => +(v * line.k).toFixed(4));
    if (isOnChange(line.s) && xs[xs.length - 1] < S.duration) {
      xs = [...xs, S.duration];
      ys = [...ys, ys[ys.length - 1]];
    }
    return [xs, ys];
  });
  if (!tables.length) return { lines, data: [[]] };
  return { lines, data: uPlot.join(tables) };
}
