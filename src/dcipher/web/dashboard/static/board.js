/* Recording board status. Present on the NAS only: elsewhere, /api/board answers 404 and the button stays hidden.
   The summary comes from the server (board_page.py): nothing is decided here. */

import { $, api, dialogOf, el } from "./dom.js";
import { dialogHead } from "./icons.js";
import { factText } from "./formats.js";

const BOARD_POLL_MS = 10000;
/** @type {{ state: string, label: string, age?: string, facts: any[] }} */
let boardSummary;
/** @type {ReturnType<typeof setInterval>} */
let boardTimer;
const BOARD_FIRST = ["Last contact", "Next wake-up", "Version"]; // in large at the top
/* "in 6 h (at 07:10)": the value in large, what is in brackets under it. */
function boardHead(fact) {
  const [, main, detail] = /^(.*?)(?: \((.*)\))?$/.exec(factText(fact)) || [];
  return el("div", { "data-tip": fact.tip || null }, el("small", { text: fact.label }), el("b", { class: fact.alert ? "alert" : "", text: main }), detail ? el("small", { text: detail }) : null);
}
/* One section per group of facts, in the order the server gives them: name, then value, then the tip under them
   (shown as text: a phone has no hover). */
function boardSections(facts) {
  const sections = new Map();
  for (const fact of facts) {
    if (!sections.has(fact.group)) sections.set(fact.group, []);
    sections.get(fact.group).push(
      el("div", {}, el("dt", { text: fact.label }), el("dd", { class: fact.alert ? "alert" : "", text: factText(fact) })),
      ...(fact.tip ? [el("div", { class: "note" }, el("dd", { text: fact.tip }))] : []));
  }
  return el("div", { class: "board-sections" },
    ...[...sections].map(([group, rows]) => el("section", {}, el("h3", { text: group }), el("dl", { class: "rows" }, ...rows))));
}
export function renderBoardDialog({ facts, label, state }) {
  const first = BOARD_FIRST.map((name) => facts.find((fact) => fact.label === name)).filter(Boolean);
  const head = dialogHead(label, dialogOf("boarddialog"));
  head.prepend(el("span", { class: `board-dot ${state}` }));
  $("boardbody").replaceChildren(head, ...(facts.length
    ? [el("div", { class: "board-first" }, ...first.map(boardHead)), boardSections(facts.filter((fact) => !first.includes(fact)))]
    : [el("p", { class: "sub", text: "The board has not sent anything yet" })]));
}
async function refreshBoard() {
  try {
    boardSummary = await api("/api/board");
  } catch (error) {
    if (String(error).endsWith(": 404")) clearInterval(boardTimer);
    return;
  }
  $("boarddot").className = `board-dot ${boardSummary.state}`;
  const button = $("board");
  button.dataset.tip = `${boardSummary.label}${boardSummary.age ? `, ${boardSummary.age}` : ""}`;
  button.setAttribute("aria-label", button.dataset.tip);
  button.hidden = false;
  if (dialogOf("boarddialog").open) renderBoardDialog(boardSummary);
}
export function startBoard() {
  $("board").addEventListener("click", () => {
    renderBoardDialog(boardSummary);
    dialogOf("boarddialog").showModal();
  });
  boardTimer = setInterval(refreshBoard, BOARD_POLL_MS);
  refreshBoard();
}
