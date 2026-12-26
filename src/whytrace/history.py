"""Remembers who changed each cell, with SQLite triggers, so a bad value can be traced to the write."""

import json


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def watch(db):
    """Install the triggers on every table. Safe to call on each start."""
    db.executescript("""
        CREATE TABLE IF NOT EXISTS _why_history(id INTEGER PRIMARY KEY, at TEXT DEFAULT (datetime('now')), actor TEXT,
            op TEXT, tbl TEXT, row INTEGER, col TEXT, old, new);
        CREATE TABLE IF NOT EXISTS _why_actor(id INTEGER PRIMARY KEY CHECK (id = 1), name TEXT);
        INSERT OR IGNORE INTO _why_actor VALUES (1, NULL);
    """)
    tables = "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE '\\_why%' ESCAPE '\\' AND name NOT LIKE 'sqlite%'"
    for (table,) in db.execute(tables).fetchall():
        columns = [r[1] for r in db.execute(f"PRAGMA table_info({quote(table)})")]
        actor, name = "(SELECT name FROM _why_actor)", table.replace("'", "''")
        log = "INSERT INTO _why_history(actor, op, tbl, row, col, old, new)"
        updates = " ".join(
            f"{log} SELECT {actor}, 'update', '{name}', old.rowid, '{c.replace(chr(39), chr(39) * 2)}', old.{quote(c)}, new.{quote(c)}"
            f" WHERE old.{quote(c)} IS NOT new.{quote(c)};"
            for c in columns
        )
        record = "json_object(" + ", ".join(f"'{c.replace(chr(39), chr(39) * 2)}', old.{quote(c)}" for c in columns) + ")"
        db.executescript(f"""
            CREATE TRIGGER IF NOT EXISTS {quote("_why_u_" + table)} AFTER UPDATE ON {quote(table)} BEGIN {updates} END;
            CREATE TRIGGER IF NOT EXISTS {quote("_why_i_" + table)} AFTER INSERT ON {quote(table)} BEGIN
                {log} VALUES ({actor}, 'insert', '{name}', new.rowid, NULL, NULL, NULL); END;
            CREATE TRIGGER IF NOT EXISTS {quote("_why_d_" + table)} AFTER DELETE ON {quote(table)} BEGIN
                {log} VALUES ({actor}, 'delete', '{name}', old.rowid, NULL, {record}, NULL); END;
        """)
    db.commit()


def changes(db, tables, limit=40):
    """The latest writes to these tables, newest first."""
    marks = ",".join("?" * len(tables))
    sql = f"SELECT id, at, actor, op, tbl, row, col, old, new FROM _why_history WHERE lower(tbl) IN ({marks}) ORDER BY id DESC LIMIT ?"
    keys = ("id", "at", "actor", "op", "table", "row", "column", "old", "new")
    return [dict(zip(keys, r, strict=True)) for r in db.execute(sql, (*[t.lower() for t in tables], limit)).fetchall()]


def undo(db, change):
    """Reverts one write inside the current transaction."""
    table = quote(change["table"])
    if change["op"] == "update":
        db.execute(f"UPDATE {table} SET {quote(change['column'])} = ? WHERE rowid = ?", (change["old"], change["row"]))
    elif change["op"] == "insert":
        db.execute(f"DELETE FROM {table} WHERE rowid = ?", (change["row"],))
    else:
        record = json.loads(change["old"])
        columns = ", ".join(map(quote, record))
        db.execute(f"INSERT INTO {table}(rowid, {columns}) VALUES ({','.join('?' * (len(record) + 1))})", (change["row"], *record.values()))
