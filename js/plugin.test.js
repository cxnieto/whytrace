import assert from "node:assert/strict";
import { test } from "node:test";
import { transformSync } from "@babel/core";
import jsx from "@babel/plugin-syntax-jsx";
import { apply, edits } from "./mutate.js";
import plugin from "./plugin.js";

const passthrough = {
  child: () => passthrough, enter: () => 0, leave: (_n, _d, v) => v, call: (f, ...a) => f(...a), method: (o, k, ...a) => o[k](...a),
  name: (_n, _k, v) => v, item: (_n, _d, o, k) => o[k], set: (_n, v) => v, store: (v, o, k) => (o[k] = v), ret: (v) => v, cond: (v) => v,
  iter: (it) => it, bind() {},
};
const run = (source) => {
  const { code } = transformSync(source, { configFile: false, babelrc: false, plugins: [jsx, [plugin, { file: "a.js" }]] });
  return new Function("_whyModule", code.replace(/^import .*$/m, "") + "\nreturn f();")(() => passthrough);
};

for (const [source, expected] of [
  ["const f = () => { const { a, b: [c] } = { a: 1, b: [2] }; return a + c; };", 3],
  ["function f() { let t = 0; for (const x of [1, 2, 3]) if (x > 1) t += x; return t; }", 5],
  ["const f = () => [3, 1, 2].map((x) => x * 2).filter((x) => x > 2).reduce((a, b) => a + b, 0);", 10],
  ["class A { #p = 1; up() { this.q = this.#p + 1; return this.q; } } const f = () => new A().up();", 2],
  ["const f = () => { const o = { n: 1, get() { return this.n; } }; o.n++; return `${o?.get()}!`; };", "2!"],
  ["const f = () => { let i = 0; while (i < 3) { i++; if (i === 2) break; } return typeof i + i; };", "number2"],
])
  test(`keeps the result of ${source.slice(0, 50)}`, () => assert.equal(run(source), expected));

test("edits are tried from the operator that was used", () => {
  const event = { value: false, deps: [{ value: 5 }, { value: 5 }] };
  const [first] = edits({ kind: "BinaryExpression", source: "a < b" }, event);
  assert.deepEqual(first[1], ["op", "<="]);
  assert.equal(apply(first[1], false, event.deps), true);
});
