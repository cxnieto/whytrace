TAX = 0.07
FREE_SHIPPING_FROM = 100
SHIPPING = 8.0
LOW_STOCK = 5


def unit_price(product):
    if product["sale_price"] is not None:
        return product["sale_price"]
    return product["price"]


def discount(subtotal, coupon):
    if coupon is None or not coupon["active"]:
        return 0
    if subtotal < coupon["minimum"]:
        return 0
    return subtotal * coupon["percent"] / 100


def shipping(subtotal):
    return 0 if subtotal >= FREE_SHIPPING_FROM else SHIPPING


def stock_label(stock):
    if stock == 0:
        return "Sold out"
    if stock <= LOW_STOCK:
        return f"Only {stock} left"
    return "In stock"


def cart_totals(lines, coupon):
    subtotal = 0
    for line in lines:
        subtotal += line["unit_price"] * line["quantity"]
    off = discount(subtotal, coupon)
    tax = (subtotal - off) * TAX
    send = shipping(subtotal - off)
    return {
        "subtotal": subtotal,
        "discount": round(off, 2),
        "tax": round(tax, 2),
        "shipping": send,
        "total": round(subtotal - off + tax + send, 2),
        "items": sum(line["quantity"] for line in lines),
    }
