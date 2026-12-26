"""Seeds each bug in a copy of the demo, asks "why?" on the first wrong text and checks the line it blames."""

import argparse
import json
import os
import shutil
import signal
import socket
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from faults import FAULTS
from playwright.sync_api import TimeoutError, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
LEAVES = "[...document.querySelectorAll('[data-why]')].filter(e => !e.querySelector('[data-why]'))"
ASK = """([i, expected, good]) => (async () => {
  const result = await window.__whyDiagnose(LEAVES[i], expected);
  let left = result.proven, asked = 0;
  for (let q; (q = window.__whyQuestion(left)); asked++) {
    const next = window.__whyAnswer(left, q, q.kind === "count" ? good.length : good[q.index]);
    if (!next.length) break;
    left = next;
  }
  return { ...result, before: result.proven.length, proven: left, asked };
})()""".replace("LEAVES", LEAVES)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait(port):
    for _ in range(200):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.05)
    raise RuntimeError(f"nothing on port {port}")


class Shop:
    def __init__(self, folder, port):
        self.folder, self.port, self.db = folder, port, folder / "shop.db"
        self.process = None

    def start(self):
        env = os.environ | {
            "SHOP_DB": str(self.db),
            "PYTHONPATH": f"{ROOT / 'src'}{os.pathsep}{self.folder}",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        command = [sys.executable, "-m", "uvicorn", "server:app", "--port", str(self.port), "--log-level", "error"]
        self.process = subprocess.Popen(command, cwd=self.folder, env=env)
        wait(self.port)

    def stop(self):
        self.process.send_signal(signal.SIGTERM)
        self.process.wait()


def load(page, url, screen):
    page.goto(f"{url}/?screen={screen}")
    try:
        page.wait_for_selector("h1", timeout=3000)
    except TimeoutError:
        return None
    return page.evaluate("window.__whyTexts()")


def first_difference(good, bad):
    """The smallest wrong text on the page: what a person would point at."""
    pairs = [(i, a, b) for i, (a, b) in enumerate(zip(good, bad, strict=False)) if a != b and a and b]
    return min(pairs, key=lambda p: (len(p[1]) + len(p[2]), p[0]), default=None)


def blamed(candidate, file, line, before, after):
    change = candidate["change"]
    if file == "sql:":
        return (
            "undo" in change
            and before.split()[0].lower() in {"update": "update", "delete": "delete", "insert": "insert"}[change["undo"]["op"]]
        )
    if "undo" in change:
        return False
    if "sql" in change:
        return after.split("(")[0].strip()[:12] in " ".join(change["sql"]) and file.endswith("api.py")
    last = candidate["path"][-1]
    return last.get("line") == line and last.get("file", "").replace("\\", "/").endswith(file.removeprefix("web/"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", type=int, nargs="*")
    parser.add_argument("--out", default=str(ROOT / "evals/results.json"))
    options = parser.parse_args()
    work = Path(tempfile.mkdtemp())
    shutil.copytree(ROOT / "js", work / "js")
    shutil.copytree(ROOT / "demo", work / "demo", symlinks=True)
    folder = work / "demo"
    shop, web = Shop(folder, free_port()), free_port()
    vite = subprocess.Popen(
        ["node", "node_modules/vite/bin/vite.js", "--port", str(web), "--host", "127.0.0.1", "--logLevel", "error"],
        cwd=folder / "web",
        env=os.environ | {"API": f"http://127.0.0.1:{shop.port}"},
    )
    url, results = f"http://127.0.0.1:{web}", []
    try:
        wait(web)
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=os.environ.get("CHROME") or None)
            page = browser.new_page(viewport={"width": 1280, "height": 1000})
            shop.start()
            good = {s: load(page, url, s) for s in ("catalog", "cart", "orders")}
            shop.stop()
            for number, (screen, file, before, after) in enumerate(FAULTS):
                if options.only and number not in options.only:
                    continue
                line, source = None, None
                shop.db.unlink(missing_ok=True)
                if file != "sql:":
                    source = (folder / file).read_text()
                    assert source.count(before) >= 1, before
                    line = source[: source.index(before)].count("\n") + 1
                    (folder / file).write_text(source.replace(before, after, 1))
                shop.start()
                if file == "sql:":
                    with sqlite3.connect(shop.db) as db:
                        db.execute(before)
                time.sleep(0.3)
                bad = load(page, url, screen)
                target = first_difference(good[screen], bad) if bad else None
                row = {"fault": number, "file": file, "bug": f"{before.strip()} -> {after.strip()}" if after else before}
                if target is None:
                    row["result"] = "same page" if bad else "crash"
                else:
                    index, expected, shown = target
                    start = time.perf_counter()
                    answer = page.evaluate(ASK, [index, expected, good[screen]])
                    hits = [blamed(c, file, line, before, after) for c in answer["proven"]]
                    row |= {"shown": shown, "expected": expected, "seconds": round(time.perf_counter() - start, 2)}
                    row |= {
                        "tried": answer["tried"],
                        "fixes": answer["before"],
                        "asked": answer["asked"],
                        "left": len(hits),
                        "says": [c["text"] for c in answer["proven"][:3]],
                    }
                    row["rank"] = hits.index(True) + 1 if True in hits else None
                    row["result"] = "first" if hits[:1] == [True] else "listed" if True in hits else "wrong" if hits else "none"
                    in_chain = [
                        s
                        for s in answer["chain"]
                        if s.get("line") == line and s.get("file", "").replace("\\", "/").endswith(file.removeprefix("web/"))
                    ]
                    row["in_chain"] = bool(in_chain)
                results.append(row)
                print(
                    number,
                    row["result"],
                    "|",
                    row["bug"][:70],
                    "|",
                    row.get("shown"),
                    "->",
                    row.get("expected"),
                    "|",
                    row.get("says"),
                    row.get("seconds"),
                    flush=True,
                )
                shop.stop()
                if source:
                    (folder / file).write_text(source)
            browser.close()
    finally:
        vite.terminate()
        if shop.process and shop.process.poll() is None:
            shop.stop()
        shutil.rmtree(work, ignore_errors=True)
    seen = [r for r in results if "tried" in r]
    count = {k: sum(r["result"] == k for r in seen) for k in ("first", "listed", "wrong", "none")}
    summary = {"bugs": len(results), "wrong_text": len(seen), **count, "median_seconds": statistics.median(r["seconds"] for r in seen)}
    summary["median_questions"] = statistics.median(r["asked"] for r in seen)
    print(json.dumps(summary))
    if not options.only:
        Path(options.out).write_text(json.dumps({"summary": summary, "bugs": results}, indent=1))


if __name__ == "__main__":
    main()
