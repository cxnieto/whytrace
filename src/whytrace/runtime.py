"""Records where every value came from while a traced module runs."""

import contextlib
import contextvars
import operator
import sqlite3
from collections import namedtuple

from . import history
from .mutate import apply

Node = namedtuple("Node", "path line col kind source")
NODES = []
CURRENT = contextvars.ContextVar("why_trace", default=None)
LIMIT = 400_000
MUTATORS = {"append", "add", "extend", "insert", "update", "pop", "remove", "clear", "sort", "reverse", "setdefault"}
CONTROL = ("BEGIN", "COMMIT", "END", "ROLLBACK")
PLAIN = (int, float, str, bytes, bool, type(None), complex)


class Event:
    __slots__ = ("nid", "value", "deps", "extra", "order")

    def __init__(self, nid, value, deps=(), extra=None, order=0):
        self.nid, self.value, self.deps, self.extra, self.order = nid, value, deps, extra, order


class Trace:
    def __init__(self, overrides=None):
        self.overrides = overrides or {}
        self.count = 0
        self.items, self.objects, self.extra, self.cursors = {}, {}, {}, {}
        self.pending = self.returned = self.root = self.last = None
        self.alive = []
        self.sql, self.undo, self.label = {}, None, None

    @property
    def trial(self):
        """A request repeated with an edit. Nothing that it writes may stay."""
        return bool(self.overrides or self.sql or self.undo)

    def event(self, nid, value, deps=(), extra=None):
        self.count += 1
        event = Event(nid, value, deps if self.count < LIMIT else (), extra, 0 if STATIC in (None, self) else self.count)
        if not isinstance(value, PLAIN):
            self.objects.setdefault(id(value), event)
        self.last = event
        return event

    def put(self, owner, key, event):
        self.alive.append(owner)
        self.items[id(owner), key] = event

    def get(self, owner, key):
        try:
            found = self.items.get((id(owner), key))
        except TypeError:
            return None
        if found is None and STATIC is not self:
            found = STATIC.items.get((id(owner), key))
        return found

    def origin(self, value):
        return None if isinstance(value, PLAIN) else self.objects.get(id(value)) or STATIC.objects.get(id(value))


def statements(script):
    """The statements of a script, without the ones that open or close a transaction."""
    text = ""
    for piece in script.split(";"):
        text += piece + ";"
        if sqlite3.complete_statement(text):
            if text.strip(" \n\t;") and not text.lstrip().upper().startswith(CONTROL):
                yield text
            text = ""
    if text.strip(" \n\t;"):
        yield text


STATIC = None
STATIC = Trace()


