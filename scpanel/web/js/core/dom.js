/* The view layer.
 *
 * A page is a function that returns a tree made with h(). render() makes the document match that tree and keeps every
 * element that is still wanted, so focus, selection, scroll positions, hover and running transitions survive an update
 * every few seconds.
 *
 * Charts and other parts that draw themselves are islands: h(Island, props), see island().
 *
 * Text from data only ever becomes text nodes and attribute values. Nothing in the interface sets HTML.
 */

const SVG_NS = 'http://www.w3.org/2000/svg';

// Set as properties, because the attribute of the same name only holds the initial value.
const PROPERTIES = new Set(['value', 'checked', 'indeterminate', 'selected', 'open']);

function pushKids(out, kids) {
  for (const k of kids) {
    if (k === null || k === undefined || k === false || k === true) continue;
    if (Array.isArray(k)) pushKids(out, k);
    else out.push(typeof k === 'object' ? k : String(k));
  }
  return out;
}

/** An element (or an island) with its attributes and children. `key` tells siblings of a changing list apart. */
export function h(tag, props, ...kids) {
  return { tag, props: props || {}, kids: pushKids([], kids), key: props ? props.key : undefined, el: null };
}

/**
 * A part that draws itself. spec: {tag, create(el, props), update(props), destroy()}. create() returns the instance
 * whose update() is called with the new props on every render, and whose destroy() when it leaves the page.
 */
export function island(spec) {
  return Object.assign({ tag: 'div', island: true }, spec);
}

const memos = new Map();

/** Skip a large part of the page while nothing it depends on has changed (compared with ===). */
export function memo(name, deps, make) {
  const m = memos.get(name);
  if (m && m.deps.length === deps.length && m.deps.every((d, i) => d === deps[i])) return m.tree;
  const tree = make();
  memos.set(name, { deps, tree });
  return tree;
}

export function classes(...parts) {
  const out = [];
  for (const p of parts) {
    if (!p) continue;
    if (typeof p === 'string') out.push(p);
    else if (Array.isArray(p)) out.push(classes(...p));
    else for (const k of Object.keys(p)) if (p[k]) out.push(k);
  }
  return out.filter(Boolean).join(' ');
}

function setProp(el, name, value, old, svg) {
  if (name === 'key' || name === 'ref') return;
  if (name === 'class') {
    const c = typeof value === 'string' ? value : classes(value);
    if (svg) el.setAttribute('class', c);
    else if (el.className !== c) el.className = c;
    return;
  }
  if (name === 'style') {
    const now = value || {}, was = old || {};
    for (const k of Object.keys(was)) if (!(k in now)) el.style.removeProperty(k);
    for (const k of Object.keys(now)) {
      const v = now[k];
      if (v === was[k]) continue;
      if (v === null || v === undefined || v === false) el.style.removeProperty(k);
      else el.style.setProperty(k, String(v));
    }
    return;
  }
  if (name.startsWith('on')) {
    if (name in el) { el[name] = typeof value === 'function' ? value : null; return; }
    // Some events have no property of that name: focusin and focusout.
    if (typeof old === 'function') el.removeEventListener(name.slice(2), old);
    if (typeof value === 'function') el.addEventListener(name.slice(2), value);
    return;
  }
  if (PROPERTIES.has(name)) {
    // Typing must not be disturbed: the property is only written when it really differs.
    const v = value === null || value === undefined ? '' : value;
    if (el[name] !== v) el[name] = v;
    return;
  }
  if (value === null || value === undefined || value === false) el.removeAttribute(name);
  else el.setAttribute(name, value === true ? '' : String(value));
}

function setProps(el, props, old, svg) {
  for (const k of Object.keys(old)) if (!(k in props)) setProp(el, k, null, old[k], svg);
  for (const k of Object.keys(props)) {
    // Properties are always compared with the element itself: the person may have changed it.
    if (props[k] !== old[k] || PROPERTIES.has(k)) setProp(el, k, props[k], old[k], svg);
  }
}

function make(v, svg) {
  if (typeof v === 'string') return document.createTextNode(v);
  if (v.tag.island) {
    const el = v.tag.tag === 'svg' ? document.createElementNS(SVG_NS, 'svg') : document.createElement(v.tag.tag);
    if (v.props.class) setProp(el, 'class', v.props.class, null, v.tag.tag === 'svg');
    if (v.props.style) setProp(el, 'style', v.props.style, null);
    v.el = el;
    v.inst = null;             // made once the element is in the document, so that it can be measured
    fresh.push(v);
    return el;
  }
  const inSvg = svg || v.tag === 'svg';
  const el = inSvg ? document.createElementNS(SVG_NS, v.tag) : document.createElement(v.tag);
  v.el = el;
  // Children first: a select takes its value only once its options exist.
  const kidSvg = inSvg && v.tag !== 'foreignObject';
  for (const k of v.kids) el.appendChild(make(k, kidSvg));
  setProps(el, v.props, {}, inSvg);
  if (v.props.ref) refs.push(v);
  return el;
}

