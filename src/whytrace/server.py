"""ASGI middleware: traces each request and answers "where did this field come from?"."""

import json
import sqlite3
import uuid
from collections import OrderedDict
from urllib.parse import parse_qs

from . import history, sqledit
from .mutate import edits
from .runtime import CURRENT, NODES, PLAIN, Trace


def slice_of(event):
    """Every event this one depends on, nearest first, with the step that led to it."""
    came_from, queue = {id(event): None}, [event]
    for current in queue:
        for dep in current.deps:
            if id(dep) not in came_from:
                came_from[id(dep)] = current
                queue.append(dep)
    return queue, came_from


def short(value):
    text = (
        repr(value)
        if isinstance(value, PLAIN)
        else f"{type(value).__name__}({len(value)})"
        if hasattr(value, "__len__")
        else type(value).__name__
    )
    return text if len(text) <= 80 else text[:77] + "..."


def step(event):
    extra = event.extra or {}
    if "column" in extra or "sql" in extra:
        return {"side": "sql", "source": " ".join(extra["sql"].split()), "value": short(event.value), "column": extra.get("column")}
    node = NODES[event.nid]
    return {"side": "python", "file": node.path, "line": node.line, "source": node.source, "value": short(event.value), "kind": node.kind}


def spine(event, came_from):
    """The path from the clicked field to `event`, one entry per line of code."""
    path = []
    while event is not None:
        if event.nid is not None or event.extra:
            entry = step(event)
            if not path or (entry.get("file"), entry.get("line"), entry["side"]) != (
                path[-1].get("file"),
                path[-1].get("line"),
                path[-1]["side"],
            ):
                path.append(entry)
        event = came_from[id(event)]
    return path[::-1]


class Why:
    """Wrap an ASGI app. Development only: it serves your source lines to the browser."""

    def __init__(self, app, connect=None, keep=300):
        self.app, self.connect, self.keep = app, connect, keep
        self.traces = OrderedDict()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        if scope["path"].startswith("/__why/"):
            return await self.answer(scope, receive, send)
        headers = dict(scope["headers"])
        change = json.loads(headers.get(b"x-why-override", b"{}"))
        if change and scope["method"] != "GET":
            return await self.reply(send, {"error": "changes are only tried on GET requests"}, 400)
        trace = Trace({int(k): tuple(v) for k, v in change.get("py", {}).items()})
        trace.sql, trace.undo, trace.label = change.get("sql", {}), change.get("undo"), f"{scope['method']} {scope['path']}"
        key = uuid.uuid4().hex[:12]
        if not trace.trial:  # a kept trace keeps its connections open, and a trial has locks on them
            self.traces[key] = trace
        while len(self.traces) > self.keep:
            self.traces.popitem(last=False)

        async def tagged(message):
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), (b"x-why-id", key.encode())]
            await send(message)

        token = CURRENT.set(trace)
        try:
            await self.app(scope, receive, tagged)
        except Exception:
            if not change:
                raise
        finally:
            CURRENT.reset(token)

    @staticmethod
    async def reply(send, body, status=200):
        await send({"type": "http.response.start", "status": status, "headers": [(b"content-type", b"application/json")]})
        await send({"type": "http.response.body", "body": json.dumps(body, default=str).encode()})

    async def answer(self, scope, receive, send):
        query = {k: v[0] for k, v in parse_qs(scope["query_string"].decode()).items()}
        trace = self.traces.get(query.get("id"))
        if trace is None or trace.root is None:
            return await self.reply(send, {"error": "no trace for this request"}, 404)
        await self.reply(send, self.explain(trace, json.loads(query.get("path", "[]"))))

    def find(self, trace, path):
        """The event behind a JSON path. Stops at the nearest known container."""
        value, event = trace.root.value, trace.root
        for key in path:
            try:
                event = trace.get(value, key) or trace.origin(value[key]) or event
                value = value[key]
            except (KeyError, IndexError, TypeError):
                break
        return event

    def explain(self, trace, path):
        events, came_from = slice_of(self.find(trace, path))
        found, seen, queries, cells = [], set(), OrderedDict(), []
        for event in events:
            extra = event.extra or {}
            if "sql" in extra:
                queries.setdefault(extra["sql"], event)
                cells.append((extra.get("column"), event))
            if event.nid is None or (event.nid, len(event.deps)) in seen:
                continue
            seen.add((event.nid, len(event.deps)))
            options = [(event, *e) for e in edits(NODES[event.nid], event)]
            for part in event.deps if NODES[event.nid].kind == "BoolOp" else ():
                if part.nid is not None and part.value in (0, 1):
                    options.append((part, 2, ("not", None), f"`{NODES[part.nid].source}` is the wrong way round"))
            for target, cost, edit, text in options:
                change = {"py": {str(target.nid): list(edit)}}
                found.append({"cost": cost, "text": text, "change": change, "path": spine(event, came_from)})
        if self.connect and queries:
            found += self.data_and_sql(queries, cells, came_from)
        unique = {json.dumps(c["change"], default=str): c for c in reversed(found)}
        ranked = sorted(unique.values(), key=lambda c: c["cost"])
        return {"request": trace.label, "chain": self.chain(events, came_from), "candidates": ranked, "events": len(events)}

    @staticmethod
    def chain(events, came_from):
        cells = [e for e in events if e.extra and "sql" in e.extra]
        return spine(cells[0] if cells else events[-1], came_from)

    def data_and_sql(self, queries, cells, came_from):
        db, out = self.connect(), []
        try:
            for sql, event in queries.items():
                path = spine(event, came_from)
                names = sqledit.tables(sql)
                for change in history.changes(db, names) if names else ():
                    same = [e for column, e in cells if column == change["column"]]
                    exact = [e for e in same if e.value == change["new"]]
                    cost = 0 if same else 1
                    who = change["actor"] or "a write outside the app"
                    if change["op"] == "update":
                        cell = f"{change['table']}.{change['column']} (row {change['row']})"
                        text = f"{cell} went from {change['old']!r} to {change['new']!r}, by {who} at {change['at']}"
                    else:
                        text = f"{change['table']} row {change['row']}: {change['op']} by {who} at {change['at']}"
                    out.append(
                        {"cost": cost, "text": text, "change": {"undo": change}, "path": spine((exact or same or [event])[0], came_from)}
                    )
                for cost, new, text in sqledit.edits(sql, lambda t: [r[1] for r in db.execute(f"PRAGMA table_info({history.quote(t)})")]):
                    out.append({"cost": cost, "text": text, "change": {"sql": {sql: new}}, "path": path})
        except sqlite3.OperationalError:
            pass
        finally:
            db.close()
        return out
