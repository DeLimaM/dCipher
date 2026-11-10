/* L'onglet Stats. */
"use strict";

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
  const card = el("section", { class: "card" }, el("div", { class: "panel-head" }, typeDot(h.type), el("h3", { text: h.title }), el("span", { class: "unit", text: h.unit }),
    h.note ? el("span", { class: "unit", text: `· ${h.note}` }) : null));
  const max = Math.max(...h.bands.map((b) => b.seconds), 1);
  if (!h.bands.some((b) => b.seconds)) { card.append(el("p", { class: "muted", text: h.note ? "No data." : "No data in this section." })); return card; }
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
    el("p", { class: "muted", text: `Time spent: ${heat.x_label} × ${heat.y_label}.${heat.note ? ` ${heat.note}` : ""}` }));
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
