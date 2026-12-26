"""Small, readable edits: what else could this line have said?"""

import operator

BINARY = {"+": operator.add, "-": operator.sub, "*": operator.mul, "/": operator.truediv, "//": operator.floordiv}
COMPARE = {"<": operator.lt, "<=": operator.le, ">": operator.gt, ">=": operator.ge, "==": operator.eq, "!=": operator.ne}
SWAP_CALLS = {"min": max, "max": min}


def apply(edit, node, value, deps):
    kind, new = edit
    try:
        if kind == "op":
            return BINARY[new](deps[0].value, deps[1].value)
        if kind == "cmp":
            return COMPARE[new](deps[0].value, deps[1].value)
        if kind == "swap":
            return SWAP_CALLS[new](*[d.value for d in deps])
        if kind == "arg":
            return deps[0].value
        if kind == "not":
            return not value
    except Exception:
        return value
    return new if kind == "value" else value


def operator_in(source, table, left, right):
    """The operator used at the top level of `source`, found by evaluating the candidates' text."""
    import ast

    try:
        tree = ast.parse(source.strip(), mode="eval").body
    except SyntaxError:
        symbol = next((s for s in ("//=", "+=", "-=", "*=", "/=") if s in source), None)
        return symbol[:-1] if symbol else None
    names = {"Add": "+", "Sub": "-", "Mult": "*", "Div": "/", "FloorDiv": "//"}
    names |= {"Lt": "<", "LtE": "<=", "Gt": ">", "GtE": ">=", "Eq": "==", "NotEq": "!="}
    if isinstance(tree, ast.BinOp):
        return names.get(type(tree.op).__name__)
    if isinstance(tree, ast.Compare) and len(tree.ops) == 1:
        return names.get(type(tree.ops[0]).__name__)
    return None


def edits(node, event):
    """Yields (cost, edit, description) for one executed expression. Lower cost is tried first."""
    value, deps, kind = event.value, event.deps, node.kind
    if kind == "Compare" and len(deps) == 2:
        used = operator_in(node.source, COMPARE, *[d.value for d in deps])
        near = {"<": "<=", "<=": "<", ">": ">=", ">=": ">", "==": "!=", "!=": "=="}
        for symbol in COMPARE if used else ():
            if symbol != used:
                yield (1 if near[used] == symbol else 3), ("cmp", symbol), f"`{used}` should be `{symbol}`"
    elif kind == "BinOp" and len(deps) == 2:
        used = operator_in(node.source, BINARY, *[d.value for d in deps])
        for symbol in BINARY if used else ():
            if symbol != used:
                yield 2, ("op", symbol), f"`{used}` should be `{symbol}`"
    elif kind == "Subscript" and event.extra:
        for key in event.extra.get("keys", ()):
            yield 2, ("key", key), f"should read `{key}`"
    elif kind == "UnaryOp" and isinstance(value, bool):
        yield 2, ("not", None), "the `not` is backwards"
    elif kind == "Call":
        name = node.source.split("(")[0]
        plain = [d for d in deps if not callable(d.value)]
        if name in SWAP_CALLS and len(plain) == len(deps):
            other = "max" if name == "min" else "min"
            yield 2, ("swap", name), f"`{name}` should be `{other}`"
        if name in ("int", "round", "abs", "math.floor", "math.ceil") and plain and plain[0] is deps[0]:
            yield 2, ("arg", None), f"`{name}()` changes the value"
    elif kind == "Condition":
        yield 2, ("not", None), f"the condition `{node.source}` is the wrong way round"
    elif kind == "Constant" and isinstance(value, bool):
        yield 2, ("value", not value), f"`{value}` should be `{not value}`"
    elif kind == "Constant" and isinstance(value, int | float):
        tried = {value}
        for new in (value + 1, value - 1, value * 10, value / 10, value * 100, value / 100, 0, 1):
            if new not in tried:
                tried.add(new)
                clean = int(new) if isinstance(value, int) and new == int(new) else round(new, 10)
                yield 3, ("value", clean), f"`{value}` should be `{clean}`"