class Frame:
    __slots__ = ("trace", "names", "parent", "stack", "conds", "elts", "args", "kept")

    def __init__(self, trace, parent=None, args=None):
        self.trace, self.parent, self.args = trace, parent, args
        self.names, self.stack, self.conds, self.elts, self.kept = {}, [[]], {}, {}, None

    def child(self, local=None):
        trace = CURRENT.get()
        if trace is None:
            return OFF
        frame = Frame(trace, self, trace.pending)
        trace.pending = None
        for name, value in (local or {}).items():
            frame.bind(name, value)
        return frame

    def enter(self, nid=None):
        if nid is not None:
            self.elts[nid] = []
        self.stack.append([])
        return len(self.stack) - 1

    def close(self, depth):
        deps = self.stack[depth] if depth < len(self.stack) else []
        del self.stack[depth:]
        return deps

    def push(self, event):
        self.stack[-1].append(event)
        return event

    def top(self):
        return self.stack[-1][-1] if self.stack[-1] else None

    def leave(self, nid, depth, value):
        trace, deps, node = self.trace, self.close(depth), NODES[nid]
        if nid in trace.overrides:
            value = apply(trace.overrides[nid], node, value, deps)
        kind, extra = node.kind, None
        if kind == "Call":
            returned, trace.returned, trace.pending = trace.returned, None, None
            if returned and returned.value is value:
                deps = [returned]
            else:
                extra = self.library_call(value, deps)
        event = trace.event(nid, value, deps, extra)
        if kind in ("List", "Tuple") and len(deps) == len(value):
            for i, dep in enumerate(deps):
                trace.put(value, i, dep)
        elif kind == "Dict":
            self.dict_items(value, deps)
        elif kind == "ListComp" and len(self.elts[nid]) == len(value):
            for i, dep in enumerate(self.elts[nid]):
                trace.put(value, i, dep)
        elif kind == "DictComp" and len(self.elts[nid]) == len(value):
            for key, dep in zip(value, self.elts[nid], strict=True):
                trace.put(value, key, dep)
        self.push(event)
        return value

    def dict_items(self, value, deps):
        for i, dep in enumerate(deps):
            if isinstance(dep.value, dict) and not (i and deps[i - 1].value in value.keys()):
                for key in dep.value:
                    if key in value:
                        self.trace.put(value, key, self.trace.get(dep.value, key) or dep)
            elif i + 1 < len(deps) and isinstance(dep.value, PLAIN) and dep.value in value:
                if value[dep.value] is deps[i + 1].value:
                    self.trace.put(value, dep.value, deps[i + 1])

    def library_call(self, value, deps):
        trace, func = self.trace, self.kept
        owner, name = getattr(func, "__self__", None), getattr(func, "__name__", "")
        if isinstance(owner, sqlite3.Connection | sqlite3.Cursor):
            return self.database_call(owner, name, value, deps)
        if isinstance(owner, list | dict | set) and name in MUTATORS:
            args = [d for d in deps if d.value is not owner and d.value is not func]
            if name == "append" and args:
                trace.put(owner, len(owner) - 1, args[-1])
            trace.extra.setdefault(id(owner), []).extend(args)
        if type(value) is dict:
            sources = [d.value for d in deps if isinstance(d.value, dict | sqlite3.Row)]
            for key in value:
                for source in sources:
                    if key in source.keys():
                        trace.put(value, key, self.cell(source, key) or trace.origin(source))
        elif type(value) in (list, tuple):
            for source in (d.value for d in deps if type(d.value) in (list, tuple)):
                if value is not source:
                    places = {id(v): i for i, v in enumerate(source)}
                    for i, v in enumerate(value):
                        if id(v) in places and trace.get(source, places[id(v)]):
                            trace.put(value, i, trace.get(source, places[id(v)]))
        if isinstance(owner, dict) and name in ("get", "pop", "setdefault") and deps:
            for d in deps:
                hit = isinstance(d.value, PLAIN) and trace.get(owner, d.value)
                if hit and hit.value is value:
                    deps.append(hit)
                    break
        return {"owner": owner, "name": name} if isinstance(owner, dict) else None

    def database_call(self, owner, name, value, deps):
        trace = self.trace
        if name.startswith("execute") and isinstance(value, sqlite3.Cursor):
            sql = next((d.value for d in deps if isinstance(d.value, str)), "")
            params = next((d.value for d in deps if isinstance(d.value, tuple | list | dict)), ())
            columns = [c[0] for c in value.description or ()]
            trace.cursors[id(value)] = {"sql": sql, "params": params, "columns": columns, "next": 0, "deps": list(deps)}
            trace.alive.append(value)
            return {"sql": sql}
        cursor = trace.cursors.get(id(owner))
        if cursor and name.startswith("fetch"):
            for row in value if isinstance(value, list) else [value]:
                if row is not None:
                    self.row(cursor, row)
            return {"sql": cursor["sql"]}
        return None

    def row(self, cursor, row):
        extra = {k: cursor[k] for k in ("sql", "params", "columns")} | {"index": cursor["next"]}
        cursor["next"] += 1
        event = Event(None, row, cursor["deps"], extra, self.trace.count)
        self.trace.objects[id(row)] = event
        self.trace.alive.append(row)
        return event

    def cell(self, owner, key):
        known = self.trace.get(owner, key)
        if known or isinstance(key, slice):
            return known
        row = self.trace.origin(owner)
        if row and row.extra and "index" in row.extra and not isinstance(owner, dict):
            columns = row.extra["columns"]
            column = columns[key] if isinstance(key, int) else key
            event = Event(None, owner[key], row.deps, row.extra | {"column": column}, self.trace.count)
            self.trace.put(owner, key, event)
            return event
        return None

    def call(self, func, /, *args, **kwargs):
        trace = self.trace
        trace.returned = None
        trace.pending = list(self.stack[-1])
        owner = getattr(func, "__self__", None)
        try:
            if isinstance(owner, sqlite3.Connection | sqlite3.Cursor):
                args = self.before_query(owner, func.__name__, args)
            result = func(*args, **kwargs) if args is not None else None
        finally:
            trace.pending = None
        self.kept = func
        return result

    def before_query(self, owner, name, args):
        """Applies the edit under test: another query, or one write undone. A trial is never committed."""
        trace, db = self.trace, owner if isinstance(owner, sqlite3.Connection) else owner.connection
        if trace.trial and name == "commit":
            return None
        if trace.trial and name == "rollback":
            trace.items.pop(id(db), None)
        if not name.startswith("execute") or not args:
            return args
        word = args[0].lstrip()[:8].upper()
        if trace.trial and word.startswith(CONTROL) and name == "execute":
            return ("SELECT 1 WHERE 0",)
        if trace.trial and id(db) not in trace.items and not word.startswith("PRAGMA"):
            trace.items[id(db)] = db
            db.execute("BEGIN") if not db.in_transaction else None
            if trace.undo:
                history.undo(db, trace.undo)
        if trace.label and not word.startswith("SELECT"):
            with contextlib.suppress(sqlite3.OperationalError):
                db.execute("UPDATE _why_actor SET name = ?", (trace.label,))
        if trace.trial and name == "executescript":
            for statement in statements(args[0]):
                db.execute(statement)
            return None
        return (trace.sql.get(args[0], args[0]), *args[1:])

    def context(self, value):
        """`with db:` commits when it ends, so a trial gets the connection without that."""
        return contextlib.nullcontext(value) if self.trace.trial and isinstance(value, sqlite3.Connection) else value

    def name(self, nid, name, value):
        frame, found = self, None
        while frame and found is None:
            found, frame = frame.names.get(name), frame.parent
        trace = self.trace
        found = found or trace.origin(value)
        if found and found.nid in trace.overrides and not found.order:
            value = apply(trace.overrides[found.nid], NODES[found.nid], value, found.deps)
        if nid in trace.overrides:
            value = apply(trace.overrides[nid], NODES[nid], value, [])
        deps = [found] if found else []
        deps += trace.extra.get(id(value), []) if not isinstance(value, PLAIN) else []
        self.push(trace.event(nid, value, deps))
        return value

    def attr(self, nid, depth, owner, name):
        value, trace = getattr(owner, name), self.trace
        deps = self.close(depth)
        found = trace.get(owner, "." + name) if not callable(value) else None
        if nid in trace.overrides:
            value = apply(trace.overrides[nid], NODES[nid], value, deps)
        self.push(trace.event(nid, value, [found] if found else deps))
        return value

    def item(self, nid, depth, owner, key):
        trace = self.trace
        if nid in trace.overrides and trace.overrides[nid][0] == "key":
            key = trace.overrides[nid][1]
        value = owner[key]
        deps, found = self.close(depth), None
        flipped = not value if trace.overrides.get(nid, ("",))[0] == "not" else None
        position = key + len(owner) if isinstance(key, int) and key < 0 and hasattr(owner, "__len__") else key
        found = self.cell(owner, position)
        if isinstance(key, slice) and type(value) is list:
            for i, j in enumerate(range(*key.indices(len(owner)))):
                if trace.get(owner, j):
                    trace.put(value, i, trace.get(owner, j))
        if found and found.value is value:
            deps = [found, *[d for d in deps if d.value is not owner]]
        value = value if flipped is None else flipped
        self.push(trace.event(nid, value, deps, {"keys": self.siblings(owner, key, value)}))
        return value

    @staticmethod
    def siblings(owner, key, value):
        if not isinstance(owner, dict | sqlite3.Row) or not isinstance(key, str):
            return ()
        number = isinstance(value, int | float | type(None)) and not isinstance(value, bool)
        same = (lambda v: isinstance(v, int | float) and not isinstance(v, bool)) if number else (lambda v: type(v) is type(value))
        return tuple(k for k in owner.keys() if k != key and same(owner[k]))

    def aug(self, nid, depth, left, right, op):
        table = {"Add": "iadd", "Sub": "isub", "Mult": "imul", "Div": "itruediv", "FloorDiv": "ifloordiv", "Mod": "imod"}
        table |= {"Pow": "ipow", "BitOr": "ior", "BitAnd": "iand", "BitXor": "ixor", "LShift": "ilshift", "RShift": "irshift"}
        return self.leave(nid, depth, getattr(operator, table.get(op, "imatmul"))(left, right))

    def controlled(self, controls):
        return [self.conds[c] for c in controls if c in self.conds]

    def set(self, names, value, controls):
        event = self.top()
        self.bind_names(names, value, event, self.controlled(controls))
        return value

    def bind_names(self, names, value, event, controls=()):
        if isinstance(names, str):
            if event is None or controls:
                event = self.trace.event(event.nid if event else None, value, [*([event] if event else []), *controls])
            self.names[names] = event
        elif names:
            for i, name in enumerate(names):
                part = value[i] if isinstance(value, list | tuple) and i < len(value) else None
                found = self.trace.get(value, i) or self.trace.origin(part) or event
                self.bind_names(name, part, found, controls)

    def keep(self, value):
        self.kept = self.top()
        return value

    def again(self, value):
        if self.kept:
            self.push(self.kept)
        return value

    def alias(self, name, value):
        self.names[name] = self.trace.origin(value) or self.top()

    def setattr(self, value, owner, name, controls):
        setattr(owner, name, value)
        self.stored(value, owner, "." + name, controls)

    def setitem(self, value, owner, key, controls):
        owner[key] = value
        try:
            hash(key)
        except TypeError:
            return
        self.stored(value, owner, key, controls)

    def stored(self, value, owner, key, controls):
        event = next((e for e in reversed(self.stack[0]) if e.value is value), None)
        controls = self.controlled(controls)
        if controls or not event:
            event = self.trace.event(event.nid if event else None, value, [*([event] if event else []), *controls])
        self.trace.put(owner, key, event)

    def ret(self, value, controls):
        event = self.top()
        controls = self.controlled(controls)
        if event is None or controls:
            event = self.trace.event(event.nid if event else None, value, [*([event] if event else []), *controls])
        self.trace.returned = event
        self.trace.root = event
        return value

    def cond(self, nid, value):
        value = not value if nid in self.trace.overrides else value
        self.conds[nid] = self.trace.event(nid, bool(value), [self.top()] if self.top() else [])
        return value

    def maybe(self, nid, names, objects):
        condition = self.conds.get(nid)
        if condition is None:
            return
        for name in names:
            old = self.names.get(name)
            if old and condition not in old.deps:
                self.names[name] = self.trace.event(old.nid, old.value, [old, condition])
        for name in objects:
            old = self.names.get(name)
            if old and isinstance(old.value, list | dict | set):
                self.trace.extra.setdefault(id(old.value), []).append(condition)

    def caught(self, nid):
        self.conds[nid] = self.trace.event(nid, None, [self.trace.last] if self.trace.last else [])

    def elt(self, nid, value):
        self.elts[nid].append(self.top())
        return value

    def iter(self, iterable, names):
        source, trace = self.top(), self.trace
        cursor = trace.cursors.get(id(iterable))
        view = source.extra if source and isinstance(source.extra, dict) and "owner" in source.extra else None
        for i, value in enumerate(iterable):
            if cursor:
                self.row(cursor, value)
            event = trace.get(iterable, i) or trace.origin(value) or source
            if view and view["name"] == "items" and isinstance(names, tuple) and len(names) == 2:
                self.bind_names(names[0], value[0], source)
                self.bind_names(names[1], value[1], trace.get(view["owner"], value[0]) or source)
            elif view and view["name"] == "values":
                keys = [k for k, v in view["owner"].items() if v is value]
                self.bind_names(names, value, (trace.get(view["owner"], keys[0]) if keys else None) or source)
            else:
                self.bind_names(names, value, event)
            yield value

    def bind(self, name, value, default=None):
        trace, args = self.trace, self.args
        event = None
        for i, arg in enumerate(args or ()):
            if arg.value is value:
                event = arg
                self.args = args[:i] + args[i + 1 :]
                break
        if event is None and default is not None and default in trace.overrides:
            value = apply(trace.overrides[default], NODES[default], value, [])
        if event is None:
            event = trace.event(default, value) if default is not None else trace.origin(value)
        if event is None and args:
            event = trace.event(None, value, list(args))
        if event is not None:
            self.names[name] = event
        return value


class Silent(Frame):
    """Used outside a traced request: same calls, no recording."""

    def __init__(self):
        super().__init__(None)

    def enter(self, nid=None):
        return 0

    def leave(self, nid, depth, value):
        return value

    def call(self, func, /, *args, **kwargs):
        return func(*args, **kwargs)

    def name(self, nid, name, value):
        return value

    def attr(self, nid, depth, owner, name):
        return getattr(owner, name)

    def item(self, nid, depth, owner, key):
        return owner[key]

    def set(self, names, value, controls):
        return value

    def setattr(self, value, owner, name, controls):
        setattr(owner, name, value)

    def setitem(self, value, owner, key, controls):
        owner[key] = value

    def keep(self, value):
        return value

    def again(self, value):
        return value

    def ret(self, value, controls):
        return value

    def cond(self, nid, value):
        return value

    def elt(self, nid, value):
        return value

    def iter(self, iterable, names):
        return iter(iterable)

    def bind(self, name, value, default=None):
        return value

    def context(self, value):
        return value

    def alias(self, *args):
        pass

    maybe = caught = alias


OFF = Silent()


def module_frame():
    return Frame(STATIC)
