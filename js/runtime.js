import { apply, edits } from "./mutate.js";
import { openPanel } from "./overlay.js";

export const NODES = [];
const override = (() => {
  try { return JSON.parse(new URLSearchParams(location.search).get("__why") ?? sessionStorage.getItem("__why_frame_" + window.name) ?? "{}"); } catch { return {}; }
})();
if (window.name.startsWith("why-probe")) sessionStorage.setItem("__why_frame_" + window.name, JSON.stringify(override));

const objects = new WeakMap(), items = new WeakMap(), apiPath = new WeakMap(), extra = new WeakMap();
const setters = new WeakMap(), tags = new Map();
let returned = null, pending = null, order = 0, tagCount = 0;

const isObject = (v) => (typeof v === "object" && v !== null) || typeof v === "function";
const event = (nid, value, deps = [], more) => {
  const e = { nid, value, deps, more, order: ++order };
  if (isObject(value) && !objects.has(value)) objects.set(value, e);
  return e;
};
const put = (owner, key, e) => {
  if (!e || !isObject(owner)) return;
  if (!items.has(owner)) items.set(owner, new Map());
  items.get(owner).set(String(key), e);
};
const get = (owner, key) => {
  if (!isObject(owner)) return null;
  const known = items.get(owner)?.get(String(key));
  if (known) return known;
  const api = apiPath.get(owner);
  if (!api || !Object.hasOwn(owner, key)) return null;
  const step = Array.isArray(owner) ? Number(key) : key;
  const e = event(null, owner[key], [], { api: { id: api.id, url: api.url, path: [...api.path, step] } });
  put(owner, key, e);
  return e;
};
const origin = (v) => (isObject(v) ? objects.get(v) ?? null : null);

const registerJson = (value, api) => {
  if (!isObject(value)) return;
  apiPath.set(value, api);
  objects.set(value, event(null, value, [], { api }));
  for (const [key, child] of Object.entries(value)) registerJson(child, { ...api, path: [...api.path, Array.isArray(value) ? Number(key) : key] });
};

const realFetch = window.fetch;
window.fetch = async (input, init = {}) => {
  const url = typeof input === "string" ? input : input.url;
  const local = new URL(url, location.href).origin === location.origin;
  const headers = new Headers(init.headers ?? input.headers);
  if (local && (override.py || override.sql || override.undo)) headers.set("x-why-override", JSON.stringify(override));
  const response = await realFetch(input, { ...init, headers });
  const id = response.headers.get("x-why-id");
  if (!response.ok && window.name.startsWith("why-probe")) window.__whyFailed = true;
  if (id) {
    const json = response.json.bind(response);
    response.json = async () => {
      const body = await json();
      registerJson(body, { id, url, path: [] });
      return body;
    };
  }
  return response;
};

