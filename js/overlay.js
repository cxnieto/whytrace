const clean = (s) => s.replace(/\s+/g, " ").trim();

const locate = (element) => {
  const path = [];
  for (let e = element; e.parentElement; e = e.parentElement) path.unshift([...e.parentElement.children].indexOf(e));
  return path;
};
const resolve = (doc, path) => path.reduce((e, i) => e?.children[i], doc.documentElement);

const texts = (doc) => [...doc.querySelectorAll("[data-why]")].filter((e) => !e.querySelector("[data-why]")).map((e) => clean(e.textContent));

/** Opens the same page in a hidden frame with one edit applied. Returns the element's text and every other text. */
export async function probe(change, path, number, settle = 60, limit = 4000) {
  const frame = document.createElement("iframe");
  frame.name = `why-probe-${number}`;
  frame.style.cssText = "position:fixed;left:-9999px;width:1280px;height:900px;visibility:hidden";
  const url = new URL(location.href);
  url.searchParams.set("__why", JSON.stringify(change));
  frame.src = url;
  document.body.append(frame);
  try {
    const end = performance.now() + limit;
    let last = null, since = performance.now();
    while (performance.now() < end) {
      await new Promise((r) => setTimeout(r, 15));
      if (frame.contentWindow?.__whyFailed) return null;
      const doc = frame.contentDocument, found = doc && resolve(doc, path);
      const text = found ? clean(found.textContent) : null;
      if (text !== last) [last, since] = [text, performance.now()];
      else if (text !== null && performance.now() - since > settle) return { text, page: texts(doc) };
    }
    return null;
  } finally {
    sessionStorage.removeItem("__why_frame_" + frame.name);
    frame.remove();
  }
}

/** Tries every candidate and keeps the ones that make the element say `expected`, cheapest first. */
export async function diagnose(element, expected, trace, { workers = 4, onProgress = () => {} } = {}) {
  const path = locate(element), local = trace(element);
  const seen = new Set(), candidates = [...local.candidates];
  let chain = local.chain;
  for (const source of local.sources) {
    const key = source.id + JSON.stringify(source.path);
    if (seen.has(key)) continue;
    seen.add(key);
    const reply = await (await fetch(`/__why/explain?id=${source.id}&path=${encodeURIComponent(JSON.stringify(source.path))}`)).json();
    if (reply.error) continue;
    const link = { side: "http", source: `${reply.request} → ${source.path.join(".")}`, value: "" };
    if (seen.size === 1) chain = [...source.before, link, ...reply.chain];
    candidates.push(...reply.candidates.map((c) => ({ ...c, path: [...source.before, link, ...c.path] })));
  }
  const queue = [...new Map(candidates.map((c) => [JSON.stringify(c.change), c])).values()].sort((a, b) => a.cost - b.cost);
  const total = queue.length, proven = [];
  let tried = 0;
  await Promise.all(Array.from({ length: workers }, async (_, worker) => {
    for (let next; (next = queue.shift()); ) {
      const order = tried++;
      const result = await probe(next.change, path, `${worker}-${order}`);
      onProgress(tried, total);
      if (result?.text === clean(expected)) proven.push({ ...next, order, page: result.page });
    }
  }));
  proven.sort((a, b) => a.order - b.order);
  return { shown: clean(element.textContent), chain, proven, tried };
}

/** Picks the text that best separates the remaining causes, or null if they all give the same page. */
export function question(proven) {
  if (new Set(proven.map((c) => c.page.length)).size > 1) return { kind: "count", options: [...new Set(proven.map((c) => c.page.length))] };
  let best = null;
  for (let i = 0; i < (proven[0]?.page.length ?? 0); i++) {
    const groups = Map.groupBy(proven, (c) => c.page[i]);
    const largest = Math.max(...[...groups.values()].map((g) => g.length));
    if (groups.size > 1 && (!best || largest < best.largest)) best = { kind: "text", index: i, options: [...groups.keys()], largest };
  }
  return best;
}
export const answer = (proven, q, value) => proven.filter((c) => (q.kind === "count" ? c.page.length : c.page[q.index]) === value);

