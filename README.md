# whytrace

Something on your page is wrong. Alt+click it, type what it should say, and whytrace shows the line, the query or the data change that caused it.

![The cart total is wrong. whytrace answers that a product price went from 40 to 4 and shows the path from the screen to the database](docs/panel.png)

It follows the value through the whole app: React component → API response → Python → SQL → the write that changed the row. Then it **checks its answer**: it loads the same page in a hidden frame with only that one thing changed, and keeps the causes that make the page show the right value.

No LLM is involved. The path is recorded and the answer is tested.

## Try it

Requires Python 3.11+, Node 22+ and Chrome or Edge.

```powershell
git clone https://github.com/cxnieto/whytrace
cd whytrace
pip install -e ".[dev]"
npm install --prefix js
npm install --prefix demo/web
```

Then, in two terminals:

```powershell
cd demo; uvicorn server:app
```

```powershell
cd demo/web; npm run dev
```

Break something, such as `TAX = 0.07` in `demo/shop/pricing.py`, restart the API, open the cart and Alt+click the tax.

## Use it in your app

```python
import whytrace

whytrace.install("shop")  # before importing your package
from shop.api import app, connect

whytrace.watch(connect())  # optional: remember who changed each row
app = whytrace.Why(app, connect=connect)
```

```js
// vite.config.js
import whytrace from "whytrace";
export default { plugins: [whytrace(), react()], server: { proxy: { "/api": api, "/__why": api } } };
```

Development only. It sends your source lines to the browser, and it does nothing in a Vite production build.

## How it works

1. **Record.** An import hook (Python) and a Babel plugin (JavaScript) rewrite each expression so it reports its value and the values it used. A skipped `if` counts too: "shipping is $8 *because* the total was under 100".
2. **Walk back.** From the clicked text, follow only what that text used. JSON keeps its identity across the network by request id and path.
3. **Guess small edits** on that path: `<` for `<=`, another key, a constant ten times too big, a missing `LEFT JOIN`, a recent write undone.
4. **Try each one** on the real page. Database writes are undone inside a transaction that is never committed.
5. If several edits fix the text but disagree about the rest of the page, **ask one question**: "Now Total says $136. What should it say?"

## Does it find the bug?

`python evals/run.py` puts 50 one-line bugs, one at a time, in the demo shop: 30 in Python and SQL, 8 in the data and 12 in the front end. It clicks the shortest wrong text and types the right one.

| Bugs | Wrong text on the page | Culprit named first | In the final list | No answer | Wrong answer |
|---|---:|---:|---:|---:|---:|
| Python and SQL (30) | 28 | 23 | 2 | 3 | 0 |
| Data (8) | 8 | 8 | 0 | 0 | 0 |
| Front end (12) | 11 | 7 | 0 | 4 | 0 |
| **All (50)** | **47** | **38** | **2** | **7** | **0** |

Median time: 6.3 s on 2 CPUs. The other three bugs crash the page or leave it looking the same. Details in [`evals/results.json`](evals/results.json).

Where it fails, the fix is more than swapping something small: calling a function that is missing (`day(order.placed)`), or using a variable that nobody read. It says so and shows the path without naming a culprit.

I wrote both the shop and the bugs, and I used some of these bugs while building it. Treat the numbers as "it works on this kind of bug", not as a result for any app.

Recording costs about 0.8 ms on a 2.5 ms request (`/api/orders`, Linux, 2 CPUs).

## Limits

- React with Vite, an ASGI app in Python, and `sqlite3`. Nothing else yet.
- One cause at a time. Two bugs that hide each other are not found.
- If a page crashes there is no text to click. Read the traceback.
- Edits are only tried on GET requests. If a POST saved a wrong value, it tells you which request wrote it, not which line inside it.
- Values that go through a library (NumPy, a template engine) are linked to all the arguments of that call.

The idea of asking a program "why?" comes from [Whyline](https://doi.org/10.1145/985692.985712) (Ko and Myers, 2004).
