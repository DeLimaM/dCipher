/* État de la carte d'enregistrement. Présent sur le NAS seulement : ailleurs, /api/board répond 404 et le bouton reste caché.
   Le résumé vient du serveur (boardstatus.py) : rien n'est décidé ici. */
"use strict";

const BOARD_POLL_MS = 10000;
let boardSummary = null;

function renderBoardDialog() {
  const facts = el("dl", { class: "board-facts" });
  for (const fact of boardSummary.facts) {
    facts.append(el("dt", { text: fact.label }), el("dd", { text: fact.value, class: fact.alert ? "alert" : undefined }));
  }
  $("boardbody").replaceChildren(
    el("div", { class: "board-head" }, el("span", { class: `board-dot ${boardSummary.state}` }), el("h2", { text: boardSummary.label })),
    boardSummary.facts.length ? facts : el("p", { class: "muted", text: "The board has not sent anything yet." }),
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
