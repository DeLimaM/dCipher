/* L'onglet Compare. */
"use strict";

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
