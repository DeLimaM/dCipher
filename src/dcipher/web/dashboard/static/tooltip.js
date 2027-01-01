/* Help on hover. Any element carrying data-tip shows that text in #tip, on hover after TIP_DELAY or on keyboard focus: help
   stays out of the page until it is looked for. From one bubble to the next (the bars of a chart), no wait. */

import { $ } from "./dom.js";

const TIP_DELAY = 300; // ms of hover before showing help: simply moving the mouse over does not show it

const hoverTip = { owner: null, pending: null, timer: 0, closed: -Infinity };
function tipOwner(node) { return node && node.closest ? node.closest("[data-tip]") : null; }
function showHoverTip(owner) {
  const tip = $("tip");
  if (!owner.dataset.tip) return;
  // A modal dialog goes above everything: the bubble must go inside it to stay visible.
  const host = owner.closest("dialog[open]") || document.body;
  if (tip.parentNode !== host) host.append(tip);
  tip.replaceChildren(owner.dataset.tip);
  tip.hidden = false;
  hoverTip.owner = owner;
  // Below the element, centred, above if there is no room; never outside the window.
  const margin = 8;
  const box = owner.getBoundingClientRect(), size = tip.getBoundingClientRect();
  const left = Math.min(Math.max(box.left + (box.width - size.width) / 2, margin), innerWidth - size.width - margin);
  const below = box.bottom + margin;
  const top = below + size.height <= innerHeight - margin ? below : Math.max(box.top - margin - size.height, margin);
  tip.style.left = `${left}px`;
  tip.style.top = `${top}px`;
}
export function hideHoverTip() {
  clearTimeout(hoverTip.timer);
  hoverTip.pending = null;
  if (!hoverTip.owner) return;
  hoverTip.owner = null;
  hoverTip.closed = performance.now();
  const tip = $("tip");
  tip.hidden = true;
  if (tip.parentNode !== document.body) document.body.append(tip);
}
export function setupTooltips() {
  // Pointer events rather than mouse events: a tap on a touch screen also sends mouseover, which would leave a bubble
  // behind. Only a mouse or a pen shows the help on hover.
  document.addEventListener("pointerover", (event) => {
    if (event.pointerType === "touch") return;
    const owner = tipOwner(event.target);
    if (!owner || owner === hoverTip.owner || owner === hoverTip.pending) return;
    hideHoverTip();
    hoverTip.pending = owner;
    const wait = performance.now() - hoverTip.closed < TIP_DELAY ? 0 : TIP_DELAY;
    hoverTip.timer = setTimeout(() => {
      hoverTip.pending = null;
      if (owner.isConnected) showHoverTip(owner);
    }, wait);
  });
  document.addEventListener("pointerout", (event) => {
    const owner = tipOwner(event.target);
    if (!owner || owner.contains(event.relatedTarget)) return;
    if (owner === hoverTip.owner || owner === hoverTip.pending) hideHoverTip();
  });
  document.addEventListener("focusin", (event) => {
    const owner = tipOwner(event.target);
    if (owner && owner.matches(":focus-visible")) { hideHoverTip(); showHoverTip(owner); }
  });
  document.addEventListener("focusout", (event) => { if (tipOwner(event.target) === hoverTip.owner) hideHoverTip(); });
  // The bubble has a fixed position: it would not follow scrolling. A click closes it too (touch screen).
  addEventListener("scroll", hideHoverTip, { passive: true, capture: true });
  document.addEventListener("pointerdown", hideHoverTip);
  document.addEventListener("close", hideHoverTip, true); // closing a dialog (Escape included)
}
