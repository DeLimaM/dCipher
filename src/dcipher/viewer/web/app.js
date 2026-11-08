/* Tableau de bord de la Sandero : direct, rejeu, statistiques. Lecture seule : seule la vidéo écrit, dans son cache.
   Une grandeur = une mesure (S.meta.measures) : sa source est résolue selon ce que contient la session. */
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
const TABS = ["dashboard", "charts", "stats", "compare", "diagnostics"];
const ECO_LABEL = { eco: "Eco", normal: "Normal", mixed: "Mixed" };
// Dans un panneau, une seule couleur (le type) : les courbes se distinguent par le tracé et une teinte plus claire.
const LINE_DASH = [undefined, [6, 3], [2, 3], [10, 3, 2, 3]];
const LINE_LIGHTEN = [0, 0.35, 0.55, 0.2];

const S = {
  meta: null, measures: {}, sessions: [], info: null, data: {}, catalog: {}, t0: 0, duration: 0, rowid: 0,
  tab: "dashboard", t: 0, playing: false, speed: 1, loop: false, follow: false, win: 300, sel: null,
  charts: [], source: null, tiles: [], lastFrame: 0, lastChartPaint: 0, lastChartT: 0, chartGap: CHART_GAP_MIN, chartsJustPainted: false, lastTilePaint: 0, lastLayout: 0, dirty: false, relayout: false,
  sort: "index", sortDir: 1, statsTimer: null, hashTimer: null, compareWith: null, cache: new Map(), sessionsKey: "", openCount: 0,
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

/* ---------- graphiques ---------- */
function formatCompact(v) {
  return Math.abs(v) >= 10000 ? `${Math.round(v / 1000)}k` : v.toLocaleString("en-GB", { maximumFractionDigits: 2 });
}
/* Échelle de l'interface (1 jusqu'à 1650 px de large) : la taille du texte racine, fixée par style.css. */
let cachedScale = 0; // lue à chaque dessin de courbe : remise à zéro au redimensionnement
function uiScale() {
  if (!cachedScale) cachedScale = parseFloat(getComputedStyle(document.documentElement).fontSize) / 10;
  return cachedScale;
}
function axisStyle() {
  const s = uiScale();
  // Taille entière : uPlot relit la police avec /(\d+)px/ et se tromperait sur « 17.05px ».
  return { stroke: css("--muted"), grid: { stroke: css("--grid"), width: 1 }, ticks: { stroke: css("--line"), width: 1, size: 3 * s }, font: `${Math.round(11 * s)}px system-ui, sans-serif` };
}
function endLabels(u, lines) {
  if (lines.length < 2) return;
  const { ctx } = u;
  const [xMin, xMax] = [u.scales.x.min, u.scales.x.max];
  const ratio = uPlot.pxRatio * uiScale();
  ctx.save();
  ctx.font = `${11 * ratio}px system-ui, sans-serif`;
  ctx.fillStyle = css("--ink2");
  ctx.textBaseline = "middle";
  ctx.textAlign = "left";
  const taken = [];
  lines.forEach((line, i) => {
    if (!u.series[i + 1].show) return;
    const xs = u.data[0], ys = u.data[i + 1];
    let index = xs.length - 1;
    while (index >= 0 && (xs[index] > xMax || ys[index] === null || ys[index] === undefined)) index--;
    if (index < 0 || xs[index] < xMin) return;
    const y = u.valToPos(ys[index], "y", true);
    if (taken.some((other) => Math.abs(other - y) < 13 * ratio)) return; // pas d'empilement : la légende reste
    taken.push(y);
    ctx.fillText(line.n, u.bbox.left + u.bbox.width + 5 * ratio, y);
  });
  ctx.restore();
}
function showTip(u, panel, lines) {
  const tip = $("tip");
  const index = u.cursor.idx;
  if (index === null || index === undefined || !u.__hover) { tip.hidden = true; return; }
  const x = u.data[0][index];
  tip.replaceChildren(el("div", { class: "when", text: `${elapsed(x)} · ${wall(x)}` }));
  lines.forEach((line, i) => {
    if (!u.series[i + 1].show) return;
    const raw = valueAt(line.s, x);
    const text = panel.states ? (panel.states[raw] || "–") : `${raw === null ? "–" : num(raw * line.k, line.measure.digits)} ${line.measure.unit}`;
    tip.append(el("div", { class: "row" }, lineKey(panel.type, line.index), el("b", { text }), lines.length > 1 ? el("span", { class: "name", text: line.n }) : null));
  });
  tip.hidden = false;
  const box = u.over.getBoundingClientRect();
  const left = box.left + u.cursor.left + 14;
  const width = tip.offsetWidth;
  tip.style.left = `${left + width > innerWidth - 8 ? box.left + u.cursor.left - width - 14 : left}px`;
  tip.style.top = `${Math.max(8, box.top + 6)}px`;
}
function makePanel(panel, host, height) {
  const { lines, data } = joinPanel(panel);
  if (!lines.length) return null;
  const head = el("div", { class: "panel-head" }, typeDot(panel.type), el("h3", { text: panel.title }), el("span", { class: "unit", text: panel.unit }));
  if (lines.length === 1) { const tag = statusTag(lines[0].s); if (tag) head.append(tag); }
  const legend = el("div", { class: "legend" });
  if (lines.length > 1) head.append(legend);
  const plot = el("div");
  const card = el("section", { class: "card panel" }, head, plot);
  host.append(card);
  const stepped = panel.step ? uPlot.paths.stepped({ align: 1 }) : undefined;
  const s = uiScale();
  const opts = {
    width: Math.max(plot.clientWidth, 280),
    height: height * s,
    padding: [10 * s, (lines.length > 1 ? 74 : 18) * s, 0, 0], // à droite : la moitié de la dernière étiquette de temps
    legend: { show: false },
    cursor: { sync: { key: "dash" }, y: false, drag: { x: true, y: false, setScale: false }, points: { size: 7 * s } },
    scales: {
      x: { time: false, auto: false, range: () => xRange() },
      y: { range: (u, min, max) => {
        if (panel.states) return [0.5, Object.keys(panel.states).length + 0.5];
        if (panel.ymax) return [0, Math.min(panel.ymax, Math.max(max * 1.1, 1))];
        if (min === null || max === null) return [0, 1];
        const pad = (max - min) * 0.1 || Math.abs(max) * 0.1 || 1;
        const low = min >= 0 && min - pad < 0 ? 0 : min - pad;
        return [low, max + pad];
      } },
    },
    axes: [
      { ...axisStyle(), values: (u, values) => values.map((v) => elapsed(v)), size: 26 * s },
      {
        ...axisStyle(),
        size: 50 * s,
        ...(panel.states
          ? { splits: () => Object.keys(panel.states).map(Number), values: (u, values) => values.map((v) => panel.states[v] || "") }
          : { values: (u, values) => values.map(formatCompact) }),
      },
    ],
    series: [
      {},
      ...lines.map((line) => ({
        label: line.n,
        stroke: lineColor(panel.type, line.index),
        width: (line.index ? 1.5 : 2) * s,
        dash: LINE_DASH[line.index]?.map((part) => part * s),
        spanGaps: true,
        points: { show: false },
        paths: stepped,
      })),
    ],
    hooks: {
      setCursor: [(u) => showTip(u, panel, lines)],
      draw: [(u) => endLabels(u, lines)],
      setSelect: [(u) => {
        if (u.select.width > 4) {
          const a = u.posToVal(u.select.left, "x"), b = u.posToVal(u.select.left + u.select.width, "x");
          setSelection(a, b);
        }
        u.setSelect({ left: 0, width: 0, top: 0, height: 0 }, false);
      }],
    },
  };
  const u = new uPlot(opts, data, plot);
  u.__observer = keepWidth(u, plot);
  u.__panel = panel;
  u.__lines = lines;
  u.over.addEventListener("mouseenter", () => { u.__hover = true; });
  u.over.addEventListener("mouseleave", () => { u.__hover = false; $("tip").hidden = true; });
  u.__head = el("div", { class: "playhead" });
  u.over.append(u.__head);
  u.__range = el("div", { class: "selrange", hidden: true });
  u.over.append(u.__range);
  if (lines.length > 1) {
    lines.forEach((line, i) => {
      const button = el("button", { "aria-pressed": "true", title: "Show or hide" }, lineKey(panel.type, line.index), line.n);
      const tag = statusTag(line.s);
      if (tag) button.append(tag);
      button.addEventListener("click", () => {
        const show = !u.series[i + 1].show;
        u.setSeries(i + 1, { show });
        button.setAttribute("aria-pressed", String(show));
      });
      legend.append(button);
    });
  }
  S.charts.push(u);
  return u;
}
function keepWidth(u, plot) {
  let queued = false;
  // À l'image suivante : redimensionner pendant le rappel relance l'observateur et provoque une erreur du navigateur.
  const observer = new ResizeObserver(() => {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => {
      queued = false;
      const width = plot.clientWidth;
      if (S.charts.includes(u) && width > 0 && width !== u.width) { u.setSize({ width, height: u.height }); placeOverlays(); }
    });
  });
  observer.observe(plot);
  return observer;
}
function xRange() {
  if (S.tab === "dashboard") {
    const end = Math.max(S.t, Math.min(S.win, S.duration));
    return [Math.max(0, end - S.win), Math.max(end, 1)];
  }
  if (S.sel) return [S.sel[0], S.sel[1]];
  return [0, Math.max(S.duration, 1)];
}
function destroyCharts() {
  for (const u of S.charts) {
    if (u.__observer) u.__observer.disconnect();
    u.destroy();
  }
  S.charts = [];
  S.tiles = [];
  $("tip").hidden = true;
}
/* Le navigateur cale un trait sur un pixel entier : à ×1 il saute d'un pixel toutes les 0,4 s, ce qui se voit.
   La position exacte est donc rendue par les deux colonnes de bord d'un trait de 2 px, sur trois colonnes : celle du
   centre reste à pleine intensité. Avec un trait de 1 px réparti sur deux colonnes, la colonne la plus brillante
   passait du simple au double à chaque pixel parcouru : à l'écran, une pulsation de 2 à 20 Hz selon la vitesse.
   La racine compense le gamma de l'écran, pour que la lumière totale reste constante. */
