import asyncio
import gc
import json
import sqlite3
import textwrap

import pytest

from whytrace import history, sqledit
from whytrace.rewrite import compile_source
from whytrace.runtime import CURRENT, NODES, Trace
from whytrace.server import slice_of


def load(source):
    space = {"__name__": "sample"}
    exec(compile_source(textwrap.dedent(source), "sample.py"), space)
    return space


def run(space, call, *args, overrides=None):
    trace = Trace(overrides)
    token = CURRENT.set(trace)
    try:
        value = space[call](*args)
    finally:
        CURRENT.reset(token)
    return value, trace


def lines(event):
    return {NODES[e.nid].line for e in slice_of(event)[0] if e.nid is not None}


SAMPLES = [
    ("def f(a, b=2, *c, d=4, **e):\n    return a, b, c, d, e", (1, 9, 8), (1, 9, (8,), 4, {})),
    ("def f(n):\n    return [x * y for x in range(n) for y in (1, 2) if x % 2]", (4,), [1, 2, 3, 6]),
    ("def f(n):\n    d = {k: v for k, v in zip('ab', (1, 2))}\n    return {**d, 'c': n}", (3,), {"a": 1, "b": 2, "c": 3}),
    ("def f(n):\n    total = 0\n    while n:\n        total, n = total + n, n - 1\n    return total", (4,), 10),
    (
        "def f(x):\n    try:\n        return 1 / x\n    except ZeroDivisionError as e:\n        return str(e)\n    finally:\n        x = 1",
        (0,),
        "division by zero",
    ),
    (
        "def f(x):\n    match x:\n        case {'a': y} if y > 1:\n            return y\n        case _:\n            return None",
        ({"a": 5},),
        5,
    ),
    (
        "class A:\n    k = 3\n    __p = 1\n    def up(self):\n        self.__p += self.k; return self.__p\ndef f():\n    return A().up()",
        (),
        4,
    ),
    ("def f(s):\n    return f'{s!r:>6}|{s.upper()}' + s[::-1]", ("ab",), "  'ab'|ABba"),
    ("def f(n):\n    def g():\n        nonlocal n\n        n += 1\n        return n\n    return g() + g()", (1,), 5),
    ("def f(xs):\n    a, *b = xs\n    b[0] = c = a\n    return b, c", ([1, 2, 3],), ([1, 3], 1)),
    ("def f(n):\n    if (m := n * 2) > 3:\n        return m\n    return -m", (2,), 4),
    ("def g(n):\n    yield from range(n)\ndef f(n):\n    return sum(g(n)) if n else None", (4,), 6),
]


@pytest.mark.parametrize(("source", "args", "expected"), SAMPLES)
def test_rewriting_does_not_change_results(source, args, expected):
    space = load(source)
    assert space["f"](*args) == expected
    assert run(space, "f", *args)[0] == expected


def test_async_functions():
    space = load("async def g(x):\n    return x + 1\nasync def f(x):\n    return await g(x) * 2")
    assert asyncio.run(space["f"](1)) == 4


def test_value_is_traced_through_calls_and_ifs():
    space = load("""
        RATE = 0.5
        def cut(x):
            return x * RATE
        def f(items):
            total = 0
            unused = 99
            for item in items:
                if item["ok"]:
                    total += item["price"]
            return {"total": cut(total), "other": unused}
    """)
    value, trace = run(space, "f", [{"ok": True, "price": 10}, {"ok": False, "price": 7}])
    assert value["total"] == 5
    assert {2, 4, 6, 9, 10} <= lines(trace.get(value, "total"))
    assert 7 not in lines(trace.get(value, "total"))
    assert lines(trace.get(value, "other")) == {7, 11}


def test_a_skipped_branch_is_part_of_the_reason():
    space = load("""
        def f(x):
            fee = 8
            if x > 100:
                fee = 0
            return fee
    """)
    value, trace = run(space, "f", 50)
    assert value == 8 and 4 in lines(trace.root)


def test_override_changes_one_expression():
    space = load("def f(a, b):\n    return a < b")
    nid = next(i for i, n in enumerate(NODES) if n.source == "a < b")
    assert run(space, "f", 2, 2)[0] is False
    assert run(space, "f", 2, 2, overrides={nid: ("cmp", "<=")})[0] is True


def shop():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.executescript("CREATE TABLE item(id INTEGER PRIMARY KEY, price REAL); INSERT INTO item VALUES (1, 10), (2, 20);")
    history.watch(db)
    return db


