const BINARY = {
  "+": (a, b) => a + b, "-": (a, b) => a - b, "*": (a, b) => a * b, "/": (a, b) => a / b,
  "<": (a, b) => a < b, "<=": (a, b) => a <= b, ">": (a, b) => a > b, ">=": (a, b) => a >= b,
  "===": (a, b) => a === b, "!==": (a, b) => a !== b, "==": (a, b) => a == b, "!=": (a, b) => a != b,
};
const NEAR = { "<": "<=", "<=": "<", ">": ">=", ">=": ">", "===": "!==", "!==": "===", "==": "!=", "!=": "==" };
const MATH = ["+", "-", "*", "/"];
const CALLS = { "Math.floor": ["Math.round", "Math.ceil"], "Math.ceil": ["Math.round", "Math.floor"], "Math.round": ["Math.floor", "Math.ceil"], "Math.min": ["Math.max"], "Math.max": ["Math.min"] };

export function apply([kind, next, at], value, deps) {
  try {
    if (kind === "op") return BINARY[next](deps[0].value, deps[1].value);
    if (kind === "math") return Math[next.slice(5)](...deps.filter((d) => typeof d.value === "number").map((d) => d.value));
    if (kind === "arg") return deps[at ?? 0].value;
    if (kind === "not") return !value;
  } catch { return value; }
  return kind === "value" ? next : value;
}

const operatorOf = (source, [left, right], value) => {
  for (const symbol of Object.keys(BINARY).sort((a, b) => b.length - a.length))
    if (source.includes(symbol) && Object.is(BINARY[symbol](left.value, right.value), value)) return symbol;
  return null;
};

export function* edits({ kind, source }, { value, deps, more }) {
  if (kind === "BinaryExpression" && deps.length === 2) {
    const used = operatorOf(source, deps, value);
    if (used in NEAR) yield [1, ["op", NEAR[used]], `\`${used}\` should be \`${NEAR[used]}\``];
    if (MATH.includes(used)) for (const s of MATH) if (s !== used) yield [2, ["op", s], `\`${used}\` should be \`${s}\``];
  } else if (kind === "MemberExpression") {
    for (const key of more?.keys ?? []) yield [2, ["key", key], `should read \`${key}\``];
  } else if (kind === "CallExpression") {
    const name = source.split("(")[0];
    for (const other of CALLS[name] ?? []) yield [2, ["math", other], `\`${name}\` should be \`${other}\``];
    if (name in CALLS && !name.includes("m")) yield [2, ["arg"], `\`${name}\` changes the value`];
  } else if (kind === "UnaryExpression" && typeof value === "boolean") yield [2, ["not"], "the `!` is backwards"];
  else if (kind === "BooleanLiteral") yield [2, ["value", !value], `\`${value}\` should be \`${!value}\``];
  else if (kind === "NumericLiteral") {
    const tried = new Set([value]);
    for (const n of [value + 1, value - 1, value * 10, value / 10, value * 100, value / 100, 0, 1])
      if (!tried.has(n)) tried.add(n), yield [3, ["value", n], `\`${value}\` should be \`${n}\``];
  }
}
