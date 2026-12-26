"""The shop with whytrace around it: uvicorn server:app"""

import whytrace

whytrace.install("shop")

from shop import api, db  # noqa: E402

store = db.connect() if db.PATH.exists() else db.create()
whytrace.watch(store)
store.close()
app = whytrace.Why(api.app, connect=db.connect)