function placeHead(u, time, left) {
  const x = left + u.valToPos(time, "x") - HEAD_HALF_EXTRA;
  const whole = Math.floor(x);
  const step = Math.round((x - whole) * HEAD_STEPS);
  const key = whole * (HEAD_STEPS + 1) + step;
  if (key === u.__headKey) return; // à 240 Hz, la plupart des images ne changent rien
  u.__headKey = key;
  const part = step / HEAD_STEPS;
  u.__head.style.transform = `translateX(${whole - left}px)`;
  u.__head.style.setProperty("--a", ((1 - part) ** HEAD_GAMMA).toFixed(3));
  u.__head.style.setProperty("--b", (part ** HEAD_GAMMA).toFixed(3));
}
function placeOverlays() {
  // Toutes les positions d'abord : lire après avoir écrit relancerait le calcul des styles, une fois par courbe et par image.
  const lefts = S.charts.map((u) => (u.__head ? u.over.getBoundingClientRect().left : 0));
  S.charts.forEach((u, index) => {
    if (!u.__head) return;
    const { min, max } = u.scales.x;
    // Tableau de bord : l'échelle n'est pas recalculée à chaque image et l'instant courant la dépasse entre-temps.
    // Sans cette borne, la barre serait masquée à presque toutes les images, ce qui la fait clignoter.
    const t = S.tab === "dashboard" ? Math.min(S.t, max) : S.t;
    const visible = t >= min && t <= max;
    setHidden(u.__head, !visible);
    if (visible) placeHead(u, t, lefts[index]);
    if (S.sel && S.tab === "dashboard") {
      const a = u.valToPos(Math.max(S.sel[0], min), "x"), b = u.valToPos(Math.min(S.sel[1], max), "x");
      setHidden(u.__range, !(b > a));
      const key = `${a}:${b}`;
      if (key !== u.__rangeKey) {
        u.__rangeKey = key;
        u.__range.style.left = `${a}px`;
        u.__range.style.width = `${Math.max(0, b - a)}px`;
      }
    } else setHidden(u.__range, true);
  });
}
function refreshCharts(rejoin) {
  const [min, max] = xRange();
  for (const u of S.charts) {
    if (!u.__panel) continue;
    if (rejoin) {
      const { lines, data } = joinPanel(u.__panel);
      if (lines.length === u.__lines.length) u.setData(data, false);
    }
    u.setScale("x", { min, max });
  }
  placeOverlays();
}

