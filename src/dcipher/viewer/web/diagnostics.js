/* L'onglet Diagnostics : tous les signaux bruts, avec leurs unités d'origine. */
"use strict";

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