class Frame {
  constructor(parent, args) {
    Object.assign(this, { parent, args, names: new Map(), stack: [[]], conds: [] });
  }
  child() {
    const frame = new Frame(this, pending);
    pending = null;
    return frame;
  }
  enter() {
    return this.stack.push([]) - 1;
  }
  close(depth) {
    const deps = this.stack[depth] ?? [];
    this.stack.length = depth;
    return deps;
  }
  push(e) {
    this.stack.at(-1).push(e);
    return e;
  }
  top() {
    return this.stack.at(-1).at(-1) ?? null;
  }
  leave(nid, depth, value) {
    let deps = this.close(depth);
    nid += this.base;
    const node = NODES[nid];
    if (nid in (override.js ?? {})) value = apply(override.js[nid], value, deps);
    if (node.kind === "CallExpression") {
      pending = null;
      if (returned && returned.value === value) deps = [returned];
      else this.library(value, deps);
      returned = null;
      if (Array.isArray(value) && typeof value[1] === "function" && /^(React\.)?useState\b/.test(node.source)) {
        const known = setters.get(value[1]);
        setters.set(value[1], known ?? { event: deps.at(-1) ?? null });
        put(value, 0, setters.get(value[1]).event);
      }
    } else if (node.kind === "ArrayExpression" && deps.length === value.length) deps.forEach((d, i) => put(value, i, d));
    else if (node.kind === "ObjectExpression") {
      let i = 0;
      for (const key of Object.keys(value)) {
        const j = deps.findIndex((d, n) => n >= i && Object.is(d.value, value[key]));
        if (j >= 0) put(value, key, deps[(i = j + 1) - 1]);
        else for (const d of deps) if (isObject(d.value) && Object.is(d.value[key], value[key])) put(value, key, get(d.value, key) ?? d);
      }
    }
    this.push(event(nid, value, deps));
    return value;
  }
  library(value, deps) {
    if (!Array.isArray(value)) return;
    for (const { value: source } of deps) {
      if (!Array.isArray(source) || source === value) continue;
      value.forEach((v, i) => {
        const at = isObject(v) ? source.indexOf(v) : -1;
        if (at >= 0) put(value, i, get(source, at));
      });
    }
  }
  call(fn, ...args) {
    return this.run(fn, undefined, args);
  }
  method(owner, name, ...args) {
    const value = this.run(owner[name], owner, args);
    if (Array.isArray(owner) && ["push", "unshift", "splice"].includes(name)) extra.set(owner, [...(extra.get(owner) ?? []), ...this.stack.at(-1).slice(-args.length)]);
    return value;
  }
  run(fn, self, args) {
    returned = null;
    const mine = this.stack.at(-1).slice(args.length ? -args.length : Infinity);
    const state = isObject(fn) && setters.get(fn);
    if (state) {
      if (typeof args[0] === "function") {
        const update = args[0];
        args = [(old) => {
          const next = update(old);
          state.event = returned?.value === next ? returned : mine[0];
          return next;
        }];
      } else state.event = mine[0] ?? null;
    }
    pending = mine;
    try {
      return fn.apply(self, args);
    } finally {
      pending = null;
    }
  }
  name(nid, name, value) {
    let frame = this, found;
    while (frame && !(found = frame.names.get(name))) frame = frame.parent;
    found ??= origin(value);
    nid += this.base;
    if (nid in (override.js ?? {})) value = apply(override.js[nid], value, []);
    this.push(event(nid, value, [...(found ? [found] : []), ...(isObject(value) ? extra.get(value) ?? [] : [])]));
    return value;
  }
  item(nid, depth, owner, key) {
    nid += this.base;
    const edit = override.js?.[nid];
    if (edit?.[0] === "key") key = edit[1];
    const value = owner[key];
    const deps = this.close(depth), found = typeof value === "function" ? null : get(owner, key);
    const same = (v) => (typeof value === "number" || value == null ? typeof v === "number" : typeof v === typeof value);
    const keys = isObject(owner) && !Array.isArray(owner) && !isObject(value) ? Object.keys(owner).filter((k) => k !== key && same(owner[k])) : [];
    this.push(event(nid, value, found ? [found, ...deps.filter((d) => d.value !== owner)] : deps, { keys }));
    return value;
  }
  set(names, value) {
    const e = this.top();
    this.bindNames(names, value, this.conds.length ? event(e?.nid ?? null, value, [...(e ? [e] : []), ...this.conds.slice(-4)]) : e);
    return value;
  }
  bindNames(names, value, e) {
    if (names === null) return;
    if (typeof names === "string") return void (e && this.names.set(names, e));
    for (const [key, inner] of Object.entries(names)) {
      const part = isObject(value) ? value[key] : undefined;
      this.bindNames(inner, part, get(value, key) ?? origin(part) ?? e);
    }
  }
  store(value, owner, key) {
    owner[key] = value;
    put(owner, key, this.stack.at(-1).findLast((d) => Object.is(d.value, value)));
    return value;
  }
  ret(value) {
    const e = this.top();
    returned = event(e?.nid ?? null, value, [...(e ? [e] : []), ...this.conds.slice(-4)]);
    return value;
  }
  cond(value) {
    const e = this.top();
    if (e) this.conds.push(e);
    return value;
  }
  *iter(iterable, names) {
    const source = this.top();
    let i = 0;
    for (const value of iterable) {
      this.bindNames(names, value, (Array.isArray(iterable) ? get(iterable, i) : null) ?? origin(value) ?? source);
      i++;
      yield value;
    }
  }
  bind(index, names, value, locals) {
    const args = this.args ?? [];
    const probe = typeof names === "string" ? locals[names] : value;
    let e = args.find((a) => Object.is(a.value, probe)) ?? null;
    if (!e && index === 0 && returned && Object.is(returned.value, probe)) e = returned;
    e ??= origin(probe) ?? (args.length ? event(null, probe, args) : null);
    if (typeof names === "string") return this.bindNames(names, probe, e);
    const find = (pattern, owner) => {
      for (const [key, inner] of Object.entries(pattern ?? {})) {
        const part = isObject(owner) ? owner[key] : undefined;
        if (typeof inner === "string") {
          const local = locals[inner];
          const hit = (owner && get(owner, key)) || origin(local) || e;
          if (hit) this.names.set(inner, hit);
        } else find(inner, part);
      }
    };
    find(names, value);
  }
  prop(name, value) {
    const e = this.top();
    if (e) e.more = { ...e.more, prop: name };
    return value;
  }
  shown(value) {
    const e = this.top();
    if (e && !isObject(value)) e.more = { ...e.more, shown: true };
    return value;
  }
  tag() {
    this.lastTag = ++tagCount;
    return tagCount;
  }
  element(nid, depth, value) {
    const deps = this.close(depth);
    const tag = value.props["data-why"];
    if (tag) {
      tags.set(tag, deps.filter((d) => d.more?.shown));
      if (tags.size > 20000) tags.delete(tags.keys().next().value);
    }
    for (const d of deps) if (d.more?.prop) put(value.props, d.more.prop, d);
    this.push(event(nid + this.base, value, deps));
    return value;
  }
}