/* ---------- bord ---------- */
function injectionState(t) {
  const engine = resolve("rpm");
  const rpm = engine ? valueAt(engine.s, t) : null;
  if (rpm === null) return null;
  if (rpm < 300) return "engine off";
  if (rpm < 900) return "active";
  const qty = valueAt("fuel_qty_mg", t), load = valueAt("load", t);
  const cut = qty !== null ? qty <= 0 : load !== null && load <= 1;
  return cut ? "fuel cut" : "active";
}
function ecoState(t) {
  const eco = valueAt("eco_mode", t);
  return eco === 1 ? "eco" : eco === 2 ? "normal" : "unknown";
}
function tripComputer(t) {
  const km = valueAt("trip_km", t), fuel = valueAt("trip_fuel_l", t), avg = valueAt("trip_l100", t);
  return km === null ? "–" : `${num(km, 1)} km · ${num(fuel, 1)} L · ${num(avg, 1)} L/100`;
}
function renderCockpit(view) {
  S.stateNodes = {};
  const status = el("div", { class: "statusline" });
  for (const [key, label] of [["motor", "Injection"], ["eco", "Mode"], ["trip", "Trip computer"]]) {
    const value = el("b", { text: "–" });
    S.stateNodes[key] = value;
    status.append(el("span", {}, `${label} `, value));
  }
  const group = el("div", { class: "seg", role: "group", "aria-label": "Chart window" });
  for (const [seconds, label] of WINDOWS) {
    group.append(el("button", { text: label, class: S.win === seconds ? "on" : "", onclick: () => { S.win = seconds; render(); } }));
  }
  status.append(group);
  view.append(status);
  const tiles = el("div", { class: "tiles" });
  S.tiles = [];
  for (const id of S.meta.tiles) {
    const line = resolve(id);
    if (!line) continue;
    const { measure } = line;
    const value = el("span", { text: "–" });
    const alert = el("div", { class: "alert" });
    const canvas = el("canvas", { "aria-hidden": "true" });
    const label = el("div", { class: "label" }, typeDot(measure.type), el("span", { text: measure.short || measure.title }), statusTag(line.s));
    tiles.append(el("div", { class: "tile" }, label, el("div", { class: "value" }, value, el("span", { class: "unit", text: measure.unit })), alert, canvas));
    S.tiles.push({ line, value, canvas, alert, color: typeColor(measure.type) });
  }
  // Deux rangées pleines quand le nombre le permet ; sinon la dernière s'étire (style.css) : jamais de case vide.
  tiles.style.setProperty("--cols-wide", Math.ceil(S.tiles.length / 2) || 1);
  tiles.style.setProperty("--cols-mid", Math.ceil(S.tiles.length / 3) || 1);
  view.append(tiles);
  const panels = S.meta.cockpit.map((id) => S.meta.panels.find((p) => p.id === id))
    .filter((panel) => panel && panelLines(panel).length).slice(0, COCKPIT_MAX);
  const host = el("div", { class: "grid2 cockpit" });
  host.style.setProperty("--cols-wide", panels.length === 4 ? 2 : Math.min(panels.length, 3) || 1);
  view.append(host);
  for (const panel of panels) makePanel(panel, host, 170);
  const shown = panels.length;
  if (!S.tiles.length && !shown) view.append(el("div", { class: "note", text: "No decoded data in this trip." }));
  fitCockpit(host);
  paintTiles();
}
/* Les courbes du tableau de bord prennent toute la hauteur restante, sans jamais descendre sous leur taille de base. */
function fitCockpit(host) {
  const [first] = S.charts;
  if (!first) return;
  const gap = 12 * uiScale();
  const rows = new Set(S.charts.map((u) => u.root.closest(".panel").offsetTop)).size;
  // Titre et marges d'un panneau. Pas `first.height` : uPlot n'a pas encore pris sa taille dans la page à cet instant.
  const chrome = first.root.closest(".panel").offsetHeight - first.root.parentElement.offsetHeight;
  const space = innerHeight - (host.getBoundingClientRect().top + scrollY) - $("transport").offsetHeight - gap - 16;
  const height = Math.floor((space - gap * (rows - 1)) / rows - chrome);
  if (height > first.height) for (const u of S.charts) u.setSize({ width: u.width, height });
}
function paintSpark(tile, t, width, height) {
  const { canvas, line, color } = tile;
  const series = S.data[line.s];
  const ratio = devicePixelRatio || 1;
  if (!width || !series) return;
  if (canvas.width !== width * ratio) { canvas.width = width * ratio; canvas.height = height * ratio; }
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const start = t - 60;
  const from = Math.max(indexAt(series.t, start), 0);
  const to = indexAt(series.t, t);
  if (to - from < 1) return;
  let min = Infinity, max = -Infinity;
  for (let i = from; i <= to; i++) {
    if (series.v[i] < min) min = series.v[i];
    if (series.v[i] > max) max = series.v[i];
  }
  const span = max - min || 1;
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.5 * ratio;
  ctx.lineJoin = "round";
  ctx.beginPath();
  for (let i = from; i <= to; i++) {
    const px = ((Math.max(series.t[i], start) - start) / 60) * canvas.width;
    const py = canvas.height - 2 * ratio - ((series.v[i] - min) / span) * (canvas.height - 4 * ratio);
    if (i === from) ctx.moveTo(px, py); else ctx.lineTo(px, py);
  }
  ctx.stroke();
}
function paintTiles() {
  const t = S.t;
  // Toutes les mesures d'abord : lire une taille après avoir écrit un texte forcerait un calcul de mise en page par tuile.
  const sizes = S.tiles.map((tile) => [tile.canvas.clientWidth, tile.canvas.clientHeight]);
  S.tiles.forEach((tile, index) => {
    const { measure, s, k } = tile.line;
    const raw = valueAt(s, t);
    const value = raw === null ? null : raw * k;
    setText(tile.value, num(value, measure.digits));
    let message = "", level = "";
    if (value !== null) {
      if (measure.crit && value >= measure.crit) { message = "⛔ Too high"; level = "crit"; }
      else if (measure.warn && value >= measure.warn) { message = "⚠ High"; level = "warn"; }
      else if (measure.low && value < measure.low) { message = "⚠ Low"; level = "warn"; }
    }
    if (tile.alert.textContent !== message) {
      tile.alert.textContent = message;
      tile.alert.className = `alert ${level}`;
    }
    paintSpark(tile, t, ...sizes[index]);
  });
  if (S.stateNodes && S.tab === "dashboard") {
    setText(S.stateNodes.motor, injectionState(t) || "unknown");
    setText(S.stateNodes.eco, ecoState(t));
    setText(S.stateNodes.trip, tripComputer(t));
  }
}

/* ---------- courbes ---------- */
function renderCurves(view) {
  view.append(el("div", { class: "hint", text: "Drag across a chart to select a section: stats, playback and video then use only that section." }));
  const host = el("div", { class: "grid2" });
  view.append(host);
  for (const panel of S.meta.panels) makePanel(panel, host, 160);
}

