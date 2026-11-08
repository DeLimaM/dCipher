/* Les graphiques (uPlot), la barre de lecture, l'onglet Charts. */
"use strict";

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
/* ---------- courbes ---------- */
function renderCurves(view) {
  view.append(el("div", { class: "hint", text: "Drag across a chart to select a section: stats, playback and video then use only that section." }));
  const host = el("div", { class: "grid2" });
  view.append(host);
  for (const panel of S.meta.panels) makePanel(panel, host, 160);
}