export function moduleFrame(file, nodes) {
  const base = NODES.length;
  for (const [line, kind, source] of nodes) NODES.push({ file, line, kind, source });
  const frame = new Frame(null, null);
  Object.defineProperty(frame, "base", { value: base });
  frame.child = function () {
    const inner = Frame.prototype.child.call(this);
    Object.defineProperty(inner, "base", { value: base });
    Object.defineProperty(inner, "child", { value: frame.child });
    return inner;
  };
  return frame;
}

/** Everything the text of `element` was computed from. */
export function trace(element) {
  const start = tags.get(Number(element.dataset.why)) ?? [];
  const from = new Map(start.map((e) => [e, null])), queue = [...start];
  for (const e of queue) for (const d of e.deps) if (!from.has(d)) from.set(d, e), queue.push(d);
  const spine = (e) => {
    const path = [];
    for (; e; e = from.get(e)) {
      if (e.nid === null) continue;
      const { file, line, source, kind } = NODES[e.nid];
      if (kind !== "JSX" && !(path.at(-1)?.file === file && path.at(-1)?.line === line)) path.push({ side: "browser", file, line, source, value: brief(e.value) });
    }
    return path.reverse();
  };
  const candidates = [], seen = new Set();
  for (const e of queue) {
    if (e.nid === null || seen.has(e.nid)) continue;
    seen.add(e.nid);
    for (const [cost, edit, text] of edits(NODES[e.nid], e)) candidates.push({ cost, text, change: { js: { [e.nid]: edit } }, path: spine(e) });
  }
  const sources = queue.filter((e) => e.more?.api).map((e) => ({ ...e.more.api, before: spine(from.get(e)) }));
  const longest = sources.filter((s) => !sources.some((o) => o !== s && o.id === s.id && o.path.length > s.path.length && s.path.every((p, i) => p === o.path[i])));
  return { candidates, sources: longest, chain: spine(queue.at(-1)) };
}

const brief = (v) => (isObject(v) ? (Array.isArray(v) ? `Array(${v.length})` : "Object") : JSON.stringify(v) ?? "undefined");

if (!window.name.startsWith("why-probe")) {
  window.addEventListener("click", (e) => {
    const element = e.altKey && e.target.closest("[data-why]");
    if (!element) return;
    e.preventDefault();
    e.stopPropagation();
    openPanel(element, trace);
  }, true);
}
window.__why = { trace, NODES };