/* ---------- statistiques ---------- */
function kpi(label, value, sub) {
  const box = el("div", { class: "kpi" }, el("div", { class: "label", text: label }), el("div", { class: "value", text: value }));
  if (sub) box.append(el("div", { class: "sub", text: sub }));
  return box;
}
function kpiRow(k) {
  const row = el("div", { class: "kpis" });
  row.append(kpi("Duration", duration(k.duration_s), `engine running ${duration(k.running_s)}`));
  row.append(kpi("Distance", `${num(k.distance_km, 2)} km`, k.trip_km_delta !== null ? `trip computer ${num(k.trip_km_delta, 1)} km` : "from speed"));
  row.append(kpi("Average speed", `${num(k.avg_speed_moving, 1)} km/h`, "while moving"));
  row.append(kpi("Idling", duration(k.idle_s), k.duration_s ? `${num((100 * k.idle_s) / k.duration_s, 0)}% of the time` : ""));
  row.append(kpi("Fuel cut", duration(k.cut_s), "foot off, engine braking"));
  if (k.fuel_calc_l !== null) {
    const source = k.fuel_source === "counter" ? "66A counter" : k.trip_fuel_delta !== null ? `trip computer ${num(k.trip_fuel_delta, 1)} L` : "";
    row.append(kpi("Consumption", k.l100_calc !== null ? `${num(k.l100_calc, 1)} L/100` : "–", `${num(k.fuel_calc_l, 2)} L${source ? ` · ${source}` : ""}`));
  }
  if (k.eco_share !== null) row.append(kpi("Eco mode", `${num(100 * k.eco_share, 0)}%`, "of the time"));
  return row;
}
function barsCard(h) {
  const card = el("section", { class: "card" }, el("div", { class: "panel-head" }, typeDot(h.type), el("h3", { text: h.title }), el("span", { class: "unit", text: h.unit })));
  const max = Math.max(...h.bands.map((b) => b.seconds), 1);
  if (!h.bands.some((b) => b.seconds)) { card.append(el("p", { class: "muted", text: "No data in this section." })); return card; }
  const bars = el("div", { class: "bars" });
  const used = h.bands.map((b, i) => (b.seconds ? i : -1)).filter((i) => i >= 0);
  for (const band of h.bands.slice(used[0], used[used.length - 1] + 1)) {
    bars.append(el("div", { class: "barrow" }, el("span", { class: "lab", text: band.label }),
      el("div", { class: "bartrack" }, band.seconds ? el("div", { class: "bar", style: `width:${(100 * band.seconds) / max}%;--c:${typeColor(h.type)}` }) : null),
      el("span", { text: `${duration(band.seconds)} · ${num(100 * band.share, 0)}%` })));
  }
  card.append(bars);
  return card;
}
function heatCard(heat) {
  const card = el("section", { class: "card" }, el("h2", { text: "Engine operating map" }),
    el("p", { class: "muted", text: `Time spent: ${heat.x_label} × ${heat.y_label}.` }));
  const columns = heat.cells[0].length;
  const grid = el("div", { class: "heat", style: `grid-template-columns:56px repeat(${columns},1fr)` });
  const tip = $("tip");
  for (let row = heat.cells.length - 1; row >= 0; row--) {
    const low = heat.y_min + row * heat.y_step;
    grid.append(el("span", { class: "axislab", text: row % 3 === 0 ? auto(low) : "" }));
    for (let col = 0; col < columns; col++) {
      const seconds = heat.cells[row][col];
      const level = seconds ? Math.min(7, 1 + Math.floor((Math.sqrt(seconds / heat.max)) * 6.999)) : 0;
      const cell = el("div", { class: "cell", style: `background:var(--h${level})` });
      if (seconds) {
        cell.addEventListener("pointermove", (event) => {
          tip.replaceChildren(el("div", { class: "row" }, el("b", { text: duration(seconds) })),
            el("div", { class: "when", text: `${col * heat.x_step}–${(col + 1) * heat.x_step} rpm · ${auto(low)}–${auto(low + heat.y_step)}` }));
          tip.hidden = false;
          tip.style.left = `${Math.min(event.clientX + 12, innerWidth - 220)}px`;
          tip.style.top = `${event.clientY + 12}px`;
        });
        cell.addEventListener("pointerleave", () => { tip.hidden = true; });
      }
      grid.append(cell);
    }
  }
  grid.append(el("span"));
  for (let col = 0; col < columns; col++) grid.append(el("span", { class: "axislab", text: col % 4 === 0 ? String(col * heat.x_step) : "" }));
  const scale = el("div", { class: "scale" }, el("span", { text: "less time" }));
  for (let level = 1; level <= 7; level++) scale.append(el("i", { style: `background:var(--h${level})` }));
  scale.append(el("span", { text: `more time (max ${duration(heat.max)})` }));
  card.append(el("div", { class: "heatwrap" }, grid), scale);
  return card;
}
function statsTable(rows) {
  const columns = [["label", "Measure"], ["unit", "Unit"], ["min", "Min"], ["p05", "P5"], ["mean", "Mean"], ["median", "Median"], ["p95", "P95"], ["max", "Max"], ["stddev", "Std dev"]];
  const card = el("section", { class: "card" }, el("h2", { text: "Min, max, mean" }),
    el("p", { class: "muted", text: "Time-weighted. Click a heading to sort." }));
  const body = el("tbody");
  const indexed = rows.map((r, index) => ({ ...r, index }));
  const draw = () => {
    const sorted = [...indexed].sort((a, b) => {
      const x = a[S.sort], y = b[S.sort];
      return (typeof x === "string" ? x.localeCompare(y, "en") : x - y) * S.sortDir;
    });
    body.replaceChildren(...sorted.map((r) => el("tr", {}, el("td", {}, typeDot(r.type), r.label, " ", statusTag(r.name)), el("td", { class: "left muted", text: r.unit }),
      ...["min", "p05", "mean", "median", "p95", "max"].map((k) => el("td", { text: num(r[k], r.digits) })),
      el("td", { class: "muted", text: num(r.stddev, Math.max(r.digits, 1)) }))));
  };
  const head = el("tr");
  for (const [key, label] of columns) {
    head.append(el("th", {
      class: `sort ${key === "unit" ? "left" : ""}`, text: label, scope: "col",
      onclick: () => { S.sortDir = S.sort === key ? -S.sortDir : 1; S.sort = key; draw(); },
    }));
  }
  draw();
  card.append(el("div", { class: "tablewrap" }, el("table", {}, el("thead", {}, head), body)));
  return card;
}
async function renderStats(view) {
  const scope = S.sel ? `?from=${S.sel[0]}&to=${S.sel[1]}` : "";
  const data = await api(`/api/session/${encodeURIComponent(S.info.id)}/stats${scope}`);
  if (S.tab !== "stats") return;
  view.replaceChildren(el("div", { class: "hint", text: S.sel ? `Section ${elapsed(S.sel[0])} – ${elapsed(S.sel[1])}` : "Whole trip" }), kpiRow(data.kpis));
  const grid = el("div", { class: "grid2" });
  for (const key of ["rpm", "speed", "pedal", "boost"]) grid.append(barsCard(data.histograms[key]));
  view.append(grid);
  if (data.heatmap) view.append(heatCard(data.heatmap));
  view.append(statsTable(data.table));
}

