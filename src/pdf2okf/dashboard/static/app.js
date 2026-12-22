"use strict";
// Document text is untrusted: it is only ever inserted with textContent.
const view = document.getElementById("view");

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined).map((c) => (c instanceof Node ? c : String(c))));
  return node;
}

async function get(path) {
  const response = await fetch(path);
  const data = await response.json();
  if (!response.ok) throw new Error([data.error, data.hint].filter(Boolean).join(" "));
  return data;
}

function table(columns, rows) {
  const head = el("tr", {}, ...columns.map((c) => el("th", { className: c.num ? "num" : "", scope: "col" }, c.name)));
  const body = rows.map((r) => el("tr", {}, ...columns.map((c) => el("td", { className: c.num ? "num" : "" }, c.value(r)))));
  return el("div", { className: "scroll" }, el("table", {}, el("thead", {}, head), el("tbody", {}, ...body)));
}

const number = (n) => (n === null || n === undefined ? "–" : n.toLocaleString());
const pages = (a, b) => (a === b ? `p. ${a}` : `pp. ${a}–${b}`);
const change = (a, b) => (a && b ? `${b > a ? "+" : ""}${Math.round(((b - a) / a) * 100)}%` : "–");

async function home() {
  const data = await get("/api/stats");
  if (!data.documents.length && !data.history.length) {
    view.replaceChildren(el("p", {}, "No documents yet. Convert one in a terminal: pdf2okf convert file.pdf"));
    return;
  }
  const t = data.totals;
  view.replaceChildren(
    el("p", { className: "meta" }, `${number(t.documents)} documents, ${number(t.pages)} pages, ${number(t.facts)} facts. Everything is stored on this computer.`),
    ...(data.notes || []).map((n) => el("p", { className: "bad" }, n)),
    table([
      { name: "Document", value: (d) => el("a", { href: `#/doc/${d.document_id}` }, d.title) },
      { name: "Type", value: (d) => d.document_type },
      { name: "Language", value: (d) => d.language },
      { name: "Pages", num: true, value: (d) => number(d.page_count) },
      { name: "Facts", num: true, value: (d) => number(d.facts) },
      { name: "Raw tokens", num: true, value: (d) => number(d.raw_tokens) },
      { name: "Compact", num: true, value: (d) => change(d.raw_tokens, d.compact_tokens) },
      { name: "Status", value: (d) => el("span", { className: d.status === "complete" ? "good" : "bad" }, d.status) },
    ], data.documents),
    el("h3", {}, "Conversion history"),
    table([
      { name: "Time (UTC)", value: (h) => h.at.replace("T", " ").replace("Z", "") },
      { name: "Source", value: (h) => h.source.split(/[\\/]/).pop() },
      { name: "Result", value: (h) => el("span", { className: h.outcome === "complete" ? "good" : "bad" }, h.outcome) },
      { name: "Seconds", num: true, value: (h) => h.seconds.toFixed(1) },
      { name: "Message", value: (h) => h.message || "" },
    ], data.history),
  );
}

