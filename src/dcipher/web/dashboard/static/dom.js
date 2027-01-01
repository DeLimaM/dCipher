/* Elements of the page, and the requests to the server. */

/** An element of index.html.
 * @type {(id: string) => HTMLElement} */
export const $ = (id) => /** @type {HTMLElement} */ (document.getElementById(id));
/** @type {(id: string) => HTMLDialogElement} */
export const dialogOf = (id) => /** @type {HTMLDialogElement} */ ($(id));

/* Writing the same value still costs a style recalculation: these functions only write what changes. */
export function setText(node, text) { if (node.textContent !== text) node.textContent = text; }
export function setHidden(node, hidden) { if (node.hidden !== hidden) node.hidden = hidden; }
export function setPressed(node, on) { const v = String(!!on); if (node.getAttribute("aria-pressed") !== v) node.setAttribute("aria-pressed", v); }
export function setStyle(node, name, value) { if (node.style[name] !== value) node.style[name] = value; }

/** A new element. Text always inserted with textContent: labels come from files.
 * @param {string} tag
 * @param {Record<string, any>} attrs `text`, `class`, `on<event>`, or an attribute, left out when null, undefined or false
 * @param {any[]} children nodes or texts, left out the same way
 * @returns {any} */
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "text") node.textContent = value;
    else if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value !== undefined && value !== null && value !== false) node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children) if (child !== null && child !== undefined && child !== false) node.append(child);
  return node;
}

/** The nodes that match, in page order.
 * @type {(selector: string, within?: ParentNode) => HTMLElement[]} */
export const all = (selector, within = document) => [...within.querySelectorAll(selector)].map((node) => /** @type {HTMLElement} */ (node));

export async function api(url) {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url} : ${response.status}`);
  return response.json();
}