/* ---------- comparer ---------- */
function ecoLabel(side) {
  const share = side.kpis.eco_share;
  if (share === null) return "unknown mode";
  return share > 0.95 ? "eco" : share < 0.05 ? "normal" : `eco ${num(100 * share, 0)}%`;
}
function curveCard(id, a, b, labelA, labelB) {
  const measure = S.measures[id];
  const first = a.curves[id], second = b.curves[id];
  if (!measure || (!first && !second)) return null;
  const xs = (first || second).map((p) => p.pedal);
  const ys = (curve) => (curve ? curve.map((p) => (p.seconds >= MIN_CURVE_SECONDS ? p.mean : null)) : xs.map(() => null));
  const colors = [typeColor(measure.type), css("--ink")];
  const legend = el("div", { class: "legend" },
    el("span", { class: "item" }, el("span", { class: "key", style: `--c:${colors[0]}` }), labelA),
    el("span", { class: "item" }, el("span", { class: "key d1", style: `--c:${colors[1]}` }), labelB));
  const head = el("div", { class: "panel-head" }, typeDot(measure.type), el("h3", { text: measure.title }), el("span", { class: "unit", text: `${measure.unit} by pedal (%)` }), legend);
  const plot = el("div");
  const card = el("section", { class: "card panel" }, head, plot);
  requestAnimationFrame(() => {
    const s = uiScale();
    const u = new uPlot({
      width: Math.max(plot.clientWidth, 280), height: 170 * s, legend: { show: false },
      cursor: { y: false, drag: { x: false, y: false }, points: { size: 7 * s } },
      scales: { x: { time: false } },
      axes: [{ ...axisStyle(), size: 26 * s }, { ...axisStyle(), values: (u_, v) => v.map(formatCompact), size: 50 * s }],
      // Pas de ligne à travers les tranches de pédale sans données : on ne sait rien de ce qu'il s'y passe.
      series: [{}, { stroke: colors[0], width: 2 * s, points: { show: true, size: 8 * s, fill: colors[0], stroke: colors[0], width: 1 } },
        { stroke: colors[1], width: 2 * s, dash: LINE_DASH[1].map((part) => part * s), points: { show: true, size: 8 * s, fill: colors[1], stroke: colors[1], width: 1 } }],
      hooks: { setCursor: [(c) => {
        const tip = $("tip");
        const i = c.cursor.idx;
        if (i === null || i === undefined || !c.__hover) { tip.hidden = true; return; }
        tip.replaceChildren(el("div", { class: "when", text: `pedal ${num(xs[i], 0)}%` }));
        [[labelA, first], [labelB, second]].forEach(([label, curve], k) => {
          const p = curve && curve[i];
          const value = p && p.seconds >= MIN_CURVE_SECONDS ? p.mean : null;
          tip.append(el("div", { class: "row" }, el("span", { class: `key d${k}`, style: `--c:${colors[k]}` }),
            el("b", { text: `${num(value, measure.digits)} ${measure.unit}` }),
            el("span", { class: "name", text: `${label}${p ? ` · ${duration(p.seconds)}` : ""}` })));
        });
        tip.hidden = false;
        const box = c.over.getBoundingClientRect();
        tip.style.left = `${Math.min(box.left + c.cursor.left + 14, innerWidth - 240)}px`;
        tip.style.top = `${box.top + 6}px`;
      }] },
    }, [xs, ys(first), ys(second)], plot);
    u.__observer = keepWidth(u, plot);
    u.over.addEventListener("mouseenter", () => { u.__hover = true; });
    u.over.addEventListener("mouseleave", () => { u.__hover = false; $("tip").hidden = true; });
    S.charts.push(u);
  });
  return card;
}
async function renderCompare(view) {
  const others = S.sessions.filter((s) => s.samples && s.id !== S.info.id);
  if (!others.length) {
    view.replaceChildren(el("div", { class: "note", text: "You need at least two trips with data." }));
    return;
  }
  if (!others.some((o) => o.id === S.compareWith)) S.compareWith = (others.find(isTrip) || others[0]).id;
  const other = others.find((o) => o.id === S.compareWith);
  const choose = el("button", {
    class: "trip-button", text: `${tripName(other)} · ${tripFacts(other)} ▾`,
    onclick: () => openTripPicker({ title: "Compare with", exclude: S.info.id, selected: S.compareWith, onPick: (id) => { S.compareWith = id; render(); } }),
  });
  view.replaceChildren(el("div", { class: "toolbar" }, el("span", { class: "muted", text: "A" }), el("b", { text: `${tripName(S.info)} · ${tripFacts(S.info)}` }), el("span", { class: "muted", text: "compared with B" }), choose));
  const data = await api(`/api/compare?a=${encodeURIComponent(S.info.id)}&b=${encodeURIComponent(S.compareWith)}`);
  if (S.tab !== "compare") return;
  const a = data.a, b = data.b;
  const labelA = `A (${ecoLabel(a)})`, labelB = `B (${ecoLabel(b)})`;
  view.append(el("div", { class: "hint", text: "To measure eco mode: same route, warm engine, one trip in each mode. Charts compare the mean at the same pedal position." }));
  const rows = [
    ["Duration", "duration_s", duration], ["Distance (km)", "distance_km", (v) => num(v, 2)], ["Average speed (km/h)", "avg_speed_moving", (v) => num(v, 1)],
    ["Idling", "idle_s", duration], ["Fuel cut", "cut_s", duration], ["Consumption (L/100)", "l100_calc", (v) => num(v, 1)],
    ["Fuel (L)", "fuel_calc_l", (v) => num(v, 2)],
  ];
  const body = el("tbody");
  for (const [label, key, format] of rows) {
    const x = a.kpis[key], y = b.kpis[key];
    if (x === null && y === null) continue;
    const diff = x !== null && y !== null ? y - x : null;
    body.append(el("tr", {}, el("td", { text: label }), el("td", { text: format(x) }), el("td", { text: format(y) }),
      el("td", { text: diff === null ? "–" : `${diff > 0 ? "+" : diff < 0 ? "−" : ""}${format(Math.abs(diff))}` })));
  }
  const head = (labels) => el("thead", {}, el("tr", {}, ...labels.map((l) => el("th", { text: l, scope: "col", class: l === "Unit" ? "left" : "" }))));
  view.append(el("section", { class: "card" }, el("h2", { text: "Summary" }), el("div", { class: "tablewrap" }, el("table", {}, head(["", labelA, labelB, "B − A"]), body))));
  const curves = el("div", { class: "grid2" });
  for (const id of ["torque", "boost", "fuel_lh", "fuel_qty", "maf", "rpm"]) {
    const card = curveCard(id, a, b, labelA, labelB);
    if (card) curves.append(card);
  }
  if (curves.children.length) view.append(curves);
  const measuresBody = el("tbody");
  for (const measure of S.meta.measures) {
    const x = a.stats[measure.id], y = b.stats[measure.id];
    if (!x || !y) continue;
    const delta = y.mean - x.mean;
    measuresBody.append(el("tr", {}, el("td", {}, typeDot(measure.type), measure.title), el("td", { class: "left muted", text: measure.unit }),
      el("td", { text: num(x.mean, measure.digits) }), el("td", { text: num(y.mean, measure.digits) }), el("td", { text: `${delta > 0 ? "+" : delta < 0 ? "−" : ""}${num(Math.abs(delta), measure.digits)}` }),
      el("td", { text: num(x.max, measure.digits) }), el("td", { text: num(y.max, measure.digits) })));
  }
  view.append(el("section", { class: "card" }, el("h2", { text: "Means and maximums" }),
    el("div", { class: "tablewrap" }, el("table", {}, head(["Measure", "Unit", "Mean A", "Mean B", "B − A", "Max A", "Max B"]), measuresBody))));
}

/* ---------- diagnostic : ici seulement, tous les signaux bruts, avec leurs unités d'origine ---------- */
async function renderQuality(view) {
  const data = await api(`/api/session/${encodeURIComponent(S.info.id)}/events`);
  if (S.tab !== "diagnostics") return;
  const info = S.info;
  view.replaceChildren();
  const facts = el("div", { class: "kpis" });
  facts.append(kpi("Samples", num(info.samples, 0), `${num(data.signals.length, 0)} signals`));
  facts.append(kpi("Missed responses", num(data.counts.miss || 0, 0), "no answer from the ECU"));
  facts.append(kpi("Refusals", num((data.counts.refused || 0) + (data.counts.negative_response || 0), 0), "negative responses"));
  facts.append(kpi("Error frames", num(data.counts.error_frame || 0, 0), "on the bus"));
  facts.append(kpi("Definitions", info.defs_version, info.stale_defs ? `current: ${S.meta.defs_version}` : "up to date"));
  view.append(facts);
  if (info.stale_defs && info.samples) {
    view.append(el("div", { class: "note" }, "This trip was decoded with older definitions. To recompute it:",
      el("pre", { text: info.raw_path ? `logger/.venv/bin/dcipher redecode --overwrite "${info.raw_path}"` : "raw log not found" })));
  }
  const body = el("tbody");
  for (const s of data.signals) {
    body.append(el("tr", {}, el("td", {}, s.label, " ", statusTag(s.name)), el("td", { class: "left muted", text: s.unit || "" }), el("td", { class: "left muted", text: s.source || "" }), el("td", { text: num(s.samples, 0) }),
      el("td", { text: s.rate === null ? "–" : `${num(s.rate, 2)} /s` }), el("td", { text: num(s.misses, 0) })));
  }
  view.append(el("section", { class: "card" }, el("h2", { text: "Raw signals and achieved rate" }),
    el("div", { class: "tablewrap" }, el("table", {},
      el("thead", {}, el("tr", {}, ...["Signal", "Unit", "Source", "Samples", "Rate", "Missed"].map((l) => el("th", { text: l, scope: "col", class: ["Source", "Unit"].includes(l) ? "left" : "" })))), body))));
  const eventsBody = el("tbody");
  for (const event of data.events) {
    eventsBody.append(el("tr", {}, el("td", { text: elapsed(event.t) }), el("td", { class: "left", text: event.kind }), el("td", { class: "left wrap", text: event.detail || "" })));
  }
  view.append(el("section", { class: "card" }, el("h2", { text: `Events (latest ${num(data.events.length, 0)})` }),
    el("div", { class: "tablewrap" }, el("table", {},
      el("thead", {}, el("tr", {}, ...["Time", "Type", "Detail"].map((l) => el("th", { text: l, scope: "col", class: l === "Time" ? "" : "left" })))), eventsBody))));
}

