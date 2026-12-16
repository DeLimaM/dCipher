/* Recording board status. Present on the NAS only: elsewhere, /api/board answers 404 and the button stays hidden.
   The summary comes from the server (board_presenter.py): nothing is decided here. */
"use strict";

const BOARD_POLL_MS = 10000;
let boardSummary = null;

/* One section per group of facts, in the order the server gives them: name, then value, then the tip under them
   (shown as text: a phone has no hover). */
function boardSections() {
  const sections = new Map();
  for (const fact of boardSummary.facts) {
    if (!sections.has(fact.group)) sections.set(fact.group, el("dl", { class: "board-facts" }));
    sections.get(fact.group).append(
      el("dt", { text: fact.label }),
      el("dd", { text: factText(fact), ...(fact.alert ? { class: "alert" } : {}) }),
      ...(fact.tip ? [el("dd", { class: "board-note", text: fact.tip })] : []));
  }
  return el("div", { class: "board-sections" },
    ...[...sections].map(([group, facts]) => el("section", {}, el("h3", { text: group }), facts)));
}
function renderBoardDialog() {
  $("boardbody").replaceChildren(
    el("div", { class: "board-head" }, el("span", { class: `board-dot ${boardSummary.state}` }), el("h2", { text: boardSummary.label })),
    boardSummary.facts.length ? boardSections() : el("p", { class: "muted", text: "The board has not sent anything yet." }),
    el("div", { class: "board-actions" }, el("button", { type: "button", text: "Close", onclick: () => $("boarddialog").close() })),
  );
}

async function refreshBoard() {
  try {
    boardSummary = await api("/api/board");
  } catch (error) {
    if (String(error.message).endsWith(": 404")) clearInterval(boardTimer);
    return;
  }
  $("boarddot").className = `board-dot ${boardSummary.state}`;
  const button = $("board");
  button.dataset.tip = `Recording board · ${boardSummary.label}${boardSummary.age ? ` · ${boardSummary.age}` : ""}`;
  button.setAttribute("aria-label", button.dataset.tip);
  button.hidden = false;
  if ($("boarddialog").open) renderBoardDialog();
}

$("board").addEventListener("click", () => {
  renderBoardDialog();
  $("boarddialog").showModal();
});
const boardTimer = setInterval(refreshBoard, BOARD_POLL_MS);
refreshBoard();
