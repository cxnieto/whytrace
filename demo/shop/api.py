from fastapi import FastAPI

from . import pricing
from .db import connect

app = FastAPI()


@app.get("/api/products")
def products():
    db = connect()
    rows = db.execute(
        "SELECT p.*, AVG(r.stars) AS rating, COUNT(r.id) AS reviews"
        " FROM product p LEFT JOIN review r ON r.product_id = p.id GROUP BY p.id ORDER BY p.price DESC"
    ).fetchall()
    out = []
    for row in rows:
        product = dict(row)
        price = pricing.unit_price(product)
        out.append(
            {
                "id": product["id"],
                "name": product["name"],
                "price": price,
                "saving": round(product["price"] - price, 2),
                "stock": pricing.stock_label(product["stock"]),
                "rating": product["rating"],
                "reviews": product["reviews"],
            }
        )
    return {"products": out, "count": len(out)}


@app.get("/api/cart")
def cart(code: str = "SAVE10"):
    db = connect()
    rows = db.execute(
        "SELECT c.id, c.quantity, p.name, p.price, p.sale_price FROM cart_item c JOIN product p ON p.id = c.product_id"
    ).fetchall()
    lines = [{"id": r["id"], "name": r["name"], "quantity": r["quantity"], "unit_price": pricing.unit_price(r)} for r in rows]
    coupon = db.execute("SELECT * FROM coupon WHERE code = ?", (code,)).fetchone()
    return {"lines": lines, "totals": pricing.cart_totals(lines, coupon), "code": code}


@app.get("/api/orders")
def orders():
    db = connect()
    summary = db.execute(
        "SELECT o.id, o.customer, o.placed, o.status, SUM(l.quantity * l.unit_price) + o.shipping AS total"
        " FROM orders o JOIN order_line l ON l.order_id = o.id GROUP BY o.id ORDER BY o.placed DESC"
    ).fetchall()
    best = db.execute(
        "SELECT p.name, SUM(l.quantity) AS sold FROM order_line l JOIN product p ON p.id = l.product_id"
        " JOIN orders o ON o.id = l.order_id WHERE o.status <> 'cancelled' GROUP BY p.id ORDER BY sold DESC, p.name LIMIT 1"
    ).fetchone()
    listed = [dict(r) for r in summary]
    valid = [o for o in listed if o["status"] != "cancelled"]
    revenue = sum(o["total"] for o in valid)
    return {
        "orders": listed,
        "revenue": revenue,
        "average": round(revenue / len(valid), 2) if valid else 0,
        "customers": len({o["customer"] for o in listed}),
        "best": dict(best),
    }
