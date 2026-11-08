/* L'onglet Dashboard : tuiles, états, courbes principales. */
"use strict";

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