def test_sql_cells_keep_their_column():
    space = load("def f(db):\n    return [dict(r) for r in db.execute('SELECT * FROM item')]")
    value, trace = run(space, "f", shop())
    event = trace.get(value[1], "price")
    assert event.value == 20 and event.extra["column"] == "price" and event.extra["index"] == 1


@pytest.mark.parametrize(
    "write", ["UPDATE item SET price = 1 WHERE id = 1", "DELETE FROM item WHERE id = 2", "INSERT INTO item VALUES (3, 5)"]
)
def test_undo_restores_each_kind_of_write(write):
    db = shop()
    before = [tuple(r) for r in db.execute("SELECT * FROM item ORDER BY id")]
    db.execute(write)
    history.undo(db, history.changes(db, ["item"])[0])
    assert [tuple(r) for r in db.execute("SELECT * FROM item ORDER BY id")] == before


def test_sql_edits_are_valid_and_different():
    db = shop()
    sql = "SELECT id, SUM(price) AS s FROM item WHERE price > 5 GROUP BY id ORDER BY s DESC LIMIT 3"
    edits = list(sqledit.edits(sql, lambda t: ["id", "price"]))
    assert len({new for _, new, _ in edits}) > 10
    for _, new, _ in edits:
        assert new != sql
        db.execute(new)


@pytest.fixture
def client(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from shop import db

    monkeypatch.setattr(db, "PATH", tmp_path / "shop.db")
    import server

    server.db.create().close()
    store = server.db.connect()
    history.watch(store)
    store.execute("UPDATE cart_item SET quantity = 14 WHERE id = 3")
    store.commit()
    store.close()
    return TestClient(server.app)


def explain(client, url, path):
    response = client.get(url)
    return client.get("/__why/explain", params={"id": response.headers["x-why-id"], "path": json.dumps(path)}).json()


def test_a_bad_write_is_found_and_never_committed(client):
    answer = explain(client, "/api/cart", ["totals", "items"])
    undo = next(c for c in answer["candidates"] if "undo" in c["change"])
    assert "quantity" in undo["text"] and "4 to 14" in undo["text"]
    fixed = client.get("/api/cart", headers={"x-why-override": json.dumps(undo["change"])}).json()
    assert fixed["totals"]["items"] == 7
    assert client.get("/api/cart").json()["totals"]["items"] == 17


def test_changes_are_only_tried_on_get(client):
    assert client.post("/api/cart", headers={"x-why-override": '{"py": {"1": ["not", null]}}'}).status_code == 400


READS = {
    "with": "with sqlite3.connect(p) as db:\n        return db.execute('SELECT a FROM t').fetchone()[0]",
    "script": "db = sqlite3.connect(p)\n    a = db.execute('SELECT a FROM t').fetchone()[0]\n"
    "    db.executescript('CREATE TABLE IF NOT EXISTS z(q); INSERT INTO z VALUES (1)')\n    db.commit()\n    return a",
    "autocommit": "db = sqlite3.connect(p, isolation_level=None)\n    a = db.execute('SELECT a FROM t').fetchone()[0]\n"
    "    db.execute('INSERT INTO log VALUES (1)')\n    return a",
    "own transaction": "db = sqlite3.connect(p, isolation_level=None)\n    db.execute('BEGIN')\n"
    "    a = db.execute('SELECT a FROM t').fetchone()[0]\n    db.execute('COMMIT')\n    return a",
    "wal": "db = sqlite3.connect(p)\n    db.execute('PRAGMA journal_mode = WAL')\n    db.execute('INSERT INTO log VALUES (1)')\n"
    "    db.commit()\n    return db.execute('SELECT a FROM t').fetchone()[0]",
}


@pytest.mark.parametrize("style", READS)
def test_a_trial_leaves_the_database_as_it_was(tmp_path, style):
    path = str(tmp_path / "t.db")
    db = sqlite3.connect(path)
    db.executescript("CREATE TABLE t(a); CREATE TABLE log(n); INSERT INTO t VALUES (4)")
    history.watch(db)
    db.execute("UPDATE t SET a = 14")
    db.commit()
    before = list(db.iterdump())
    space = load(f"import sqlite3\ndef f(p):\n    {READS[style]}")
    trace = Trace()
    trace.undo, trace.label = history.changes(db, ["t"])[0], "GET /"
    token = CURRENT.set(trace)
    try:
        assert space["f"](path) == 4
    finally:
        CURRENT.reset(token)
    del trace
    gc.collect()
    assert list(db.iterdump()) == before
    db.execute("UPDATE t SET a = 1")
