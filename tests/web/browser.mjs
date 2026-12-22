/* A very small stand-in for a browser: enough for the panel's pages to run in Node.js, so that a page which stops with an error
 * is found without a real browser. It lays nothing out (every element has the size of the window) and paints nothing, but it
 * looks at what it is given: a NaN in a coordinate, a style or a text is noted in `faults`, where a browser says nothing.
 *
 * install({html, css, base, width, height, posts}) puts the names a page expects into globalThis and returns
 * {faults, calls, settle(), window}. */

export const faults = [];
export const note = (text) => { if (faults.length < 200 && !faults.includes(text)) faults.push(text); };
const WRONG = /\bNaN\b|\bundefined\b|\[object |\bInfinity\b/;
const where = (n) => { const out = []; for (; n && n.tagName; n = n.parentNode) out.push(n.tagName.toLowerCase() + (n.id ? '#' + n.id : '') + (n.className ? '.' + String(n.className).split(' ').join('.') : '')); return out.reverse().slice(-4).join(' > '); };

/* ------------------------------------------------------------ selectors */

const PIECE = /\*|[a-zA-Z][\w-]*|#[\w-]+|\.[\w-]+|\[\s*([\w-]+)\s*(?:([~^$*|]?=)\s*("[^"]*"|'[^']*'|[^\]\s]+)\s*)?\]|::?[\w-]+(?:\(((?:[^()]|\([^()]*\))*)\))?/y;
const parsed = new Map();

function compound(text, from) {
  const tests = [];
  let at = from;
  for (;;) {
    PIECE.lastIndex = at;
    const m = PIECE.exec(text);
    if (!m) break;
    at = PIECE.lastIndex;
    const s = m[0];
    if (s === '*') tests.push(() => true);
    else if (s[0] === '#') tests.push((e) => e.id === s.slice(1));
    else if (s[0] === '.') tests.push((e) => e.classList.contains(s.slice(1)));
    else if (s[0] === '[') {
      const name = m[1], how = m[2], want = m[3] === undefined ? null : m[3].replace(/^["']|["']$/g, '');
      tests.push((e) => {
        const v = e.getAttribute(name);
        if (v === null || want === null) return v !== null;
        return how === '=' ? v === want : how === '^=' ? v.startsWith(want) : how === '$=' ? v.endsWith(want) : how === '*=' ? v.includes(want) : v.split(/\s+/).includes(want);
      });
    } else if (s[0] === ':') {
      const name = s.replace(/^::?/, '').replace(/\(.*$/s, '');
      if (name === 'not') { const inner = parse(m[4]); tests.push((e) => !inner(e)); }
      else if (name === 'is' || name === 'where') { const inner = parse(m[4]); tests.push(inner); }
      else if (name === 'focus' || name === 'focus-visible') tests.push((e) => globalThis.document.activeElement === e);
      else if (name === 'disabled') tests.push((e) => e.hasAttribute('disabled'));
      else if (name === 'first-child') tests.push((e) => e.parentNode && e.parentNode.children[0] === e);
      else if (name === 'last-child') tests.push((e) => e.parentNode && e.parentNode.children[e.parentNode.children.length - 1] === e);
      else tests.push(() => false);
    } else tests.push((e) => e.tagName.toLowerCase() === s.toLowerCase());
  }
  if (at === from) throw new Error('selector not understood: ' + text);
  return [(e) => tests.every((t) => t(e)), at];
}

function parse(text) {
  let f = parsed.get(text);
  if (f) return f;
  const lists = [];
  for (const one of split(text)) {
    const steps = [];
    let at = 0, how = ' ';
    while (at < one.length) {
      const gap = /^\s*([>+~]?)\s*/.exec(one.slice(at));
      if (steps.length) how = gap[1] || ' ';
      at += gap[0].length;
      const [test, next] = compound(one, at);
      steps.push([how, test]);
      at = next;
    }
    lists.push((e) => fits(e, steps, steps.length - 1));
  }
  f = (e) => lists.some((g) => g(e));
  parsed.set(text, f);
  return f;
}
function split(text) {
  const out = [];
  let depth = 0, from = 0;
  for (let i = 0; i <= text.length; i++) {
    const c = text[i];
    if (c === '(' || c === '[') depth++;
    else if (c === ')' || c === ']') depth--;
    else if (i === text.length || (c === ',' && !depth)) { out.push(text.slice(from, i).trim()); from = i + 1; }
  }
  return out;
}
function fits(e, steps, i) {
  if (!steps[i][1](e)) return false;
  if (!i) return true;
  const how = steps[i][0];
  if (how === '>') return !!e.parentElement && fits(e.parentElement, steps, i - 1);
  if (how === '+' || how === '~') {
    for (let s = e.previousElementSibling; s; s = how === '~' ? s.previousElementSibling : null) if (fits(s, steps, i - 1)) return true;
    return false;
  }
  for (let p = e.parentElement; p; p = p.parentElement) if (fits(p, steps, i - 1)) return true;
  return false;
}

/* ---------------------------------------------------------------- events */

class Target {
  constructor() { this.__on = new Map(); }
  addEventListener(type, f, o) { if (!this.__on.has(type)) this.__on.set(type, []); this.__on.get(type).push([f, o]); }
  removeEventListener(type, f) { const l = this.__on.get(type); if (l) this.__on.set(type, l.filter((x) => x[0] !== f)); }
  __run(ev) {
    ev.currentTarget = this;
    for (const [f, o] of [...(this.__on.get(ev.type) || [])]) {
      if (o && o.once) this.removeEventListener(ev.type, f);
      if (typeof f === 'function') f.call(this, ev); else f.handleEvent(ev);
      if (ev.__now) return;
    }
    const own = this['on' + ev.type];
    if (typeof own === 'function') own.call(this, ev);
  }
  dispatchEvent(ev) {
    ev.target = this;
    const path = [];
    for (let n = this; n; n = n.parentNode || (n === globalThis.document ? globalThis.window.__target : null)) path.push(n);
    for (const n of ev.bubbles ? path : [this]) { n.__run(ev); if (ev.__stop) break; }
    return !ev.defaultPrevented;
  }
}
class Event {
  constructor(type, init = {}) { Object.assign(this, { type, bubbles: false, defaultPrevented: false, timeStamp: performance.now(), clientX: 0, clientY: 0, offsetX: 0, offsetY: 0, button: 0, buttons: 0, detail: 0, pointerId: 1, pointerType: 'mouse', key: '', code: '', altKey: false, ctrlKey: false, metaKey: false, shiftKey: false, deltaX: 0, deltaY: 0, deltaMode: 0 }, init); }
  preventDefault() { this.defaultPrevented = true; }
  stopPropagation() { this.__stop = true; }
  stopImmediatePropagation() { this.__stop = this.__now = true; }
  composedPath() { const out = []; for (let n = this.target; n; n = n.parentNode) out.push(n); return out; }
}

/* ----------------------------------------------------------------- nodes */

class Node extends Target {
  constructor() { super(); this.parentNode = null; this.childNodes = []; }
  get firstChild() { return this.childNodes[0] || null; }
  get lastChild() { return this.childNodes[this.childNodes.length - 1] || null; }
  get nextSibling() { const l = this.parentNode ? this.parentNode.childNodes : [], i = l.indexOf(this); return l[i + 1] || null; }
  get previousSibling() { const l = this.parentNode ? this.parentNode.childNodes : [], i = l.indexOf(this); return i > 0 ? l[i - 1] : null; }
  get parentElement() { return this.parentNode && this.parentNode.nodeType === 1 ? this.parentNode : null; }
  get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n === globalThis.document; }
  get ownerDocument() { return globalThis.document; }
  contains(o) { for (; o; o = o.parentNode) if (o === this) return true; return false; }
  appendChild(n) { return this.insertBefore(n, null); }
  insertBefore(n, before) {
    if (!(n instanceof Node)) throw new TypeError('not a node: ' + n);
    if (n.nodeType === 11) { for (const k of [...n.childNodes]) this.insertBefore(k, before); return n; }
    if (n.contains(this)) throw new Error('a node cannot go into itself');
    if (n.parentNode) n.parentNode.removeChild(n);
    const i = before ? this.childNodes.indexOf(before) : this.childNodes.length;
    if (i < 0) throw new Error('the node to insert before is not a child');
    this.childNodes.splice(i, 0, n);
    n.parentNode = this;
    return n;
  }
  removeChild(n) {
    const i = this.childNodes.indexOf(n);
    if (i < 0) throw new Error('the node to remove is not a child');
    this.childNodes.splice(i, 1);
    n.parentNode = null;
    if (globalThis.document.activeElement && n.contains(globalThis.document.activeElement)) globalThis.document.activeElement = globalThis.document.body;
    return n;
  }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  __nodes(list) { return list.map((n) => n instanceof Node ? n : globalThis.document.createTextNode(String(n))); }
  append(...list) { for (const n of this.__nodes(list)) this.appendChild(n); }
  prepend(...list) { const first = this.firstChild; for (const n of this.__nodes(list)) this.insertBefore(n, first); }
  before(...list) { for (const n of this.__nodes(list)) this.parentNode.insertBefore(n, this); }
  after(...list) { const next = this.nextSibling; for (const n of this.__nodes(list)) this.parentNode.insertBefore(n, next); }
  replaceWith(...list) { this.before(...list); this.remove(); }
  replaceChildren(...list) { for (const n of [...this.childNodes]) this.removeChild(n); this.append(...list); }
  get textContent() { return this.childNodes.map((n) => n.textContent).join(''); }
  set textContent(v) { for (const n of [...this.childNodes]) this.removeChild(n); if (v !== '' && v !== null) this.appendChild(globalThis.document.createTextNode(String(v))); }
  cloneNode(deep) {
    const n = this.nodeType === 3 ? new Text(this.nodeValue) : this instanceof SVGElement ? new SVGElement(this.localName) : new HTMLElement(this.localName);
    if (this.__attrs) for (const [k, v] of this.__attrs) n.setAttribute(k, v);
    if (deep) for (const k of this.childNodes) n.appendChild(k.cloneNode(true));
    return n;
  }
}
Node.ELEMENT_NODE = 1; Node.TEXT_NODE = 3;

class Text extends Node {
  constructor(v) { super(); this.__v = ''; this.nodeValue = v; }
  get nodeType() { return 3; }
  get nodeName() { return '#text'; }
  get nodeValue() { return this.__v; }
  set nodeValue(v) { this.__v = String(v); if (WRONG.test(this.__v)) note(`text "${this.__v.slice(0, 80)}" in ${where(this.parentNode)}`); }
  get data() { return this.__v; }
  set data(v) { this.nodeValue = v; }
  get textContent() { return this.__v; }
  set textContent(v) { this.nodeValue = v; }
}
class Fragment extends Node { get nodeType() { return 11; } }

const camel = (k) => k.replace(/-([a-z])/g, (_, c) => c.toUpperCase()), dashed = (k) => k.replace(/[A-Z]/g, (c) => '-' + c.toLowerCase());

/** The style of an element: setProperty and friends, and style.width = …; lengths are numbers a page can read back. */
function styleOf(owner) {
  const map = new Map();
  const set = (k, v) => { if (v === '' || v === null || v === undefined) return void map.delete(k); if (WRONG.test(String(v))) note(`style ${k}: ${v} on ${where(owner)}`); map.set(k, String(v)); };
  const own = { setProperty: (k, v) => set(k, v), removeProperty: (k) => { map.delete(k); return ''; }, getPropertyValue: (k) => map.get(k) || '', __map: map };
  return new Proxy(own, {
    get: (o, k) => k in o ? o[k] : k === 'cssText' ? [...map].map(([a, b]) => a + ': ' + b).join('; ') : map.get(dashed(String(k))) || '',
    set: (o, k, v) => { if (k === 'cssText') { map.clear(); for (const p of String(v).split(';')) { const i = p.indexOf(':'); if (i > 0) set(p.slice(0, i).trim(), p.slice(i + 1).trim()); } } else set(dashed(String(k)), v); return true; },
  });
}

const FOCUS = new Set(['BUTTON', 'INPUT', 'SELECT', 'TEXTAREA', 'A']);
class Element extends Node {
  constructor(tag) {
    super();
    this.localName = tag;
    this.tagName = tag.toUpperCase();
    this.__attrs = new Map();
    this.style = styleOf(this);
    this.scrollTop = this.scrollLeft = 0;
    const self = this;
    this.classList = {
      __list: () => (self.__attrs.get('class') || '').split(/\s+/).filter(Boolean),
      contains(c) { return this.__list().includes(c); },
      add(...cs) { self.setAttribute('class', [...new Set([...this.__list(), ...cs])].join(' ')); },
      remove(...cs) { self.setAttribute('class', this.__list().filter((c) => !cs.includes(c)).join(' ')); },
      toggle(c, on) { const want = on === undefined ? !this.contains(c) : !!on; if (want) this.add(c); else this.remove(c); return want; },
      get length() { return this.__list().length; },
    };
    this.dataset = new Proxy({}, {
      get: (_, k) => { const v = self.__attrs.get('data-' + dashed(String(k))); return v === undefined ? undefined : v; },
      set: (_, k, v) => { self.setAttribute('data-' + dashed(String(k)), v); return true; },
      deleteProperty: (_, k) => { self.removeAttribute('data-' + dashed(String(k))); return true; },
      has: (_, k) => self.__attrs.has('data-' + dashed(String(k))),
      ownKeys: () => [...self.__attrs.keys()].filter((k) => k.startsWith('data-')).map((k) => camel(k.slice(5))),
      getOwnPropertyDescriptor: () => ({ enumerable: true, configurable: true }),
    });
  }
  get nodeType() { return 1; }
  get nodeName() { return this.tagName; }
  getAttribute(k) { const v = this.__attrs.get(k); return v === undefined ? null : v; }
  hasAttribute(k) { return this.__attrs.has(k); }
  setAttribute(k, v) { v = String(v); if (WRONG.test(v) && k !== 'class') note(`${k}="${v.slice(0, 90)}" on ${where(this)}`); this.__attrs.set(k, v); }
  removeAttribute(k) { this.__attrs.delete(k); }
  toggleAttribute(k, on) { const want = on === undefined ? !this.hasAttribute(k) : on; if (want) this.setAttribute(k, ''); else this.removeAttribute(k); return want; }
  get attributes() { return [...this.__attrs].map(([name, value]) => ({ name, value })); }
  get id() { return this.getAttribute('id') || ''; }
  set id(v) { this.setAttribute('id', v); }
  get className() { return this.getAttribute('class') || ''; }
  set className(v) { this.setAttribute('class', v); }
  get hidden() { return this.hasAttribute('hidden'); }
  set hidden(v) { this.toggleAttribute('hidden', !!v); }
  get disabled() { return this.hasAttribute('disabled'); }
  set disabled(v) { this.toggleAttribute('disabled', !!v); }
  get tabIndex() { return Number(this.getAttribute('tabindex') ?? (FOCUS.has(this.tagName) ? 0 : -1)); }
  set tabIndex(v) { this.setAttribute('tabindex', v); }
  get title() { return this.getAttribute('title') || ''; }
  set title(v) { this.setAttribute('title', v); }
  get type() { return this.getAttribute('type') || (this.tagName === 'BUTTON' ? 'submit' : this.tagName === 'INPUT' ? 'text' : ''); }
  get name() { return this.getAttribute('name') || ''; }
  get href() { return this.getAttribute('href') || ''; }
  set href(v) { this.setAttribute('href', v); }
  get content() { return this.getAttribute('content') || ''; }
  set content(v) { this.setAttribute('content', v); }
  get children() { return this.childNodes.filter((n) => n.nodeType === 1); }
  get firstElementChild() { return this.children[0] || null; }
  get lastElementChild() { const l = this.children; return l[l.length - 1] || null; }
  get nextElementSibling() { let n = this.nextSibling; while (n && n.nodeType !== 1) n = n.nextSibling; return n; }
  get previousElementSibling() { let n = this.previousSibling; while (n && n.nodeType !== 1) n = n.previousSibling; return n; }
  matches(s) { return parse(s)(this); }
  closest(s) { const f = parse(s); for (let n = this; n && n.nodeType === 1; n = n.parentNode) if (f(n)) return n; return null; }
  __all(out = []) { for (const n of this.childNodes) if (n.nodeType === 1) { out.push(n); n.__all(out); } return out; }
  querySelectorAll(s) { return this.__all().filter(parse(s)); }
  querySelector(s) { return this.__all().find(parse(s)) || null; }
  getElementsByTagName(t) { return this.__all().filter((e) => t === '*' || e.localName === t); }
  __box() { const w = globalThis.window; return this.isConnected ? { width: w.innerWidth, height: w.innerHeight } : { width: 0, height: 0 }; }
  getBoundingClientRect() { const b = this.__box(); return { x: 0, y: 0, left: 0, top: 0, right: b.width, bottom: b.height, width: b.width, height: b.height }; }
  getClientRects() { return this.isConnected ? [this.getBoundingClientRect()] : []; }
  get clientWidth() { return this.__box().width; }
  get clientHeight() { return this.__box().height; }
  get offsetWidth() { return this.__box().width; }
  get offsetHeight() { return this.__box().height; }
  get scrollWidth() { return this.__box().width; }
  get scrollHeight() { return this.__box().height; }
  get offsetTop() { return 0; }
  get offsetLeft() { return 0; }
  get offsetParent() { return this.parentElement; }
  scrollIntoView() {}
  scrollTo(a, b) { if (a && typeof a === 'object') { if (a.top !== undefined) this.scrollTop = a.top; if (a.left !== undefined) this.scrollLeft = a.left; } else { this.scrollLeft = a || 0; this.scrollTop = b || 0; } }
  scrollBy(a, b) { const o = a && typeof a === 'object' ? a : { left: a, top: b }; this.scrollTop += o.top || 0; this.scrollLeft += o.left || 0; }
  setPointerCapture() {}
  releasePointerCapture() {}
  hasPointerCapture() { return false; }
  animate() { return { cancel() {}, finish() {}, finished: Promise.resolve(), addEventListener() {} }; }
  getAnimations() { return []; }
  focus() {
    const d = globalThis.document, old = d.activeElement;
    if (old === this || !this.isConnected) return;
    d.activeElement = this;
    if (old && old !== d.body) { old.dispatchEvent(new Event('blur')); old.dispatchEvent(new Event('focusout', { bubbles: true, relatedTarget: this })); }
    this.dispatchEvent(new Event('focus'));
    this.dispatchEvent(new Event('focusin', { bubbles: true, relatedTarget: old }));
  }
  blur() { if (globalThis.document.activeElement === this) { globalThis.document.activeElement = globalThis.document.body; this.dispatchEvent(new Event('blur')); this.dispatchEvent(new Event('focusout', { bubbles: true })); } }
  click() { if (!this.disabled) this.dispatchEvent(new Event('click', { bubbles: true, detail: 0 })); }
}
class HTMLElement extends Element {
  constructor(tag) {
    super(tag);
    if (tag === 'input' || tag === 'textarea') {
      this.__value = '';
      this.checked = false;
      Object.defineProperty(this, 'value', { get: () => this.__value, set: (v) => { this.__value = String(v); if (WRONG.test(this.__value)) note(`value "${this.__value}" of ${where(this)}`); } });
      this.select = this.setSelectionRange = () => {};
      this.selectionStart = this.selectionEnd = 0;
    }
    if (tag === 'select') {
      Object.defineProperty(this, 'options', { get: () => this.querySelectorAll('option') });
      Object.defineProperty(this, 'value', { get: () => { const l = this.options, i = l.find((x) => x.selected) || l[0]; return i ? i.value : ''; }, set: (v) => { for (const x of this.options) x.selected = x.value === String(v); } });
    }
    if (tag === 'option') { this.selected = false; Object.defineProperty(this, 'value', { get: () => this.getAttribute('value') ?? this.textContent, set: (v) => this.setAttribute('value', v) }); }
    if (tag === 'canvas') { this.width = 300; this.height = 150; }
    if (tag === 'dialog') { this.open = false; this.showModal = this.show = () => { this.open = true; }; this.close = () => { this.open = false; this.dispatchEvent(new Event('close')); }; }
  }
  getContext() { return this.__ctx || (this.__ctx = context(this)); }
  toBlob(f) { setTimeout(() => f(new Blob(['picture'])), 0); }
  toDataURL() { return 'data:,'; }
}
class SVGElement extends Element {
  getBBox() { return { x: 0, y: 0, width: 10, height: 10 }; }
  getTotalLength() { return 100; }
  getComputedTextLength() { return this.textContent.length * 7; }
}

/* --------------------------------------------------------------- canvases */

export const texts = [];
const wrongNumber = (v) => typeof v === 'number' && !isFinite(v);
function checked(owner, what, args) {
  for (const a of args) if (wrongNumber(a) || (Array.isArray(a) && a.some(wrongNumber))) { note(`${what}(${args.map((x) => typeof x === 'object' ? '…' : String(x)).join(', ')}) on the canvas of ${where(owner.parentNode)}`); return; }
}
function context(owner) {
  const state = { canvas: owner, font: '10px sans-serif', globalAlpha: 1, lineWidth: 1, __strokes: 0 };
  const own = {
    measureText: (t) => { const s = parseFloat((/(\d+(?:\.\d+)?)px/.exec(state.font) || [0, 10])[1]); return { width: [...String(t)].reduce((a, c) => a + (c > '\u2e80' ? s : s * 0.55), 0), actualBoundingBoxAscent: s * 0.8, actualBoundingBoxDescent: s * 0.2, fontBoundingBoxAscent: s, fontBoundingBoxDescent: s * 0.2 }; },
    createLinearGradient: (...a) => { checked(owner, 'createLinearGradient', a); return { addColorStop(k, c) { checked(owner, 'addColorStop', [k]); if (WRONG.test(String(c)) || !c) note(`addColorStop(${k}, ${c}) on the canvas of ${where(owner.parentNode)}`); } }; },
    createRadialGradient: () => ({ addColorStop() {} }),
    createPattern: () => ({ setTransform() {} }),
    getImageData: (x, y, w, h) => ({ data: new Uint8ClampedArray(w * h * 4), width: w, height: h }),
    createImageData: (w, h) => ({ data: new Uint8ClampedArray(w * h * 4), width: w, height: h }),
    getTransform: () => ({ a: 1, b: 0, c: 0, d: 1, e: 0, f: 0 }),
    getLineDash: () => [],
    isPointInPath: () => false, isPointInStroke: () => false,
    fillText: (t, ...a) => { checked(owner, 'fillText', a); if (WRONG.test(String(t))) note(`the canvas of ${where(owner.parentNode)} says "${t}"`); texts.push(String(t)); },
  };
  own.strokeText = own.fillText;
  return new Proxy(state, {
    get: (o, k) => k in own ? own[k] : k in o ? o[k] : typeof k === 'symbol' ? undefined : (...a) => { checked(owner, String(k), a); owner.__drawn = (owner.__drawn || 0) + 1; },
    set: (o, k, v) => {
      if (wrongNumber(v) || ((k === 'fillStyle' || k === 'strokeStyle' || k === 'font') && (!v || (typeof v === 'string' && WRONG.test(v))))) note(`${String(k)} = ${v} on the canvas of ${where(owner.parentNode)}`);
      o[k] = v;
      return true;
    },
  });
}
class Path2D { constructor() { return new Proxy({}, { get: (o, k) => typeof k === 'symbol' ? undefined : (...a) => { for (const x of a) if (wrongNumber(x)) note(`Path2D.${String(k)}(${a.join(', ')})`); } }); } }

/* ---------------------------------------------------------------- window */

export function install({ html, tokens, base, token, width = 1440, height = 900, answers }) {
  const win = globalThis, target = new Target(), calls = [];
  const document = new Node();
  Object.defineProperty(document, 'nodeType', { value: 9 });
  const root = new HTMLElement('html'), head = new HTMLElement('head'), body = new HTMLElement('body');
  document.appendChild(root);
  root.append(head, body);
  for (const m of (/<html([^>]*)>/.exec(html) || ['', ''])[1].matchAll(/([\w-]+)="([^"]*)"/g)) root.setAttribute(m[1], m[2]);
  for (const m of html.matchAll(/<meta ([^>]*)>/g)) { const e = new HTMLElement('meta'); for (const a of m[1].matchAll(/([\w-]+)="([^"]*)"/g)) e.setAttribute(a[1], a[2]); head.appendChild(e); }
  if (token) head.querySelector('meta[name="scpanel-token"]').setAttribute('content', token);
  const app = new HTMLElement('div');
  app.id = 'root';
  body.appendChild(app);
  let title = (/<title>([^<]*)<\/title>/.exec(html) || ['', ''])[1];
  Object.assign(document, {
    documentElement: root, head, body, activeElement: body, hidden: false, visibilityState: 'visible', readyState: 'complete', scrollingElement: root,
    createElement: (t) => new HTMLElement(String(t).toLowerCase()), createElementNS: (ns, t) => /svg/.test(ns) ? new SVGElement(t) : new HTMLElement(t),
    createTextNode: (v) => new Text(v), createDocumentFragment: () => new Fragment(),
    createRange: () => ({ selectNodeContents() {}, setStart() {}, setEnd() {}, getBoundingClientRect: () => body.getBoundingClientRect() }),
    getElementById: (id) => root.__all().find((e) => e.id === id) || null,
    querySelector: (s) => [root, ...root.__all()].find(parse(s)) || null, querySelectorAll: (s) => [root, ...root.__all()].filter(parse(s)),
    execCommand: () => true, hasFocus: () => true, fonts: { ready: Promise.resolve(), addEventListener() {} }, elementFromPoint: () => null, elementsFromPoint: () => [],
  });
  Object.defineProperty(document, 'title', { get: () => title, set: (v) => { title = String(v); if (WRONG.test(title)) note('document.title = ' + title); } });

  /* Time: what is put off by up to a second runs without the wait, and the clock moves on by as much, so that a page which asks
   * once a second for 45 seconds is done after 45 rounds. The clocks that only keep a page fresh do not run. */
  let frames = new Map(), nextFrame = 1, soon = new Map(), nextTimer = 1, open = 0, ahead = 0;
  const clock = Date.now.bind(Date);
  Date.now = () => clock() + ahead;
  const live = new Set();
  const set = (k, v) => Object.defineProperty(win, k, { value: v, configurable: true, writable: true, enumerable: true });
  const real = { fetch: win.fetch, setTimeout: win.setTimeout };
  set('window', win); set('document', document); set('self', win);
  win.__target = target;
  for (const k of ['addEventListener', 'removeEventListener', 'dispatchEvent']) set(k, target[k].bind(target));
  Object.entries({ innerWidth: width, innerHeight: height, outerWidth: width, outerHeight: height, devicePixelRatio: 2, scrollX: 0, scrollY: 0 }).forEach(([k, v]) => set(k, v));
  set('requestAnimationFrame', (f) => { frames.set(nextFrame, f); return nextFrame++; });
  set('cancelAnimationFrame', (id) => { frames.delete(id); });
  set('requestIdleCallback', (f) => { soon.set(nextTimer, { at: Date.now(), f: () => f({ didTimeout: false, timeRemaining: () => 10 }) }); return nextTimer++; });
  set('cancelIdleCallback', (id) => { soon.delete(id); });
  set('setTimeout', (f, ms = 0, ...a) => { if (ms <= 1000) soon.set(nextTimer, { at: Date.now() + ms, f: () => f(...a) }); return nextTimer++; });
  set('clearTimeout', (id) => { soon.delete(id); });
  set('setInterval', () => nextTimer++);
  set('clearInterval', () => {});
  set('matchMedia', (q) => ({ matches: /reduced-motion/.test(q), media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {} }));
  set('getComputedStyle', (e) => ({ getPropertyValue: (k) => (e.style && e.style.getPropertyValue(k)) || tokens[k] || '', fontSize: '10px', lineHeight: '15px', rowGap: '10px', columnGap: '10px', paddingLeft: '0px', paddingRight: '0px', paddingTop: '0px', paddingBottom: '0px', display: 'block', color: 'rgb(200,200,200)', font: '10px sans-serif', fontFamily: 'sans-serif', gridTemplateColumns: 'none' }));
  set('getSelection', () => ({ isCollapsed: true, rangeCount: 0, toString: () => '', removeAllRanges() {}, addRange() {}, anchorNode: null, focusNode: null, containsNode: () => false }));
  const seen = (list) => class { constructor(f) { this.f = f; this.on = new Map(); live.add(this); } observe(e) { this.on.set(e, false); } unobserve(e) { this.on.delete(e); } disconnect() { this.on.clear(); live.delete(this); } __tell() { const l = list(this.on); if (l.length) this.f(l, this); return l.length; } };
  set('ResizeObserver', seen((on) => { const out = []; for (const [e, told] of on) if (!told && e.isConnected) { on.set(e, true); const b = e.__box(); out.push({ target: e, contentRect: { x: 0, y: 0, left: 0, top: 0, width: b.width, height: b.height }, borderBoxSize: [{ inlineSize: b.width, blockSize: b.height }], contentBoxSize: [{ inlineSize: b.width, blockSize: b.height }] }); } return out; }));
  set('IntersectionObserver', seen((on) => { const out = []; for (const [e, told] of on) if (!told && e.isConnected) { on.set(e, true); out.push({ target: e, isIntersecting: true, intersectionRatio: 1 }); } return out; }));
  set('MutationObserver', class { observe() {} disconnect() {} takeRecords() { return []; } });
  for (const [k, v] of Object.entries({ Node, Text, Element, HTMLElement, SVGElement, HTMLCanvasElement: HTMLElement, HTMLInputElement: HTMLElement, Event, CustomEvent: Event, KeyboardEvent: Event, PointerEvent: Event, MouseEvent: Event, WheelEvent: Event, Path2D })) set(k, v);
  set('Image', class extends HTMLElement { constructor() { super('img'); } });
  set('XMLSerializer', class { serializeToString() { return '<svg/>'; } });
  set('ClipboardItem', class {});
  set('CSS', { supports: () => true, escape: (s) => String(s).replace(/["\\]/g, '\\$&') });
  set('navigator', { platform: 'MacIntel', userAgent: 'test', language: 'zh-CN', maxTouchPoints: 0, clipboard: { writeText: async () => {}, write: async () => {} } });
  const store = () => { const m = new Map(); return { getItem: (k) => m.has(k) ? m.get(k) : null, setItem: (k, v) => { m.set(k, String(v)); }, removeItem: (k) => { m.delete(k); }, clear: () => m.clear(), get length() { return m.size; } }; };
  set('localStorage', store()); set('sessionStorage', store());
  const url = new URL(base + '/');
  const location = { get href() { return url.href; }, get hash() { return url.hash; }, set hash(v) { url.hash = v; target.dispatchEvent(new Event('hashchange')); }, get search() { return url.search; }, get pathname() { return url.pathname; }, get origin() { return url.origin; }, get host() { return url.host; }, get protocol() { return url.protocol; }, reload() { calls.push('reload'); }, assign(v) { calls.push('assign ' + v); }, toString: () => url.href };
  set('location', location);
  const past = [];
  const step = (state, address) => { if (address !== undefined && address !== null) { const to = new URL(address, url.href); url.search = to.search; url.hash = to.hash; url.pathname = to.pathname; } past.push(state); };
  set('history', { get state() { return past[past.length - 1] ?? null; }, length: 1, pushState: (s, _, a) => step(s, a), replaceState: (s, _, a) => { past.pop(); step(s, a); }, back() {}, forward() {}, go() {}, scrollRestoration: 'auto' });
  set('alert', () => {}); set('confirm', () => true); set('prompt', () => null); set('open', (u) => { calls.push('open ' + u); return null; }); set('scrollTo', () => {}); set('close', () => {});

  /* Requests go to the real backend, each address once; what would change something there is answered here, and so is what `answers` knows. */
  const got = new Map();
  set('fetch', async (path, init = {}) => {
    const method = init.method || 'GET';
    calls.push(method + ' ' + path);
    open++;
    try {
      const own = answers && answers(method, path, init.body ? JSON.parse(init.body) : null);
      if (own || method !== 'GET') return new Response(JSON.stringify(own || { ok: true }), { status: 200, headers: { 'Content-Type': 'application/json' } });
      const known = path.replace(/since=[^&]*/, 'since');
      if (!got.has(known)) got.set(known, real.fetch(base + path, { headers: init.headers }).then(async (r) => [await r.text(), r.status]));
      const [text, status] = await got.get(known);
      return new Response(text, { status, headers: { 'Content-Type': 'application/json' } });
    } finally { open--; }
  });
  const logged = (kind) => (...a) => note(kind + ': ' + a.map((x) => x && x.stack ? x.stack.split('\n').slice(0, 4).join(' | ') : String(x)).join(' '));
  console.error = logged('console.error');
  console.warn = logged('console.warn');
  const thrown = (e) => note('error: ' + (e && e.stack ? e.stack.split('\n').slice(0, 5).join(' | ').replace(/file:\/\/\S*\/js\//g, 'js/') : e));

  /** Until nothing is waited for: requests, frames, sizes and what was put off by up to a second. What `runs` may still do so at the end.
   *  Rounds in which only an answer is waited for do not count, or a busy machine would pass for a restless page. */
  async function settle(rounds = 400, runs = false) {
    const until = process.uptime() + 45;
    let quiet = 0;
    for (let i = 0; i < rounds && quiet < 3;) {
      await new Promise((r) => real.setTimeout(r, open ? 4 : 0));
      const waited = open;
      let did = waited;
      const now = frames;
      frames = new Map();
      for (const f of now.values()) { did++; try { f(performance.now() + ahead); } catch (e) { thrown(e); } }
      // Of the timers those that are due; when nothing else is going on, the clock goes on to the next one.
      let due = [...soon].filter(([, t]) => t.at <= Date.now());
      if (!due.length && soon.size && !did) { const next = Math.min(...[...soon.values()].map((t) => t.at)); ahead += Math.max(0, next - Date.now()); due = [...soon].filter(([, t]) => t.at <= next); }
      did += soon.size;
      for (const [id, t] of due.sort((a, b) => a[1].at - b[1].at)) if (soon.delete(id)) { try { t.f(); } catch (e) { thrown(e); } }
      for (const o of [...live]) try { did += o.__tell(); } catch (e) { thrown(e); }
      quiet = did ? 0 : quiet + 1;
      if (did !== waited || !waited || process.uptime() > until) i++;
    }
    if (quiet < 3 && !runs) note('the page does not come to rest');
  }
  process.on('uncaughtException', thrown);
  process.on('unhandledRejection', thrown);
  return { faults, calls, settle, document, root: app, thrown };
}
export { Event };