/* ---------- rendu général ---------- */
function liveHelp() {
  return el("div", { class: "note" }, el("strong", { text: "No trips yet. " }), "Plug in the board and start recording: the trip will appear here.", el("pre", { text: "voiture" }));
}
function render() {
  destroyCharts();
  clearInterval(S.statsTimer);
  S.lastLayout = performance.now();
  S.relayout = false;
  const view = $("view");
  view.replaceChildren();
  document.querySelectorAll("#tabs button").forEach((button) => button.setAttribute("aria-selected", String(button.dataset.tab === S.tab)));
  if (!S.info) {
    view.append(liveHelp());
    $("transport").hidden = true;
    return;
  }
  $("transport").hidden = false;
  const fail = (error) => view.replaceChildren(el("div", { class: "note", text: `Could not read: ${error.message}` }));
  if (S.tab !== "dashboard" && S.tab !== "charts") view.append(el("div", { class: "loading", text: "Loading…" }));
  if (S.tab === "dashboard") renderCockpit(view);
  else if (S.tab === "charts") renderCurves(view);
  else if (S.tab === "stats") {
    renderStats(view).catch(fail);
    if (S.info.live) S.statsTimer = setInterval(() => renderStats(view).catch(fail), 5000);
  } else if (S.tab === "compare") renderCompare(view).catch(fail);
  else renderQuality(view).catch(fail);
  refreshCharts(false);
  writeHash();
}
/* Laisse la place de la barre de lecture sous la page. Suivie par un observateur : la lire à chaque image forçait la mise en page. */
function fitFooter() {
  const footer = $("transport");
  const padding = footer.hidden ? "16px" : `${footer.offsetHeight + 16}px`;
  if (document.body.style.paddingBottom !== padding) document.body.style.paddingBottom = padding;
}
function paintTransport() {
  const scrub = $("scrub");
  const max = String(Math.max(S.duration, 0.1));
  if (scrub.max !== max) scrub.max = max;
  scrub.value = String(S.t);
  setText($("clock"), `${elapsed(S.t)} / ${elapsed(S.duration)}${S.duration ? ` · ${wall(S.t)}` : ""}`);
  const live = S.info && S.info.live;
  const play = $("play");
  setText(play, live ? (S.follow ? "Freeze" : "Resume") : S.playing ? "❚❚" : "▶︎");
  const action = S.playing ? "Pause" : "Play";
  if (play.getAttribute("aria-label") !== action) play.setAttribute("aria-label", action);
  setHidden($("speeds"), !!(live && S.follow));
  const band = $("selband");
  setHidden(band, !S.sel);
  if (S.sel && S.duration) {
    band.style.left = `${(100 * S.sel[0]) / S.duration}%`;
    band.style.width = `${(100 * (S.sel[1] - S.sel[0])) / S.duration}%`;
  }
  setText($("selinfo"), S.sel ? `${elapsed(S.sel[0])} – ${elapsed(S.sel[1])}` : "");
  setHidden($("selclear"), !S.sel);
}
function drawOverview() {
  const canvas = $("overview");
  const ratio = devicePixelRatio || 1;
  const width = canvas.clientWidth, height = canvas.clientHeight;
  if (!width) return;
  canvas.width = width * ratio;
  canvas.height = height * ratio;
  const ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const line = resolve("speed") || resolve("rpm");
  if (!line || !S.duration) return;
  const name = line.measure.id;
  const series = S.data[line.s];
  const max = series.v.reduce((a, b) => (b > a ? b : a), 1);
  ctx.beginPath();
  ctx.moveTo(0, canvas.height);
  series.t.forEach((t, i) => ctx.lineTo((t / S.duration) * canvas.width, canvas.height - (series.v[i] / max) * canvas.height * 0.85));
  ctx.lineTo(canvas.width, canvas.height);
  ctx.closePath();
  ctx.globalAlpha = 0.5;
  ctx.fillStyle = typeColor(name === "speed" ? "speed" : "rpm");
  ctx.fill();
}
function setSelection(a, b) {
  const low = Math.max(0, Math.min(a, b)), high = Math.min(S.duration, Math.max(a, b));
  S.sel = high - low >= 1 ? [low, high] : null;
  if (S.sel && (S.t < low || S.t > high)) S.t = low;
  if (S.tab === "stats") render();
  else { refreshCharts(false); paintTiles(); }
  paintTransport();
  writeHash();
}
function seek(t) {
  S.t = Math.min(Math.max(t, 0), S.duration);
  if (S.info && S.info.live) S.follow = S.t >= S.duration - 1;
  paintFrame(true);
}
/* Courbes du tableau de bord : redessinées dès qu'elles ont bougé d'un pixel. Moins souvent qu'avant à ×1 (rien à montrer),
   plus souvent à ×32 (elles sautaient de 30 px), dans la limite de ce que l'appareil tient. */
function chartsDue(now, force) {
  if (force) return true;
  if (now - S.lastChartPaint < S.chartGap) return false;
  const [u] = S.charts;
  if (!u) return false;
  return S.dirty || (Math.abs(S.t - S.lastChartT) * u.bbox.width) / uPlot.pxRatio / S.win >= 1;
}
function paintFrame(force) {
  const now = performance.now();
  if (S.relayout && now - S.lastLayout > 1000) {
    if (S.tab === "dashboard" || S.tab === "charts") render();
    S.relayout = false;
  }
  if (force || now - S.lastTilePaint > 200) {
    S.lastTilePaint = now;
    paintTiles();
    paintTransport();
    writeHash(true);
  }
  if (S.tab === "dashboard" && chartsDue(now, force)) {
    S.lastChartPaint = now;
    S.lastChartT = S.t;
    S.chartsJustPainted = true;
    refreshCharts(S.dirty);
    S.dirty = false;
  } else if (S.dirty && now - S.lastChartPaint > 1000) {
    S.lastChartPaint = now;
    refreshCharts(true);
    S.dirty = false;
  } else placeOverlays();
}
function tick(now) {
  const elapsedMs = now - S.lastFrame;
  S.lastFrame = now;
  if (S.chartsJustPainted) {
    // Une image qui suit un dessin et qui a pris du retard espace les suivants : le rendu reste fluide sur un appareil lent.
    S.chartsJustPainted = false;
    S.chartGap = Math.min(Math.max(elapsedMs * CHART_BUDGET, CHART_GAP_MIN), CHART_GAP_MAX);
  }
  if (S.info) {
    if (S.info.live && S.follow) {
      S.t = S.duration;
    } else if (S.playing) {
      const end = S.sel ? S.sel[1] : S.duration;
      S.t += (elapsedMs / 1000) * S.speed;
      if (S.t >= end) {
        if (S.loop) S.t = S.sel ? S.sel[0] : 0;
        else { S.t = end; S.playing = false; }
      }
    }
    if (S.playing || S.follow || S.dirty) paintFrame(false);
  }
  requestAnimationFrame(tick);
}
function togglePlay() {
  if (!S.info) return;
  if (S.info.live) {
    S.follow = !S.follow;
    S.playing = false;
    if (S.follow) S.t = S.duration;
  } else {
    if (!S.playing && S.t >= (S.sel ? S.sel[1] : S.duration) - 0.05) S.t = S.sel ? S.sel[0] : 0;
    S.playing = !S.playing;
  }
  paintTransport();
}
function writeHash(onlyTime) {
  if (!S.info) return;
  clearTimeout(S.hashTimer);
  if (onlyTime) {
    // Une écriture une fois le mouvement arrêté : le navigateur limite le nombre de replaceState et ralentit au-delà.
    if (!S.playing) S.hashTimer = setTimeout(writeHash, HASH_DELAY);
    return;
  }
  const params = new URLSearchParams({ s: S.info.id, tab: S.tab, t: S.t.toFixed(1) });
  if (S.speed !== 1) params.set("v", S.speed);
  if (S.sel) params.set("sel", `${S.sel[0].toFixed(1)},${S.sel[1].toFixed(1)}`);
  history.replaceState(null, "", `#${params}`);
}

