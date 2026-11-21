/* Diagnostics (link icon): the link with the car, and all raw signals with their original units. */
"use strict";

function statusTag(name) {
  const status = statusOf(name);
  return status ? el("span", { class: "tag", text: STATUS_LABEL[status] || status }) : null;
}
function tableCard(title, heads, rows, leftCols) {
  return el("section", { class: "card panel" }, el("h4", { text: title }),
    el("div", { class: "tablewrap" }, el("table", {},
      el("thead", {}, el("tr", {}, ...heads.map((label, i) => el("th", { text: label, scope: "col", class: leftCols.includes(i) ? "left" : "" })))),
      el("tbody", {}, ...rows))));
}
async function renderQuality(view) {
  const id = S.info.id;
  const data = await api(`/api/session/${encodeURIComponent(id)}/events`);
  if (S.page !== "diag" || S.scope === "all" || !S.info || S.info.id !== id) return;
  const info = S.info;
  const c = data.counts;
  const defs = kpi("board", info.defs_version, "definitions", info.stale_defs ? `Current definitions: ${S.meta.defs_version}` : "Up to date");
  defs.classList.add("text");
  const page = el("div", { class: "diag" },
    el("div", { class: "kpis" },
      kpi("stat", num(info.samples, 0), "samples", `${num(data.signals.length, 0)} signals`),
      kpi("link", num(c.miss || 0, 0), "missed", "Requests with no answer from the ECU"),
      kpi("x", num((c.refused || 0) + (c.negative_response || 0), 0), "refused", "Negative responses"),
      kpi("warn", num(c.error_frame || 0, 0), "error frames", "Error frames on the bus"),
      defs));
  if (info.stale_defs && info.samples) {
    page.append(el("div", { class: "card note" }, "Decoded with older definitions. To recompute:",
      el("pre", { text: info.raw_path ? `logger/.venv/bin/dcipher redecode --overwrite "${info.raw_path}"` : "raw log not found" })));
  }
  page.append(tableCard("Raw signals and achieved rate", ["Signal", "Unit", "Source", "Samples", "Rate", "Missed"],
    data.signals.map((s) => el("tr", {}, el("td", {}, s.label, statusTag(s.name)), el("td", { class: "left muted", text: s.unit || "" }), el("td", { class: "left muted", text: s.source || "" }),
      el("td", { text: num(s.samples, 0) }), el("td", { text: s.rate === null ? "–" : `${num(s.rate, 2)} /s` }), el("td", { text: num(s.misses, 0) }))),
    [1, 2]));
  page.append(tableCard(`Events (latest ${num(data.events.length, 0)})`, ["Time", "Type", "Detail"],
    data.events.map((event) => el("tr", {}, el("td", { text: elapsed(event.t) }), el("td", { class: "left", text: event.kind }), el("td", { class: "left wrap", text: event.detail || "" }))),
    [1, 2]));
  view.replaceChildren(page);
  afterRender();
}