const tabs = {
  Sections: async (id) => {
    const data = await get(`/api/documents/${id}/overview`);
    const text = el("div", { className: "body" });
    const open = async (section) => {
      try {
        text.textContent = (await get(`/api/documents/${id}/section?id=${section}`)).text.replace(/^---\n[\s\S]*?\n---\n/, "");
      } catch (error) { text.textContent = error.message; }
      text.scrollIntoView({ block: "start" });
    };
    return [table([
      { name: "Section", value: (s) => el("button", { onclick: () => open(s.id) }, `${"\u2003".repeat(s.level - 1)}${s.title}`) },
      { name: "Pages", value: (s) => pages(...s.pages) },
      { name: "Tokens", num: true, value: (s) => number(s.tokens) },
    ], data.sections), text];
  },
  Facts: async (id) => {
    const data = await get(`/api/documents/${id}/facts`);
    return [
      data.total > data.facts.length ? el("p", { className: "meta" }, `Showing the first ${number(data.facts.length)} of ${number(data.total)}.`) : null,
      table([
        { name: "Fact", value: (f) => f.statement },
        { name: "Kind", value: (f) => f.kind + (f.uncertain ? " (hedged)" : "") },
        { name: "Origin", value: (f) => f.origin },
        { name: "Page", num: true, value: (f) => [...new Set(f.evidence.map((e) => e.page))].join(", ") },
        { name: "Confidence", num: true, value: (f) => f.confidence.toFixed(2) },
      ], data.facts),
    ];
  },
  Tokens: async (id) => {
    const data = await get(`/api/documents/${id}/optimization`);
    if (!data) return [el("p", {}, "No token report. Create one with: pdf2okf optimize")];
    return [
      el("p", { className: "meta" }, `${data.tokenizer.exact ? "Counted" : "Estimated"} with ${data.tokenizer.name}. ${data.tokenizer.note}`),
      table([
        { name: "Content", value: (r) => r.description },
        { name: "Tokens", num: true, value: (r) => number(r.tokens) },
        { name: "Change", num: true, value: (r) => (r.name === "raw_text" ? "baseline" : `${r.change_percent > 0 ? "+" : ""}${r.change_percent}%`) },
      ], data.rows),
    ];
  },
  Validation: async (id) => {
    const data = await get(`/api/documents/${id}/validation`);
    return [
      el("p", { className: data.valid ? "good" : "bad" }, `${data.valid ? "Valid" : "Not valid"}: ${data.errors} errors, ${data.warnings} warnings`),
      data.issues.length ? table([
        { name: "Severity", value: (i) => i.severity }, { name: "Check", value: (i) => i.code }, { name: "Message", value: (i) => i.message },
      ], data.issues) : null,
    ];
  },
  Metadata: async (id) => {
    const m = (await get(`/api/documents/${id}/overview`)).manifest;
    const rows = [["ID", m.document_id], ["Source", m.source.filename], ["SHA-256", m.source.sha256], ["Engine", `${m.extraction.name} ${m.extraction.version}`],
      ["OCR", m.extraction.ocr_engine || "not used"], ["Processed", m.processed_at], ["Generator", m.generator], ["OKF version", m.okf_spec_version],
      ...Object.entries(m.source.metadata).map(([k, v]) => [`PDF ${k}`, v])];
    return [table([{ name: "Field", value: (r) => r[0] }, { name: "Value", value: (r) => r[1] }], rows)];
  },
};

async function documentPage(id, tab = "Sections") {
  const { manifest: m } = await get(`/api/documents/${id}/overview`);
  const content = await (tabs[tab] || tabs.Sections)(id);
  view.replaceChildren(
    el("h2", {}, m.title),
    el("p", { className: "meta" }, `${m.document_type}, ${m.language}, ${m.page_count} pages, ${m.status}`),
    ...m.warnings.map((w) => el("p", { className: "bad" }, w)),
    el("nav", { "aria-label": "Document" }, ...Object.keys(tabs).map((name) =>
      el("button", { "aria-current": String(name === tab), onclick: () => { location.hash = `#/doc/${id}/${name}`; } }, name))),
    ...content.filter(Boolean),
  );
}

async function searchPage(query) {
  document.getElementById("q").value = query;
  const data = await get(`/api/search?q=${encodeURIComponent(query)}`);
  view.replaceChildren(
    el("p", { className: "meta" }, data.hits.length ? `Best ${data.hits.length} passages` : "Nothing found. Try fewer or different words."),
    ...data.notes.map((n) => el("p", { className: "meta" }, n)),
    ...data.hits.map((h) => el("article", { className: "hit" },
      el("a", { href: `#/doc/${h.document_id}` }, h.title),
      el("div", { className: "meta" }, `${h.section}, ${pages(h.page_start, h.page_end)}, relevance ${h.score.toFixed(2)}`),
      el("p", { className: "body" }, h.content))),
  );
}

async function route() {
  const [, kind, a, b] = location.hash.split("/").map(decodeURIComponent);
  try {
    if (kind === "doc") await documentPage(a, b);
    else if (kind === "search") await searchPage(a);
    else await home();
  } catch (error) {
    view.replaceChildren(el("p", { className: "bad" }, error.message));
  }
}

document.getElementById("search").addEventListener("submit", (event) => {
  event.preventDefault();
  location.hash = `#/search/${encodeURIComponent(document.getElementById("q").value)}`;
});
window.addEventListener("hashchange", route);
route();