/* ---------- direct ---------- */
function closeStream() {
  if (S.source) { S.source.close(); S.source = null; }
}
function openStream() {
  closeStream();
  const source = new EventSource(`/api/session/${encodeURIComponent(S.info.id)}/live?after=${S.rowid}`);
  source.onmessage = (event) => {
    const { rowid, samples } = JSON.parse(event.data);
    S.rowid = rowid;
    for (const [t, name, value] of samples) {
      let series = S.data[name];
      if (!series) { series = S.data[name] = { t: [], v: [] }; S.relayout = true; } // nouvelle mesure : la placer
      series.t.push(t);
      series.v.push(value);
      if (t > S.duration) S.duration = t;
    }
    if (S.follow) S.t = S.duration;
    S.dirty = true;
  };
  source.addEventListener("ended", async () => {
    closeStream();
    await refreshSessions();
    const again = S.sessions.find((s) => s.id === S.info.id);
    if (again) { S.info = again; }
    S.follow = false;
    paintTrip();
    drawOverview();
    paintTransport();
  });
  S.source = source;
}

/* ---------- trajets ---------- */
function isTrip(info) { return info.kind === "trip" || info.live; }
function plain(text) { return text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase(); }
const searchTexts = new Map(); // calculé une fois par trajet : la recherche suit la frappe, même avec des milliers de trajets
function searchText(info) {
  const key = `${info.id}:${info.samples}:${info.live}`;
  let text = searchTexts.get(key);
  if (text === undefined) {
    const words = [tripDay(info), startOf(info).toLocaleDateString("en-GB"), tripHour(info), tripFacts(info), ECO_LABEL[info.eco] || "", info.live ? "live" : "", info.kind];
    text = plain(words.join(" "));
    searchTexts.set(key, text);
  }
  return text;
}
function tripRow(info, selected, onPick) {
  const fact = (text, known) => el("span", { class: `fact ${known ? "" : "none"}`, text: known ? text : "–" });
  const mode = info.live ? el("span", { class: "live-dot", text: "● live" }) : (ECO_LABEL[info.eco] || "");
  const start = info.coolant_start === null || info.coolant_start === undefined ? "" : `coolant ${num(info.coolant_start, 0)} °C`;
  return el("button", {
    class: `trip ${isTrip(info) ? "" : "dim"}`, type: "button", "aria-current": info.id === selected ? "true" : false, "data-id": info.id,
    onclick: () => onPick(info.id),
  }, el("span", { class: "hour", text: tripHour(info) }),
  fact(`${num(info.distance_km, 1)} km`, info.kind === "trip"), fact(duration(info.duration_s), info.samples),
  fact(`${num(info.top_speed, 0)} km/h`, info.kind === "trip" && info.top_speed !== null), fact(`${num(info.l100, 1)} L/100`, info.l100 !== null),
  el("span", { class: "fact" }, mode), el("span", { class: "last", text: start }));
}
function dayHead(day, trips) {
  const distance = trips.reduce((total, t) => total + (t.distance_km || 0), 0);
  const seconds = trips.reduce((total, t) => total + (t.duration_s || 0), 0);
  const moved = trips.filter(isTrip).length;
  const facts = moved ? `${moved} trip${moved > 1 ? "s" : ""} · ${num(distance, 1)} km · ${duration(seconds)}` : `${trips.length} stationary session${trips.length > 1 ? "s" : ""}`;
  return el("div", { class: "day" }, el("b", { text: day }), el("span", { text: facts }));
}
/* Tient avec des milliers de trajets : groupés par jour, cherchables, et affichés par pages. */
function openTripPicker({ title = "Trips", exclude = null, selected = S.info && S.info.id, onPick = openSession } = {}) {
  const dialog = $("tripdialog");
  const all = S.sessions.filter((s) => s.id !== exclude);
  const state = { query: "", kind: "trips", shown: TRIPS_PAGE };
  const list = el("div", { class: "triplist" });
  const search = el("input", { class: "search", type: "search", placeholder: "Search: saturday, 7 november, 19:12, eco…", "aria-label": "Search trips", autocomplete: "off" });
  const kinds = el("div", { class: "seg", role: "group", "aria-label": "Which trips to show" });
  const pick = (id) => { dialog.close(); onPick(id); };
  const close = el("button", { class: "icon", type: "button", "aria-label": "Close", text: "×", onclick: () => dialog.close() });
  const matching = () => {
    const tokens = plain(state.query).split(/\s+/).filter(Boolean);
    return all.filter((info) => {
      if (state.kind === "trips" && !isTrip(info)) return false;
      if (!tokens.length) return true;
      const text = searchText(info);
      return tokens.every((token) => text.includes(token));
    });
  };
  const draw = () => {
    const found = matching();
    kinds.replaceChildren(
      el("button", { type: "button", class: state.kind === "trips" ? "on" : "", text: `Trips (${all.filter(isTrip).length})`, onclick: () => { state.kind = "trips"; state.shown = TRIPS_PAGE; draw(); } }),
      el("button", { type: "button", class: state.kind === "all" ? "on" : "", text: `All (${all.length})`, onclick: () => { state.kind = "all"; state.shown = TRIPS_PAGE; draw(); } }),
    );
    const nodes = [];
    let day = null;
    const shown = found.slice(0, state.shown);
    const heads = new Map();
    for (const info of found) {
      const key = tripDay(info);
      if (!heads.has(key)) heads.set(key, []);
      heads.get(key).push(info);
    }
    for (const info of shown) {
      const key = tripDay(info);
      if (key !== day) { day = key; nodes.push(dayHead(day, heads.get(key))); }
      nodes.push(tripRow(info, selected, pick));
    }
    if (!found.length) nodes.push(el("div", { class: "empty", text: state.query ? "No matching trips." : "No trips: try “All”." }));
    if (found.length > state.shown) {
      nodes.push(el("button", { class: "btn more", type: "button", text: `Show more (${found.length - state.shown} left)`, onclick: () => { state.shown += TRIPS_PAGE; draw(); } }));
    }
    list.replaceChildren(...nodes);
  };
  search.addEventListener("input", () => { state.query = search.value; state.shown = TRIPS_PAGE; draw(); });
  dialog.onkeydown = (event) => {
    if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
    const rows = [...list.querySelectorAll(".trip")];
    if (!rows.length) return;
    event.preventDefault();
    const at = rows.indexOf(document.activeElement);
    if (event.key === "ArrowDown") rows[Math.min(at + 1, rows.length - 1)].focus();
    else if (at <= 0) search.focus();
    else rows[at - 1].focus();
  };
  dialog.onclick = (event) => { if (event.target === dialog) dialog.close(); }; // clic hors du panneau
  $("tripbody").replaceChildren(
    el("div", { class: "drawer-head" }, el("div", { class: "drawer-title" }, el("h2", { text: title }), close), search, el("div", {}, kinds)),
    list,
  );
  draw();
  dialog.showModal();
  search.focus();
  const current = list.querySelector('[aria-current="true"]');
  if (current) current.scrollIntoView({ block: "center" });
}
function neighbours() {
  const trips = S.sessions.filter(isTrip);
  if (!S.info) return { older: null, newer: null };
  const started = S.info.started;
  return { older: trips.find((s) => s.started < started) || null, newer: [...trips].reverse().find((s) => s.started > started) || null };
}
function paintTrip() {
  const info = S.info;
  $("pickerlabel").textContent = info ? tripName(info) : "No trip";
  $("pickerfacts").textContent = info ? tripFacts(info) : "";
  const { older, newer } = neighbours();
  $("older").disabled = !older;
  $("newer").disabled = !newer;
  const node = $("badge");
  node.hidden = !info || (!info.live && !info.interrupted);
  if (info) {
    node.className = `badge ${info.live ? "live" : ""}`;
    node.textContent = info.live ? "● Live" : "Interrupted";
  }
  const live = S.sessions.find((s) => s.live);
  $("golive").hidden = !live || (info && info.id === live.id);
}
async function refreshSessions() {
  const meta = await api("/api/sessions");
  S.meta = meta;
  $("exportvideo").hidden = !S.meta.video; // seulement sur le NAS : le tableau de bord local ne sert qu'au direct et au rejeu
  S.measures = Object.fromEntries(meta.measures.map((m) => [m.id, m]));
  S.sessions = meta.sessions;
  // Un trajet en direct change sans arrêt : sa version n'entre pas dans la clé, sinon le cache serait vidé toutes les 3 s.
  const key = S.sessions.map((s) => `${s.id}:${s.live ? "live" : s.stamp}`).join();
  if (key !== S.sessionsKey) {
    S.sessionsKey = key;
    S.cache.clear(); // un trajet a pu être recalculé
    paintTrip();
  }
  return S.sessions.find((s) => s.live);
}
function remember(id, data) {
  S.cache.delete(id);
  S.cache.set(id, data); // en dernier : les moins récemment ouverts sortent d'abord
  if (S.cache.size > 6) S.cache.delete(S.cache.keys().next().value);
}
function sessionUrl(id) { return `/api/session/${encodeURIComponent(id)}/data`; }
/* Le trajet précédent et le suivant sont chargés en tâche de fond : les flèches ‹ › répondent sans attendre. */
function prefetchNeighbours() {
  const idle = window.requestIdleCallback || ((callback) => setTimeout(callback, 200));
  const { older, newer } = neighbours();
  for (const info of [older, newer]) {
    if (!info || info.live || S.cache.has(info.id)) continue;
    idle(() => api(sessionUrl(info.id)).then((data) => { if (!S.cache.has(info.id)) remember(info.id, data); }).catch(() => {}));
  }
}
async function loadSession(id) {
  const known = S.sessions.find((s) => s.id === id);
  const cached = known && !known.live && S.cache.get(id); // déjà chargé et figé : réouverture immédiate
  if (cached) { remember(id, cached); return cached; }
  if (known) { $("pickerlabel").textContent = tripName(known); $("pickerfacts").textContent = tripFacts(known); }
  $("view").classList.add("waiting");
  const data = await api(sessionUrl(id));
  if (!data.session.live) remember(id, data);
  return data;
}
async function openSession(id, opts = {}) {
  closeStream();
  S.playing = false;
  S.sel = null;
  const mine = ++S.openCount; // un clic plus récent l'emporte, quel que soit l'ordre d'arrivée des réponses
  let data;
  try {
    data = await loadSession(id);
  } catch (error) {
    if (mine === S.openCount) { $("view").classList.remove("waiting"); paintTrip(); }
    throw error;
  }
  if (mine !== S.openCount) return;
  $("view").classList.remove("waiting");
  S.info = data.session;
  S.data = data.signals;
  S.catalog = data.catalog;
  S.t0 = data.t0;
  S.rowid = data.last_rowid;
  S.duration = Math.max(...Object.values(S.data).map((s) => (s.t.length ? s.t[s.t.length - 1] : 0)), 0);
  S.follow = !!S.info.live;
  S.t = S.follow ? S.duration : 0;
  if (opts.t !== undefined) S.t = Math.min(opts.t, S.duration);
  if (opts.sel) S.sel = opts.sel;
  paintTrip();
  render();
  drawOverview();
  paintTransport();
  if (S.info.live) openStream();
  else prefetchNeighbours();
}

