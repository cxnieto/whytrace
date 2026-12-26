"""Small edits to a SELECT, for bugs that live in the query."""

import sqlglot
from sqlglot import exp

COMPARE = {exp.LT: [exp.LTE], exp.LTE: [exp.LT], exp.GT: [exp.GTE], exp.GTE: [exp.GT], exp.EQ: [exp.NEQ], exp.NEQ: [exp.EQ]}
MATH = (exp.Add, exp.Sub, exp.Mul, exp.Div)
AGGREGATES = (exp.Sum, exp.Avg, exp.Max, exp.Min)


def parse(sql):
    try:
        return sqlglot.parse_one(sql, read="sqlite")
    except sqlglot.errors.SqlglotError:
        return None


def tables(sql):
    tree = parse(sql)
    return sorted({t.name for t in tree.find_all(exp.Table)}) if tree else []


def edits(sql, columns_of):
    """Yields (cost, new_sql, description). `columns_of(table)` lists a table's columns."""
    tree = parse(sql)
    if not isinstance(tree, exp.Select):
        return
    nodes = list(tree.walk())

    def variant(index, change):
        copy = tree.copy()
        node = list(copy.walk())[index]
        new = change(node)
        if new is not None and new is not node:
            node.replace(new)
        return copy.sql(dialect="sqlite")

    known = {c for t in tree.find_all(exp.Table) for c in columns_of(t.name)}
    for i, node in enumerate(nodes):
        text = node.sql(dialect="sqlite")
        for other in COMPARE.get(type(node), ()):
            if not isinstance(node.parent, exp.Join):
                new = variant(i, lambda n, o=other: o(this=n.this.copy(), expression=n.expression.copy()))
                yield 1, new, f"`{text}`: wrong comparison"
        if isinstance(node, MATH):
            for other in MATH:
                if not isinstance(node, other):
                    new = variant(i, lambda n, o=other: o(this=n.this.copy(), expression=n.expression.copy()))
                    yield 2, new, f"`{text}`: wrong operator"
        if isinstance(node, AGGREGATES):
            for other in AGGREGATES:
                if not isinstance(node, other):
                    new = variant(i, lambda n, o=other: o(this=n.this.copy()))
                    yield 2, new, f"`{text}` should be `{other.__name__.upper()}`"
            for column in sorted(known):
                factor = exp.column(column)
                if column not in {c.name for c in node.find_all(exp.Column)}:
                    new = variant(i, lambda n, f=factor: type(n)(this=exp.Mul(this=n.this.copy(), expression=f.copy())))
                    yield 3, new, f"`{text}` ignores `{column}`"
        if isinstance(node, exp.Ordered):
            new = variant(i, lambda n: exp.Ordered(this=n.this.copy(), desc=not n.args.get("desc")))
            yield 1, new, f"`ORDER BY {text}` is backwards"
        if isinstance(node, exp.Join) and node.args.get("on"):
            side = None if node.side else "LEFT"
            new = variant(i, lambda n, s=side: exp.Join(this=n.this.copy(), on=n.args["on"].copy(), side=s))
            yield 2, new, f"`{text}` should be {'a LEFT JOIN' if side else 'an inner JOIN'}"
        if isinstance(node, exp.Column) and not node.find_ancestor(exp.Join):
            for column in sorted(known - {node.name}):
                new = variant(i, lambda n, c=column: exp.column(c, table=n.table or None))
                yield 3, new, f"`{text}` should be `{column}`"
        if isinstance(node, exp.Literal) and not node.is_string and node.is_int:
            for value in (int(node.this) + 1, int(node.this) - 1):
                if value >= 0:
                    around = node.parent.sql(dialect="sqlite")
                    new = variant(i, lambda n, v=value: exp.Literal.number(v))
                    yield 3, new, f"`{around}`: `{text}` should be `{value}`"
    where = tree.args.get("where")
    if where:
        parts = list(where.this.flatten()) if isinstance(where.this, exp.And) else [where.this]
        for i, part in enumerate(parts):
            rest = [p.copy() for j, p in enumerate(parts) if j != i]
            copy = tree.copy()
            copy.set("where", exp.Where(this=exp.and_(*rest)) if rest else None)
            yield 3, copy.sql(dialect="sqlite"), f"the filter `{part.sql(dialect='sqlite')}` should not be there"