const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const step = (s) => `<li><b>${esc(s.side)}</b> ${s.file ? `<i>${esc(s.file.split("/").slice(-2).join("/"))}:${s.line}</i>` : ""}<code>${esc(s.source)}</code>${s.value ? `<span>= ${esc(s.value)}</span>` : ""}</li>`;

export function openPanel(element, trace) {
  document.getElementById("why-panel")?.remove();
  const host = document.createElement("div");
  host.id = "why-panel";
  const root = host.attachShadow({ mode: "open" });
  root.innerHTML = `<style>
    section{position:fixed;right:16px;top:16px;width:440px;max-height:88vh;overflow:auto;z-index:2147483647;background:#0a0f1e;color:#e6edf7;font:14px/1.5 system-ui;padding:18px;border-radius:10px;box-shadow:0 12px 40px #0008}
    h2{font-size:17px;margin:0 0 10px} input{width:100%;box-sizing:border-box;padding:9px;font:inherit;border:1px solid #8892b0;border-radius:6px;background:#111a30;color:inherit}
    button{margin-top:10px;padding:8px 14px;font:inherit;font-weight:600;border:0;border-radius:6px;background:#64ffda;color:#0a0f1e;cursor:pointer} button.x{float:right;margin:0;background:none;color:#8892b0}
    ol{padding-left:20px} li{margin:7px 0} li b{color:#64ffda;font-weight:600} li i{font-style:normal;color:#8892b0} code{display:block;white-space:pre-wrap;word-break:break-word;font:12.5px ui-monospace,monospace} span{color:#ffd479;font:12.5px ui-monospace,monospace}
    .cause{border-left:3px solid #64ffda;padding-left:12px;margin:14px 0} p{margin:8px 0}
  </style><section role="dialog" aria-label="Why?"><button class="x" aria-label="Close">✕</button>
    <h2>Why does it say “${esc(clean(element.textContent)).slice(0, 60)}”?</h2>
    <form><label>What should it say?<input required autofocus></label><button>Find the cause</button></form><div role="status"></div></section>`;
  document.body.append(host);
  const out = root.querySelector("[role=status]"), form = root.querySelector("form");
  root.querySelector(".x").onclick = () => host.remove();
  root.querySelector("input").focus();
  const show = (list) => list.slice(0, 3).map((c) => `<div class="cause"><p><strong>${esc(c.text)}</strong></p><ol>${c.path.map(step).join("")}</ol></div>`).join("");
  const narrow = (list, result) => {
    const q = question(list);
    if (!q) return void (out.innerHTML = show(list) + "<p>Checked by loading this page with that one thing changed.</p>");
    const now = texts(document);
    out.innerHTML = `<p>${list.length} different causes would fix it. ${q.kind === "count" ? "How many values should this page show?" : `Now this says “${esc(now[q.index] ?? "nothing")}”. What should it say?`}</p>`;
    for (const option of q.options) {
      const button = Object.assign(document.createElement("button"), { type: "button", textContent: option === "" ? "(empty)" : option });
      button.onclick = () => narrow(answer(list, q, option), result);
      out.append(button, " ");
    }
  };
  form.onsubmit = async (e) => {
    e.preventDefault();
    const expected = root.querySelector("input").value;
    const result = await diagnose(element, expected, trace, { onProgress: (n, all) => (out.textContent = `Tried ${n} of ${all} possible causes…`) });
    if (result.proven.length) narrow(result.proven, result);
    else out.innerHTML = `<p>None of the ${result.tried} single changes gives “${esc(expected)}”. This is where the value comes from:</p><ol>${result.chain.map(step).join("")}</ol>`;
  };
}
window.__whyDiagnose = (element, expected, options) => diagnose(element, expected, window.__why.trace, options);
Object.assign(window, { __whyQuestion: question, __whyAnswer: answer, __whyTexts: () => texts(document) });
