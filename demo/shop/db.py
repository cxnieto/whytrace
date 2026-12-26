import os
import sqlite3
from pathlib import Path

PATH = Path(os.environ.get("SHOP_DB", "shop.db"))

SCHEMA = """
CREATE TABLE product(id INTEGER PRIMARY KEY, name TEXT, price REAL, sale_price REAL, stock INTEGER, category TEXT);
CREATE TABLE cart_item(id INTEGER PRIMARY KEY, product_id INTEGER, quantity INTEGER);
CREATE TABLE coupon(code TEXT PRIMARY KEY, percent INTEGER, minimum REAL, active INTEGER);
CREATE TABLE orders(id INTEGER PRIMARY KEY, customer TEXT, placed TEXT, status TEXT, shipping REAL);
CREATE TABLE order_line(id INTEGER PRIMARY KEY, order_id INTEGER, product_id INTEGER, quantity INTEGER, unit_price REAL);
CREATE TABLE review(id INTEGER PRIMARY KEY, product_id INTEGER, stars INTEGER);
"""

ROWS = {
    "product": [
        (1, "Lamp", 40.0, None, 12, "home"),
        (2, "Desk", 180.0, 150.0, 3, "home"),
        (3, "Mug", 12.5, None, 0, "kitchen"),
        (4, "Kettle", 35.0, 28.0, 5, "kitchen"),
        (5, "Notebook", 6.25, None, 80, "office"),
    ],
    "cart_item": [(1, 1, 2), (2, 4, 1), (3, 5, 4)],
    "coupon": [("SAVE10", 10, 100.0, 1), ("OLD", 50, 0.0, 0)],
    "orders": [
        (1, "Ana", "2026-11-02", "shipped", 0.0),
        (2, "Luis", "2026-11-09", "paid", 8.0),
        (3, "Ana", "2026-12-01", "cancelled", 8.0),
        (4, "Eva", "2026-12-05", "paid", 0.0),
    ],
    "order_line": [(1, 1, 2, 1, 150.0), (2, 1, 5, 2, 6.25), (3, 2, 1, 1, 40.0), (4, 3, 3, 3, 12.5), (5, 4, 4, 2, 28.0), (6, 4, 1, 2, 40.0)],
    "review": [(1, 1, 5), (2, 1, 4), (3, 2, 3), (4, 4, 5), (5, 4, 5), (6, 4, 2)],
}


def connect():
    db = sqlite3.connect(PATH)
    db.row_factory = sqlite3.Row
    return db


def create():
    PATH.unlink(missing_ok=True)
    db = connect()
    db.executescript(SCHEMA)
    for table, rows in ROWS.items():
        db.executemany(f"INSERT INTO {table} VALUES ({','.join('?' * len(rows[0]))})", rows)
    db.commit()
    return db