/* ---------- démarrage ---------- */
function setupSpeeds() {
  const group = $("speeds");
  for (const speed of SPEEDS) {
    const button = el("button", { text: `×${speed}`, class: speed === S.speed ? "on" : "" });
    button.addEventListener("click", () => {
      S.speed = speed;
      group.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b === button));
      writeHash();
    });
    group.append(button);
  }
}
function setupEvents() {
  $("tabs").addEventListener("click", (event) => {
    const tab = event.target.dataset.tab;
    if (tab) { S.tab = tab; render(); }
  });
  $("picker").addEventListener("click", () => openTripPicker());
  $("older").addEventListener("click", () => { const { older } = neighbours(); if (older) openSession(older.id); });
  $("newer").addEventListener("click", () => { const { newer } = neighbours(); if (newer) openSession(newer.id); });
  $("golive").addEventListener("click", () => {
    const live = S.sessions.find((s) => s.live);
    if (live) { S.tab = "dashboard"; openSession(live.id); }
  });
  $("play").addEventListener("click", togglePlay);
  $("loop").addEventListener("change", (event) => { S.loop = event.target.checked; });
  $("scrub").addEventListener("input", (event) => seek(Number(event.target.value)));
  $("selclear").addEventListener("click", () => {
    S.sel = null;
    if (S.tab === "stats") render();
    else refreshCharts(false);
    paintTransport();
    writeHash();
  });
  addEventListener("keydown", (event) => {
    if (document.querySelector("dialog[open]")) return;
    if (["SELECT", "INPUT", "TEXTAREA"].includes(event.target.tagName) && event.target.id !== "scrub") return;
    if (event.key === " ") { event.preventDefault(); togglePlay(); }
    else if (event.key === "/") { event.preventDefault(); openTripPicker(); }
    else if (event.key === "ArrowRight") { event.preventDefault(); seek(S.t + 5); }
    else if (event.key === "ArrowLeft") { event.preventDefault(); seek(S.t - 5); }
  });
  let resizeTimer;
  // Sur téléphone, la barre d'adresse change la hauteur à chaque défilement : seule l'échelle compte.
  const layoutShape = () => `${uiScale()}|${innerWidth > 640 ? innerHeight : 0}`;
  let shape = layoutShape();
  new ResizeObserver(fitFooter).observe($("transport"));
  addEventListener("resize", () => {
    cachedScale = 0;
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      drawOverview();
      if (layoutShape() !== shape) {
        shape = layoutShape();
        if (S.info) render();
      }
    }, 120);
  });
}
function readHash() {
  const params = new URLSearchParams(location.hash.slice(1));
  const sel = params.get("sel");
  return {
    s: params.get("s"),
    tab: params.get("tab"),
    t: params.has("t") ? Number(params.get("t")) : undefined,
    v: params.has("v") ? Number(params.get("v")) : undefined,
    sel: sel ? sel.split(",").map(Number) : undefined,
    play: params.get("play") === "1",
  };
}
async function start() {
  setupEvents();
  const hash = readHash();
  if (TABS.includes(hash.tab)) S.tab = hash.tab;
  if (SPEEDS.includes(hash.v)) S.speed = hash.v;
  setupSpeeds();
  const live = await refreshSessions();
  const known = hash.s && S.sessions.find((s) => s.id === hash.s);
  const first = S.sessions.find(isTrip) || S.sessions.find((s) => s.samples);
  const target = known ? hash.s : live ? live.id : first ? first.id : null;
  if (target) await openSession(target, known ? { t: hash.t, sel: hash.sel } : {});
  else render();
  if (hash.play && S.info && !S.info.live) { S.playing = true; paintTransport(); }
  S.lastFrame = performance.now();
  requestAnimationFrame(tick);
  const poll = () => { if (!document.hidden) refreshSessions().catch(() => {}); }; // onglet en arrière-plan : rien à tenir à jour
  setInterval(poll, 3000);
  document.addEventListener("visibilitychange", poll);
  document.body.dataset.ready = "1";
}
window.addEventListener("error", (event) => {
  if (String(event.message).startsWith("ResizeObserver loop")) return; // avis du navigateur, pas une erreur du code
  const box = el("div", { class: "note", id: "fatal", text: `Interface error: ${event.message}` });
  $("view").prepend(box);
});
start().catch((error) => {
  $("view").replaceChildren(el("div", { class: "note", id: "fatal", text: `Could not start: ${error.message}` }));
});
