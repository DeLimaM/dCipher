/* Diagnostics (link icon): the link with the car, and all raw signals with their original units, sortable and filtered. */
"use strict";

/* Signals table: sorted by a clicked column, filtered by the search field; both kept from one trip to the next. */
const SIGNAL_COLUMNS = [
  { key: "label", head: "Signal", text: true }, { key: "unit", head: "Unit", text: true }, { key: "source", head: "Source", text: true },
  { key: "samples", head: "Samples" }, { key: "rate", head: "Rate" }, { key: "misses", head: "Missed" },
];
const signalView = { query: "", key: "", dir: 1 };

function rowStatus(signal) { return statusOf(signal.name) || signal.status || ""; }
function statusTag(signal) {
  const status = rowStatus(signal);
  return status ? el("span", { class: "tag", text: STATUS_LABEL[status] || status }) : null;
}
/* Every word of the query must appear in the label, name, unit, source or status. */
function filterSignals(signals, query) {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return signals;
  return signals.filter((s) => {
    const status = rowStatus(s);
    const text = [s.label, s.name, s.unit, s.source, status, STATUS_LABEL[status]].filter(Boolean).join(" ").toLowerCase();
    return words.every((word) => text.includes(word));
  });
}
/* Missing values (no unit, no rate) go last in both directions; ties keep the order received. */
function sortSignals(signals, key, dir) {
  const column = SIGNAL_COLUMNS.find((c) => c.key === key);
  if (!column) return signals;
  const missing = (v) => v === null || v === undefined || v === "";
  return [...signals].sort((a, b) => {
    const x = a[key], y = b[key];
    if (missing(x) || missing(y)) return missing(x) - missing(y);
    return dir * (column.text ? String(x).localeCompare(String(y), "en", { numeric: true, sensitivity: "base" }) : x - y);
  });
}
function signalRow(s) {
  return el("tr", {}, el("td", {}, s.label, statusTag(s)), el("td", { class: "left muted", text: s.unit || "" }), el("td", { class: "left muted", text: s.source || "" }),
    el("td", { text: num(s.samples, 0) }), el("td", { text: s.rate === null ? "–" : `${num(s.rate, 2)} /s` }), el("td", { text: num(s.misses, 0) }));
}
function signalsCard(signals) {
  const body = el("tbody");
  const count = el("span", { class: "count num" });
  const search = el("input", { type: "search", class: "filter", placeholder: "Filter", "aria-label": "Filter signals", value: signalView.query,
    "data-tip": "Words to find in the name, unit, source or status · Esc: clear" });
  const heads = SIGNAL_COLUMNS.map((column, i) => {
    const mark = el("span", { class: "sortmark", "aria-hidden": "true" });
    const button = el("button", { type: "button", onclick: () => sortBy(column) }, column.head, mark);
    return { column, mark, th: el("th", { scope: "col", class: i === 1 || i === 2 ? "left" : "" }, button) };
  });
  function paint() {
    const rows = sortSignals(filterSignals(signals, signalView.query), signalView.key, signalView.dir);
    body.replaceChildren(...(rows.length ? rows.map(signalRow) : [el("tr", {}, el("td", { colspan: SIGNAL_COLUMNS.length, class: "left muted", text: "No signal matches" }))]));
    count.textContent = rows.length === signals.length ? num(signals.length, 0) : `${num(rows.length, 0)} of ${num(signals.length, 0)}`;
    for (const { column, mark, th } of heads) {
      const on = column.key === signalView.key;
      th.setAttribute("aria-sort", on ? (signalView.dir > 0 ? "ascending" : "descending") : "none");
      mark.textContent = on ? (signalView.dir > 0 ? "▲" : "▼") : "";
    }
  }
  /* First click: names A to Z, figures largest first; the next one reverses. */
  function sortBy(column) {
    if (signalView.key === column.key) signalView.dir = -signalView.dir;
    else Object.assign(signalView, { key: column.key, dir: column.text ? 1 : -1 });
    paint();
  }
  search.addEventListener("input", () => { signalView.query = search.value; paint(); });
  search.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !search.value) return;
    event.stopPropagation();
    search.value = signalView.query = "";
    paint();
  });
  paint();
  return el("section", { class: "card panel" }, el("h4", {}, "Raw signals and achieved rate", count, search),
    el("div", { class: "tablewrap" }, el("table", { class: "sortable" }, el("thead", {}, el("tr", {}, ...heads.map((h) => h.th))), body)));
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
  if (info.silenced && info.silenced.length) {
    const what = { paused: "paused by the board", dropped: "removed by the board", unsent: "not sent by the board" };
    page.append(tableCard(`Polling that worked, then went silent (${num(info.silenced.length, 0)})`, ["Signal", "Request", "What", "Silent from", "Until"],
      info.silenced.map((s) => el("tr", {}, el("td", { class: "left", text: s.kind === "unsent" ? "every request" : s.signal || "–" }),
        el("td", { class: "left", text: s.request || "" }), el("td", { class: "left", text: what[s.kind] }),
        el("td", { text: elapsed(s.from) }), el("td", { text: s.to === null ? "end of trip" : elapsed(s.to) }))),
      [0, 1, 2]));
  }
  page.append(signalsCard(data.signals));
  page.append(tableCard(`Events (latest ${num(data.events.length, 0)})`, ["Time", "Type", "Detail"],
    data.events.map((event) => el("tr", {}, el("td", { text: elapsed(event.t) }), el("td", { class: "left", text: event.kind }), el("td", { class: "left wrap", text: event.detail || "" }))),
    [1, 2]));
  view.replaceChildren(page);
  afterRender();
}
