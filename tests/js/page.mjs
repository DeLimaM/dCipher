/* What the tests of the page share: a document just large enough to build elements and read them back, without layout.
   Importing this file puts it in place; the modules of the page are imported after it. */

const PAGE = new URL("../../src/dcipher/web/dashboard/static/", import.meta.url);

/* An element: its attributes, its children, its listeners. */
export class Element {
  constructor(tag) {
    Object.assign(this, { tag, className: "", textContent: "", value: "", style: {}, attributes: {}, children: [], listeners: {} });
  }
  get classList() {
    const toggle = (name, on) => { this.className = [...this.className.split(" ").filter((c) => c && c !== name), ...(on ? [name] : [])].join(" "); };
    return { toggle, add: (name) => toggle(name, true), remove: (name) => toggle(name, false) };
  }
  get dataset() {
    const attribute = (key) => `data-${key.replace(/[A-Z]/g, (letter) => `-${letter.toLowerCase()}`)}`;
    return new Proxy({}, {
      get: (_, key) => this.attributes[attribute(key)],
      set: (_, key, value) => { this.attributes[attribute(key)] = String(value); return true; },
    });
  }
  get firstChild() { return this.children[0]; }
  get content() { return { firstChild: new Element("svg") }; }
  set innerHTML(_) { /* the drawings are not read */ }
  setAttribute(key, value) { this.attributes[key] = value; if (key === "value") this.value = value; }
  getAttribute(key) { return this.attributes[key]; }
  toggleAttribute(key, on) { if (on) this.attributes[key] = ""; else delete this.attributes[key]; }
  addEventListener(type, listener) { this.listeners[type] = listener; }
  append(...nodes) { this.children.push(...nodes); }
  prepend(...nodes) { this.children.unshift(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  cloneNode() { return new Element(this.tag); }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  get descendants() { return this.children.flatMap((child) => (child instanceof Element ? [child, ...child.descendants] : [])); }
  /* Every descendant with this tag. */
  tagged(tag) { return this.descendants.filter((node) => node.tag === tag); }
  /* Every descendant of this class. */
  classed(name) { return this.descendants.filter((node) => node.className.split(" ").includes(name)); }
  text() { return this.textContent + this.children.map((child) => (child instanceof Element ? child.text() : String(child))).join(""); }
}

const named = new Map();
/* The element of the page with this id, made on the first request. */
export function byId(id) {
  if (!named.has(id)) named.set(id, new Element("div"));
  return named.get(id);
}

/* Gives an element its size, as the browser does after the layout. */
export function resize(target, width, height) {
  observers.forEach((notify) => notify([{ target, contentRect: { width, height } }]));
}
const observers = [];

const addEventListener = () => {};
Object.assign(globalThis, {
  document: {
    addEventListener, getElementById: byId, createElement: (tag) => new Element(tag), querySelectorAll: () => [],
    body: new Element("body"), documentElement: new Element("html"),
  },
  addEventListener,
  window: globalThis,
  location: { hash: "" },
  history: { replaceState() {} },
  devicePixelRatio: 1,
  ResizeObserver: class {
    constructor(notify) { observers.push(notify); }
    observe() {}
  },
  requestIdleCallback: () => 0, // nothing is loaded ahead
});

/* A module of the page. */
export const load = (name) => import(new URL(`${name}.js`, PAGE).href);
export const { S } = await load("state");

/* The requests of the page, answered by `answers`: a path and what it gives. Any other fails. */
export function serve(answers) {
  const asked = [];
  globalThis.fetch = async (path) => {
    asked.push(path);
    if (!(path in answers)) throw new Error(`no answer for ${path}`);
    return { ok: true, json: async () => structuredClone(answers[path]) };
  };
  return asked;
}