function drop(v) {
  if (typeof v === 'string') return;
  if (v.tag.island) {
    if (v.inst && v.inst.destroy) v.inst.destroy();
    v.inst = null;
    return;
  }
  for (const k of v.kids) drop(k);
}

/* An island gives its element classes of its own: only those that came from the page are exchanged. */
function swapClass(el, now, was) {
  const list = (c) => classes(c).split(' ').filter(Boolean), a = list(was), b = list(now);
  for (const c of a) if (!b.includes(c)) el.classList.remove(c);
  for (const c of b) if (!a.includes(c)) el.classList.add(c);
}

const same = (a, b) => typeof a === 'string' ? typeof b === 'string'
  : typeof b !== 'string' && a.tag === b.tag && a.key === b.key;

function patch(old, v, node, svg) {
  if (old === v) return node;
  if (typeof v === 'string') {
    if (old !== v) node.nodeValue = v;
    return node;
  }
  v.el = node;
  if (v.tag.island) {
    v.inst = old.inst;
    if (v.props.class !== old.props.class) swapClass(node, v.props.class, old.props.class);
    if (v.props.style || old.props.style) setProp(node, 'style', v.props.style, old.props.style);
    if (v.inst) v.inst.update(v.props);
    else fresh.push(v);
    return node;
  }
  const inSvg = svg || v.tag === 'svg';
  patchKids(node, old.kids, v.kids, inSvg && v.tag !== 'foreignObject');
  setProps(node, v.props, old.props, inSvg);
  if (v.props.ref && !old.props.ref) refs.push(v);      // an element taken over from one that nobody asked for
  return node;
}

function patchKids(el, was, now, svg) {
  const nodes = [];
  for (let n = el.firstChild; n; n = n.nextSibling) nodes.push(n);
  const byKey = new Map(), plain = [];
  was.forEach((o, i) => {
    if (typeof o !== 'string' && o.key !== undefined) byKey.set(o.key, i);
    else plain.push(i);
  });
  const taken = new Set(), out = new Array(now.length);
  let p = 0;
  now.forEach((v, i) => {
    let j = -1;
    if (typeof v !== 'string' && v.key !== undefined) {
      if (byKey.has(v.key) && same(was[byKey.get(v.key)], v)) j = byKey.get(v.key);
    } else {
      // The next unkeyed one of the same kind; the ones passed over are gone.
      for (let q = p; q < plain.length; q++) if (same(was[plain[q]], v)) { j = plain[q]; p = q + 1; break; }
    }
    if (j >= 0 && !taken.has(j)) {
      taken.add(j);
      out[i] = patch(was[j], v, nodes[j], svg);
    } else out[i] = make(v, svg);
  });
  was.forEach((o, i) => {
    if (taken.has(i)) return;
    drop(o);
    if (nodes[i] && nodes[i].parentNode === el) el.removeChild(nodes[i]);
  });
  let next = null;
  for (let i = out.length - 1; i >= 0; i--) {
    if (out[i].parentNode !== el || out[i].nextSibling !== next) el.insertBefore(out[i], next);
    next = out[i];
  }
}

let fresh = [], refs = [];

/** Make the children of `root` match `tree` (one element, a list, or nothing). */
export function render(root, tree) {
  const now = pushKids([], [tree]);
  const was = root.__tree || [];
  if (!root.__tree) root.textContent = '';
  // An element that is moved loses the focus; whoever goes through a list by the keys keeps the place when it is sorted anew.
  const held = document.activeElement;
  patchKids(root, was, now, false);
  if (held && held !== document.activeElement && root.contains(held)) held.focus({ preventScroll: true });
  root.__tree = now;
  // Islands are made last, when the whole page is in the document and has its size.
  const made = fresh, asked = refs;
  fresh = []; refs = [];
  for (const v of made) if (v.el.isConnected || !root.isConnected) v.inst = v.tag.create(v.el, v.props);
  for (const v of asked) v.props.ref(v.el);
}

/** A bare element for the parts that draw themselves. */
export function el(tag, attrs, ...kids) {
  const node = document.createElement(tag);
  if (attrs) setProps(node, attrs, {}, false);
  for (const k of pushKids([], kids)) node.appendChild(typeof k === 'string' ? document.createTextNode(k) : k);
  return node;
}

export function svgEl(tag, attrs) {
  const node = document.createElementNS(SVG_NS, tag);
  if (attrs) setProps(node, attrs, {}, true);
  return node;
}
