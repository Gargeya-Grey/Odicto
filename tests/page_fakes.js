// A small browser for tests: the Setup page's real markup and its whole script in Node (see page_fakes.py).
// There is no layout and there are no styles. What shows follows from `hidden`, a closed view, details or dialog.
'use strict';
const vm = require('vm');
const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));
const later = setImmediate;
const VOID = 'area base br col embed hr img input link meta source track wbr'.split(' ');
const ENTITIES = { '&amp;': '&', '&lt;': '<', '&gt;': '>', '&quot;': '"', '&#x27;': "'", '&#39;': "'" };
const decode = (text) => text.replace(/&(?:amp|lt|gt|quot|#x27|#39);/g, (found) => ENTITIES[found]);
let active = null, modal = null, changes = 0, CLOCK = Date.parse('2026-12-22T10:00:00'), timerId = 0;
const timers = new Map(), byId = new Map();

class Event_ {
  constructor(type, init) { Object.assign(this, { type, bubbles: false, defaultPrevented: false }, init); }
  preventDefault() { if (this.cancelable) this.defaultPrevented = true; }
  stopPropagation() { this.stopped = true; }
  stopImmediatePropagation() { this.stopped = true; this.stoppedNow = true; }
}

class Node_ {
  constructor() { this.parentNode = null; this.childNodes = []; this.handlers = []; }
  get parentElement() { return this.parentNode instanceof Element_ ? this.parentNode : null; }
  get isConnected() { return document.contains(this); }
  get nextElementSibling() { const all = this.parentNode.children; return all[all.indexOf(this) + 1] || null; }
  get previousElementSibling() { const all = this.parentNode.children; return all[all.indexOf(this) - 1] || null; }
  get children() { return this.childNodes.filter((node) => node instanceof Element_); }
  get firstElementChild() { return this.children[0] || null; }
  get lastElementChild() { return this.children[this.children.length - 1] || null; }
  get firstChild() { return this.childNodes[0] || null; }
  appendChild(node) { return this.insertBefore(node, null); }
  insertBefore(node, before) {
    if (node.parentNode) node.parentNode.removeChild(node);
    changes++;
    this.childNodes.splice(before ? this.childNodes.indexOf(before) : this.childNodes.length, 0, node);
    node.parentNode = this;
    return node;
  }
  removeChild(node) {   // a part that is taken out loses the focus at once, also when it is put in somewhere else
    if (active && node.contains(active)) active = null;
    changes++; this.childNodes.splice(this.childNodes.indexOf(node), 1); node.parentNode = null;
    return node;
  }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  replaceWith(node) { this.parentNode.insertBefore(node, this); this.remove(); }
  contains(node) { for (; node; node = node.parentNode) if (node === this) return true; return false; }
  querySelectorAll(selector) { const wanted = compile(selector); return descendants(this).filter((node) => wanted(node)); }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
  addEventListener(type, run, options) {
    this.handlers.push({ type, run, capture: options === true || Boolean(options && options.capture), once: Boolean(options && options.once) });
  }
  removeEventListener(type, run) { this.handlers = this.handlers.filter((handler) => handler.type !== type || handler.run !== run); }
  dispatchEvent(event) {
    event.target = this;
    const path = [];
    for (let node = this; node; node = node.parentNode) path.push(node);
    if (path[path.length - 1] === document) path.push(top);
    for (const capture of [true, false]) {
      for (const node of capture ? path.slice().reverse() : event.bubbles ? path : [this]) {
        event.currentTarget = node;
        for (const handler of node.handlers.slice()) {
          if (handler.type !== event.type || handler.capture !== capture || event.stoppedNow) continue;
          if (handler.once) node.removeEventListener(handler.type, handler.run);
          handler.run.call(node, event);
        }
        const own = !capture && node instanceof Element_ && node.handlerOf(event.type);
        if (own && own.call(node, event) === false) event.preventDefault();
        if (event.stopped) return !event.defaultPrevented;
      }
    }
    return !event.defaultPrevented;
  }
}

class Text_ extends Node_ {
  constructor(data) { super(); this.data = String(data); }
  get textContent() { return this.data; }
  set textContent(value) { this.data = String(value); }
}

const FIELDS = ['input', 'select', 'textarea', 'button'];
class Element_ extends Node_ {
  constructor(tag) { super(); this.localName = tag; this.attributes = {}; this.set_ = {}; this.scrollTop = 0; this.style = styles(); }
  get tagName() { return this.localName.toUpperCase(); }
  getAttribute(name) { return name in this.attributes ? this.attributes[name] : null; }
  setAttribute(name, value) { this.attributes[name] = String(value); if (name === 'id') byId.set(this.id, this); }
  hasAttribute(name) { return name in this.attributes; }
  removeAttribute(name) { delete this.attributes[name]; }
  toggleAttribute(name, on) { if (on) this.setAttribute(name, ''); else this.removeAttribute(name); }
  get classList() {
    const node = this, all = () => node.className.split(/\s+/).filter(Boolean), write = (list) => { node.className = list.join(' '); };
    return {
      contains: (name) => all().includes(name),
      add: (...names) => write([...new Set([...all(), ...names])]),
      remove: (...names) => write(all().filter((name) => !names.includes(name))),
      toggle(name, on) { const put = on === undefined ? !all().includes(name) : Boolean(on); if (put) this.add(name); else this.remove(name); return put; }
    };
  }
  get dataset() {
    const node = this, name = (key) => 'data-' + key.replace(/[A-Z]/g, (sign) => '-' + sign.toLowerCase());
    return new Proxy({}, { get: (_, key) => (node.hasAttribute(name(key)) ? node.getAttribute(name(key)) : undefined), set: (_, key, value) => { node.setAttribute(name(key), value); return true; } });
  }
  matches(selector) { return compile(selector)(this); }
  closest(selector) { const wanted = compile(selector); for (let node = this; node instanceof Element_; node = node.parentNode) if (wanted(node)) return node; return null; }
  get textContent() { return this.childNodes.map((node) => node.textContent).join(''); }
  set textContent(value) { this.childNodes.slice().forEach((node) => node.remove()); if (value !== '') this.appendChild(new Text_(value)); }
  set innerHTML(markup) { this.textContent = ''; parse(markup, this); }
  // ----------------------------------------------------------------- fields
  get options() { return this.querySelectorAll('option'); }
  get chosen_() {
    const all = this.options;
    if (this.set_.option === null || all.includes(this.set_.option)) return this.set_.option;
    return all.find((option) => option.hasAttribute('selected')) || all[0] || null;
  }
  get selectedIndex() { return this.options.indexOf(this.chosen_); }
  set selectedIndex(at) { this.set_.option = this.options[at] || null; }
  get value() {
    if (this.localName === 'select') return this.chosen_ ? this.chosen_.value : '';
    if (this.localName === 'option') return this.hasAttribute('value') ? this.getAttribute('value') : this.text;
    if ('value' in this.set_) return this.set_.value;
    return this.localName === 'textarea' ? this.textContent.replace(/^\n/, '') : this.getAttribute('value') || (/^(checkbox|radio)$/.test(this.type) ? 'on' : '');
  }
  set value(value) {
    if (this.localName === 'select') this.set_.option = this.options.find((option) => option.value === String(value)) || null;
    else if (this.localName === 'option') this.setAttribute('value', value);
    else this.set_.value = String(value);
  }
  get text() { return this.textContent.replace(/\s+/g, ' ').trim(); }
  get selected() { const list = this.closest('select'); return list ? list.chosen_ === this : Boolean(this.set_.selected); }
  set selected(on) { this.set_.selected = Boolean(on); this.settleOption_(); }
  settleOption_() { const list = this.set_.selected && this.closest('select'); if (list) list.set_.option = this; }
  insertBefore(node, before) { super.insertBefore(node, before); if (node.localName === 'option') node.settleOption_(); return node; }   // it may be chosen before it is in a list
  get checked() { return 'checked' in this.set_ ? this.set_.checked : this.hasAttribute('checked'); }
  set checked(on) {
    if (on && this.type === 'radio') document.querySelectorAll('input[type="radio"][name="' + this.name + '"]').forEach((other) => { other.set_.checked = false; });
    this.set_.checked = Boolean(on);
  }
  get elements() { return descendants(this).filter((node) => FIELDS.includes(node.localName)); }
  get tabIndex() { return this.hasAttribute('tabindex') ? Number(this.getAttribute('tabindex')) : this.takesFocus_() ? 0 : -1; }
  set tabIndex(at) { this.setAttribute('tabindex', at); }
  // ----------------------------------------------------------- what people do
  handlerOf(type) {
    if (typeof this['on' + type] === 'function') return this['on' + type];
    const code = this.getAttribute('on' + type);
    return code && (this.set_['on' + type] = this.set_['on' + type] || vm.runInThisContext('(function (event) {' + code + '\n})'));
  }
  takesFocus_() { return (FIELDS.includes(this.localName) && this.type !== 'hidden') || this.localName === 'summary' || (this.localName === 'a' && this.hasAttribute('href')); }
  canFocus_() { return (this.takesFocus_() || this.hasAttribute('tabindex')) && !this.disabled && shows(this) && !isInert(this); }
  focus() {
    if (!this.canFocus_() || document.activeElement === this) return;
    const before = document.activeElement;
    before.settle_();
    active = this;
    if (before !== document.body) ['blur', 'focusout'].forEach((type) => before.dispatchEvent(new Event_(type, { bubbles: type === 'focusout', relatedTarget: this })));
    ['focus', 'focusin'].forEach((type) => this.dispatchEvent(new Event_(type, { bubbles: type === 'focusin', relatedTarget: before })));
  }
  settle_() { if (this.set_.typed) { this.set_.typed = false; this.dispatchEvent(new Event_('change', { bubbles: true })); } }   // typed text counts once the person leaves the field
  blur() { if (active === this) { this.settle_(); active = null; this.dispatchEvent(new Event_('blur')); this.dispatchEvent(new Event_('focusout', { bubbles: true })); } }
  click() {
    if (this.disabled) return;
    const tick = this.localName === 'input' && /^(checkbox|radio)$/.test(this.type), was = this.checked;
    if (tick) this.checked = this.type === 'radio' || !was;
    if (!this.dispatchEvent(new Event_('click', { bubbles: true, cancelable: true, button: 0, detail: 0 }))) { if (tick) this.checked = was; return; }
    if (tick && was !== this.checked) ['input', 'change'].forEach((type) => this.dispatchEvent(new Event_(type, { bubbles: true })));
    const label = !tick && this.closest('label'), acts = this.closest('a, button, summary');
    if (label && !acts) { const field = label.htmlFor ? document.getElementById(label.htmlFor) : label.querySelector('input, select, textarea'); if (field && field !== this) field.click(); }
    if (acts && acts.localName === 'summary') { acts.parentNode.open = !acts.parentNode.open; acts.parentNode.dispatchEvent(new Event_('toggle')); }
    if (acts && acts.localName === 'a' && acts.download) SAVED.push(acts.download);
    if (acts && acts.localName === 'a' && /^#/.test(acts.getAttribute('href') || '')) { location.hash = acts.getAttribute('href'); top.dispatchEvent(new Event_('hashchange')); }
    if (acts && acts.localName === 'button' && (acts.type || 'submit') === 'submit' && acts.closest('form')) acts.closest('form').dispatchEvent(new Event_('submit', { bubbles: true, cancelable: true, submitter: acts }));
  }
  showModal() {
    this.set_.back = document.activeElement; this.open = true; modal = this;
    (descendants(this).find((node) => node.canFocus_()) || this).focus();
  }
  close() {
    if (!this.open) return;
    this.open = false; modal = null; active = null;
    if (this.set_.back) this.set_.back.focus();
    later(() => this.dispatchEvent(new Event_('close')));
  }
  getBoundingClientRect() { return { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0, x: 0, y: 0 }; }
  getContext() { return CANVAS; }
  scrollIntoView() {} select() {} setSelectionRange() {} load() {} pause() {} play() { return Promise.resolve(); }
}
['hidden', 'disabled', 'open', 'inert', 'multiple', 'required', 'readOnly', 'controls'].forEach((name) => Object.defineProperty(Element_.prototype, name, {
  get() { return this.hasAttribute(name.toLowerCase()); }, set(on) { this.toggleAttribute(name.toLowerCase(), Boolean(on)); }
}));
Object.entries({ id: 'id', className: 'class', type: 'type', name: 'name', href: 'href', title: 'title', placeholder: 'placeholder', htmlFor: 'for', src: 'src', rel: 'rel', target: 'target', download: 'download', content: 'content', min: 'min', max: 'max', step: 'step' })
  .forEach(([name, attribute]) => Object.defineProperty(Element_.prototype, name, {
    get() { return this.getAttribute(attribute) || ''; }, set(value) { this.setAttribute(attribute, value); }
  }));
['offsetWidth', 'offsetHeight', 'clientWidth', 'clientHeight', 'scrollHeight', 'scrollWidth'].forEach((name) => { Element_.prototype[name] = 0; });

function styles() {
  const own = {};
  return { setProperty: (name, value) => { own[name] = String(value); }, removeProperty: (name) => { delete own[name]; }, getPropertyValue: (name) => own[name] || '' };
}
const CANVAS = new Proxy(function () {}, {
  get: (_, name) => (name === 'data' ? new Uint8ClampedArray(4) : name === 'width' || name === 'height' ? 0 : name === Symbol.toPrimitive ? () => 0 : CANVAS),
  set: () => true, apply: () => CANVAS
});
let lists = new Map(), listed = -1;   // the elements below a node, until the page changes
function descendants(node) {
  if (listed !== changes) { lists = new Map(); listed = changes; }
  if (!lists.has(node)) {
    const all = [];
    (function walk(from) { for (const child of from.childNodes) if (child instanceof Element_) { all.push(child); walk(child); } })(node);
    lists.set(node, all);
  }
  return lists.get(node);
}

const SELECTORS = new Map();
function compile(selector) {
  if (!SELECTORS.has(selector)) SELECTORS.set(selector, split(selector, ',').map((one) => chain(one.trim())).reduce((a, b) => (node) => a(node) || b(node)));
  return SELECTORS.get(selector);
}
function split(text, sign) {
  const parts = ['']; let depth = 0, quoted = '';
  for (const letter of text) {
    if (quoted) { if (letter === quoted) quoted = ''; } else if (letter === '"' || letter === "'") quoted = letter;
    else if (letter === '(' || letter === '[') depth++; else if (letter === ')' || letter === ']') depth--;
    if (letter === sign && !depth && !quoted) parts.push(''); else parts[parts.length - 1] += letter;
  }
  return parts;
}
function chain(selector) {
  const parts = split(selector.replace(/\s*>\s*/g, ' > ').replace(/\s+/g, ' '), ' ').filter(Boolean), last = simple(parts.pop());
  if (!parts.length) return last;
  const direct = parts[parts.length - 1] === '>';
  if (direct) parts.pop();
  const before = chain(parts.join(' '));
  return (node) => {
    if (!last(node)) return false;
    for (let up = node.parentNode; up instanceof Element_; up = direct ? null : up.parentNode) if (before(up)) return true;
    return false;
  };
}
function simple(selector) {
  const tests = [];
  const rest = selector.replace(/^[a-zA-Z][\w-]*|^\*/, (tag) => { if (tag !== '*') tests.push((node) => node.localName === tag); return ''; })
    .replace(/\[([\w-]+)(?:([\^$*~]?)=["']?(.*?)["']?)?\]|:(not|is)\(((?:[^()]|\([^()]*\))*)\)|:(checked|disabled|enabled)|([.#])([\w-]+)/g,
      (_, name, how, value, group, inner, state, sign, word) => {
        if (name) tests.push((node) => { const has = node.getAttribute(name); return has !== null && (value === undefined || (how === '^' ? has.startsWith(value) : how === '$' ? has.endsWith(value) : how === '*' ? has.includes(value) : how === '~' ? has.split(' ').includes(value) : has === value)); });
        else if (group) { const wanted = compile(inner); tests.push((node) => wanted(node) === (group === 'is')); }
        else if (state) tests.push((node) => (state === 'checked' ? node.checked : node.disabled === (state === 'disabled')));
        else tests.push(sign === '#' ? (node) => node.id === word : (node) => node.classList.contains(word));
        return '';
      });
  if (rest) throw new Error('page_fakes.js does not know the selector ' + selector);
  return (node) => tests.every((test) => test(node));
}

function parse(markup, root) {
  const tag = /<!--[\s\S]*?-->|<!doctype[^>]*>|<(\/?)([a-zA-Z][\w-]*)((?:\s+[^\s=>/]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>"']+))?)*)\s*(\/?)>|[^<]+/gi, open = [root];
  for (let found = tag.exec(markup); found; found = tag.exec(markup)) {
    const [text, closing, name, attributes, selfClosing] = found, at = open[open.length - 1];
    if (!name) { if (text[0] !== '<') at.appendChild(new Text_(decode(text))); continue; }
    if (closing) {
      if (at.localName !== name.toLowerCase()) throw new Error('</' + name + '> closes <' + at.localName + (at.id ? ' id="' + at.id + '"' : '') + '>');
      open.pop(); continue;
    }
    const node = new Element_(name.toLowerCase());
    attributes.replace(/([^\s=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|(\S+)))?/g, (_, key, a, b, c) => node.setAttribute(key.toLowerCase(), decode(a ?? b ?? c ?? '')));
    at.appendChild(node);
    if (/^(script|style|textarea|title)$/.test(node.localName)) {
      const end = markup.indexOf('</' + name, tag.lastIndex), raw = markup.slice(tag.lastIndex, end);
      if (raw) node.appendChild(new Text_(/^s/.test(node.localName) ? raw : decode(raw)));
      tag.lastIndex = markup.indexOf('>', end) + 1;
    } else if (!selfClosing && !VOID.includes(node.localName)) open.push(node);
  }
  if (open.length > 1) throw new Error('<' + open[open.length - 1].localName + '> is never closed');
}

// ------------------------------------------------------------------- the window
const top = new Node_();
const document = new Element_('#document');
Object.defineProperties(document, {
  documentElement: { get: () => document.firstElementChild },
  body: { get: () => document.documentElement.children.find((node) => node.localName === 'body') },
  head: { get: () => document.documentElement.firstElementChild },
  activeElement: { get: () => (active && active.isConnected ? active : document.body) }
});
Object.assign(document, {
  visibilityState: 'visible', readyState: 'complete', parentNode: null,
  createElement: (tag) => new Element_(tag.toLowerCase()), createElementNS: (_, tag) => new Element_(tag), createTextNode: (text) => new Text_(text),
  createEvent: () => { const event = new Event_(''); event.initEvent = (type, bubbles) => { event.type = type; event.bubbles = bubbles; }; return event; },
  getElementById(id) { const node = byId.get(id); return node && node.id === id && node.isConnected ? node : descendants(document).find((other) => other.id === id) || null; }
});
// A part that was just hidden keeps the focus until the browser paints again; then nothing has it.
function paint() { if (active && !active.canFocus_()) active = null; }
function isInert(node) { return Boolean((modal && !modal.contains(node)) || node.closest('[inert]')); }
function shows(node) {
  if (!node.isConnected || node.type === 'hidden') return false;
  for (let at = node; at instanceof Element_ && at !== document; at = at.parentNode) {
    if (at.hidden || (at.localName === 'dialog' && !at.open) || (at.classList.contains('view') && !at.classList.contains('active'))) return false;
    if (at.parentNode.localName === 'details' && !at.parentNode.open && at.localName !== 'summary') return false;
  }
  return true;
}
class FormData_ {
  constructor(form) {
    this.pairs = [];
    (form ? form.elements : []).forEach((field) => {
      if (!field.name || field.disabled || field.localName === 'button' || (/^(checkbox|radio)$/.test(field.type) && !field.checked)) return;
      this.pairs.push([field.name, field.value]);
    });
  }
  append(name, value) { this.pairs.push([name, value]); }
  set(name, value) { this.delete(name); this.append(name, value); }
  delete(name) { this.pairs = this.pairs.filter((pair) => pair[0] !== name); }
  get(name) { const found = this.pairs.find((pair) => pair[0] === name); return found ? found[1] : null; }
  [Symbol.iterator]() { return this.pairs[Symbol.iterator](); }
}
function store(start) {
  const kept = new Map(Object.entries(start || {}));
  return { getItem: (key) => (kept.has(key) ? kept.get(key) : null), setItem: (key, value) => { kept.set(key, String(value)); }, removeItem: (key) => { kept.delete(key); } };
}
const RealDate = Date;
class Date_ extends RealDate { constructor(...parts) { if (parts.length) super(...parts); else super(CLOCK); } static now() { return CLOCK; } }

const CALLS = [], SAVED = [], ANSWERS = input.answers;
let onTheWay = 0;   // answers that come before the page can do anything else
async function fetch_(url, options) {
  const [path, query] = String(url).split('?'), { method = 'GET', body } = options || {};
  const form = Object.fromEntries([...new URLSearchParams(query), ...new URLSearchParams(body instanceof Blob ? '' : body)]);
  if (path !== '/status') CALLS.push([path, form, method]);
  onTheWay++; await new Promise(later); onTheWay--; paint();
  const stopped = options && options.signal;
  let answer = ANSWERS[method + ' ' + path in ANSWERS ? method + ' ' + path : path];
  if (Array.isArray(answer)) answer = answer.length > 1 ? answer.shift() : answer[0];
  if (typeof answer === 'function') answer = await answer(form);
  if (answer && answer.$after) await new Promise((done, fail) => {
    provided.setTimeout(done, answer.$after);
    if (stopped) stopped.addEventListener('abort', () => fail(stopped.reason));
  });
  if (!answer || answer instanceof Error) throw answer || new Error('no answer from ' + path);
  const status = answer.$status || 200;
  return { ok: status < 400, status, headers: { get: () => null }, json: async () => JSON.parse(JSON.stringify(answer)), text: async () => JSON.stringify(answer) };
}
const location = { hash: input.hash || '', href: 'http://127.0.0.1:8765/', pathname: '/', search: '', reload: () => { CALLS.push(['reload', {}, '']); } };
const provided = {
  window: globalThis, document, location, fetch: fetch_, FormData: FormData_, Date: Date_, localStorage: store(input.local), sessionStorage: store(input.session),
  history: { replaceState: (_, __, url) => { location.hash = (String(url).match(/#.*/) || [''])[0]; } }, crypto: require('crypto').webcrypto,
  performance: { now: () => CLOCK - Date.parse('2026-12-22T10:00:00') }, innerWidth: 1200, innerHeight: 860, scrollY: 0, devicePixelRatio: 1, scrollTo() {},
  navigator: { language: input.language || 'en-US', languages: [input.language || 'en-US'], userAgent: '', platform: input.platform, sendBeacon: () => true, clipboard: { writeText: async () => {} },
    keyboard: input.layout === null ? undefined : { getLayoutMap: async () => new Map(Object.entries(input.layout)) } },
  matchMedia: (query) => ({ matches: (input.media || []).some((word) => query.includes(word)), addEventListener() {}, addListener() {}, removeEventListener() {} }),
  getComputedStyle: () => new Proxy({}, { get: () => '' }),
  setTimeout: (run, ms, ...rest) => { timers.set(++timerId, { at: CLOCK + (ms || 0), run: () => run(...rest) }); return timerId; },
  setInterval: (run, ms) => { const id = ++timerId, again = () => { timers.set(id, { at: CLOCK + ms, run: () => { again(); run(); } }); }; again(); return id; },
  clearTimeout: (id) => { timers.delete(id); }, clearInterval: (id) => { timers.delete(id); }, requestAnimationFrame: (run) => provided.setTimeout(() => run(provided.performance.now()), 16), cancelAnimationFrame: (id) => { timers.delete(id); },
  addEventListener: (...given) => top.addEventListener(...given), removeEventListener: (...given) => top.removeEventListener(...given),
  // ---------------------------------------------------- the words of a test
  CALLS, SAVED, ANSWERS, shows, wait,
  press(which) { const node = one(which); if (!shows(node) || node.disabled || isInert(node)) throw new Error(which + ' cannot be pressed'); node.focus(); node.click(); return wait(0); },
  give(which, name, type) {   // choose a file
    const node = one(which);
    node.files = [Object.assign(new Blob(['sound'], { type }), { name })];
    node.dispatchEvent(new Event_('change', { bubbles: true }));
    return wait(0);
  },
  write(which, text) { const node = one(which); node.focus(); node.value = text; node.set_.typed = true; node.dispatchEvent(new Event_('input', { bubbles: true, inputType: 'insertText' })); return wait(0); },
  async key(name, more) {
    const node = document.activeElement, init = Object.assign({ key: name, code: name, bubbles: true, cancelable: true, ctrlKey: false, shiftKey: false, altKey: false, metaKey: false }, more);
    if (node.dispatchEvent(new Event_('keydown', init))) {
      if (name === 'Enter' && node.localName === 'input') node.settle_();
      if (name === 'Escape' && modal && modal.getAttribute('closedby') !== 'none') {   // as in Chrome, where a page can keep a dialog open only once
        const kept = !modal.dispatchEvent(new Event_('cancel', { cancelable: !modal.set_.kept }));
        modal.set_.kept = kept;
        if (!kept) modal.close();
      }
      if ((name === 'Enter' || name === ' ') && node.matches('button, summary, a')) node.click();
      if (name === 'Enter' && node.matches('input') && node.closest('form')) node.closest('form').dispatchEvent(new Event_('submit', { bubbles: true, cancelable: true }));
    }
    node.dispatchEvent(new Event_('keyup', init));
    await wait(0);
  },
  text(which) {   // what a person reads there
    const words = (node) => (node instanceof Text_ ? node.data : shows(node) && !node.matches('script, style, select') ? node.childNodes.map(words).join(node.matches('button, p, li, div, h1, h2, h3, dl') ? ' ' : '') + ' '.repeat(node.matches('button, p, li, div, h1, h2, h3, dt, dd, label') ? 1 : 0) : '');
    return words(one(which)).replace(/\s+/g, ' ').trim();
  },
  changed: () => changes,   // how often the page's text or its parts changed so far
  focused: () => document.activeElement.id || document.activeElement.className || document.activeElement.localName
};
function one(which) { const node = typeof which === 'string' ? document.querySelector(which) : which; if (!node) throw new Error('nothing on the page is ' + which); return node; }
async function wait(ms) {
  const end = CLOCK + ms;
  for (;;) {
    do await new Promise(later); while (onTheWay);
    paint();
    const due = [...timers].filter(([, timer]) => timer.at <= end).sort((a, b) => a[1].at - b[1].at || a[0] - b[0])[0];
    if (!due) break;
    timers.delete(due[0]); CLOCK = Math.max(CLOCK, due[1].at); due[1].run();
  }
  CLOCK = end;
}

Object.entries(provided).forEach(([name, value]) => Object.defineProperty(globalThis, name, { value, writable: true, configurable: true }));
process.on('unhandledRejection', (error) => { console.error(error); process.exit(1); });
parse(input.page, document);
if (input.answers_code) vm.runInThisContext(input.answers_code);
vm.runInThisContext(document.querySelectorAll('script').map((node) => node.textContent).join('\n'), { filename: 'setup_template.html' });
vm.runInThisContext('(async function () { var out; await wait(0);\n' + input.steps + '\nreturn out; })', { filename: 'steps.js' })()
  .then((out) => new Promise((done) => process.stdout.write(JSON.stringify(out === undefined ? null : out) + '\n', done)))
  .then(() => process.exit(0), (error) => { console.error(error); process.exit(1); });
