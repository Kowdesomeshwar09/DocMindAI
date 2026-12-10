"use strict";
// DocMind AI local UI. Talks only to this server (same origin); no external requests.

const $ = (sel, el = document) => el.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const TYPE_LABEL = {
  invoice: "Invoice", purchase_order: "Purchase order", contract: "Contract",
  resume: "Resume", technical_document: "Technical document", unknown: "Unknown",
};
const RULE_PREFIX = { invoice: "invoice", po: "purchase_order", contract: "contract", resume: "resume", tech: "technical_document" };
const STATUS_LABEL = {
  valid: "Valid", valid_with_warnings: "Valid with warnings",
  needs_review: "Needs review", rejected: "Rejected",
};
const pretty = (name) => name.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
const typeLabel = (t, ambiguous) => (ambiguous ? "Ambiguous" : TYPE_LABEL[t] || t || "—");
const routeLabel = (r) => r === "manual_review" ? "Manual review"
  : r === "rejected" ? "Rejected" : r ? r.replace("extractor.", "Extractor: ").replace(/_/g, " ") : "—";
const fmtSize = (b) => b > 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1024))} KB`;
const badge = (status) => status
  ? `<span class="badge s-${esc(status)}">${esc(STATUS_LABEL[status] || status)}</span>` : "";

const state = {
  docs: [], current: null, tab: "overview", page: 1, focus: null,
  view: { blocks: true, evidence: true, confColor: false },
};

// ------------------------------------------------------------------ API
async function api(path, opts = {}) {
  const res = await fetch(path, opts);
  const body = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
  if (!res.ok) throw new Error(body?.detail || `${res.status} ${res.statusText}`);
  return body;
}

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (t.hidden = true), 3500);
}

// ------------------------------------------------------------------ engine status
async function refreshStatus() {
  const el = $("#engine");
  try {
    const s = await api("/api/status");
    let cls = "ready", text;
    if (s.busy) {
      cls = "busy";
      text = `Processing ${s.busy_file} · ${Math.round(s.busy_seconds || 0)} s`;
    } else if (!s.models_present) {
      cls = "down"; text = "OCR models missing: run app/utils/download_models.py";
    } else {
      text = s.ocr_loaded ? "Ready · OCR loaded" : "Ready · OCR loads on first scan (~6 s)";
    }
    el.className = `engine ${cls}`;
    el.innerHTML = `<span class="dot"></span>${esc(text)} <span class="muted">· rules ${esc(s.rules_version)}</span>`;
  } catch {
    el.className = "engine down";
    el.innerHTML = `<span class="dot"></span>Server not reachable`;
  }
}

// ------------------------------------------------------------------ document list
async function loadList() {
  state.docs = await api("/api/documents");
  renderList();
}

function renderList() {
  const q = $("#filter").value.trim().toLowerCase();
  const docs = state.docs.filter((d) => !q || [d.file_name, typeLabel(d.detected_document_type, d.is_ambiguous),
    STATUS_LABEL[d.validation_status], d.routing_target].join(" ").toLowerCase().includes(q));
  $("#doc-count").textContent = state.docs.length ? String(state.docs.length) : "";
  const ul = $("#doc-list");
  if (!state.docs.length) {
    ul.innerHTML = `<li class="empty-list">No documents yet.</li>`;
    return;
  }
  if (!docs.length) {
    ul.innerHTML = `<li class="empty-list">Nothing matches “${esc(q)}”.</li>`;
    return;
  }
  ul.innerHTML = docs.map((d) => `
    <li><button data-id="${esc(d.id)}" class="${state.current?.meta.id === d.id ? "active" : ""}">
      <span class="dl-name" title="${esc(d.file_name)}">${esc(d.file_name)}</span>
      ${badge(d.validation_status)}
      <span class="dl-sub">${esc(typeLabel(d.detected_document_type, d.is_ambiguous))}
        · quality ${d.quality_score ?? "—"} · ${d.page_count ?? "?"} page${d.page_count === 1 ? "" : "s"}</span>
    </button></li>`).join("");
}

// ------------------------------------------------------------------ uploads
const queue = [];
let uploading = false;

function enqueue(files) {
  for (const file of files) {
    const item = document.createElement("div");
    item.className = "q-item";
    item.innerHTML = `<div class="q-name">${esc(file.name)}</div>
      <div class="q-state">Waiting…</div><div class="bar"><span></span></div>`;
    $("#queue").append(item);
    queue.push({ file, item });
  }
  pump();
}

async function pump() {
  if (uploading || !queue.length) return;
  uploading = true;
  const { file, item } = queue.shift();
  try {
    const doc = await uploadOne(file, item);
    item.remove();
    await loadList();
    await selectDoc(doc.id);
  } catch (err) {
    item.classList.add("error");
    $(".q-state", item).textContent = err.message;
    $(".bar", item).remove();
    setTimeout(() => item.remove(), 10000);
  }
  uploading = false;
  pump();
}

function uploadOne(file, item) {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    form.append("file", file);
    form.append("ocr", $("#opt-ocr").checked ? "true" : "false");
    const mp = $("#opt-max-pages").value.trim();
    if (mp) form.append("max_pages", mp);

    const xhr = new XMLHttpRequest();
    const bar = $(".bar", item), fill = $(".bar span", item), label = $(".q-state", item);
    const t0 = Date.now();
    let ticker;
    xhr.upload.onprogress = (e) => {
      if (!e.lengthComputable) return;
      fill.style.width = `${(100 * e.loaded) / e.total}%`;
      label.textContent = `Uploading ${fmtSize(e.loaded)} of ${fmtSize(e.total)}`;
    };
    xhr.upload.onload = () => {
      bar.classList.add("indeterminate");
      fill.style.width = "";
      ticker = setInterval(() => {
        label.textContent = `Reading and checking… ${Math.round((Date.now() - t0) / 1000)} s`;
      }, 500);
    };
    xhr.onload = () => {
      clearInterval(ticker);
      let body = null;
      try { body = JSON.parse(xhr.responseText); } catch { /* not JSON */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(body);
      else reject(new Error(body?.detail || `Upload failed (${xhr.status})`));
    };
    xhr.onerror = () => { clearInterval(ticker); reject(new Error("Server not reachable")); };
    xhr.open("POST", "/api/documents");
    xhr.send(form);
  });
}

// ------------------------------------------------------------------ detail
async function selectDoc(id, { keepTab = false } = {}) {
  try {
    state.current = await api(`/api/documents/${id}`);
  } catch (err) {
    toast(err.message);
    return;
  }
  state.page = 1;
  state.focus = null;
  if (!keepTab) state.tab = "overview";
  history.replaceState(null, "", `#${id}`);
  $("#empty").hidden = true;
  $("#detail").hidden = false;
  if (!keepTab) $("main").scrollTop = 0;
  renderList();
  renderDetail();
}

function showEmpty() {
  state.current = null;
  history.replaceState(null, "", location.pathname);
  $("#detail").hidden = true;
  $("#empty").hidden = false;
  renderList();
}

function renderDetail() {
  const { meta, parsed, gating: g } = state.current;
  $("#d-name").textContent = meta.file_name;
  const methods = [...new Set(parsed.pages.map((p) => p.method))].join(" + ") || "—";
  $("#d-sub").textContent = [
    `${parsed.file_type.toUpperCase()} · ${fmtSize(meta.file_size_bytes)}`,
    `${parsed.page_count} page${parsed.page_count === 1 ? "" : "s"} (${methods})`,
    meta.seconds != null ? `processed in ${meta.seconds} s` : null,
    new Date(meta.uploaded_at).toLocaleString(),
  ].filter(Boolean).join("  ·  ");
  $("#btn-file").href = `/api/documents/${meta.id}/file`;

  // summary cards
  const conf = g.classification_confidence;
  const qColor = g.quality_score >= 80 ? "var(--ok)" : g.quality_score >= 50 ? "var(--warn)" : "var(--bad)";
  const candidates = g.candidate_types.slice(0, 2).map((c) => TYPE_LABEL[c.document_type]).join(" / ");
  $("#cards").innerHTML = `
    <div class="card"><div class="k">Document type</div>
      <div class="v">${esc(typeLabel(g.detected_document_type, g.is_ambiguous))}</div>
      <div class="d">${g.is_ambiguous ? `Between ${esc(candidates)}`
        : g.detected_document_type === "unknown" ? "Not enough evidence"
        : `Confidence ${conf.toFixed(2)} · ${esc(g.classification_confidence_label)}`}</div></div>
    <div class="card"><div class="k">Status</div>
      <div class="v">${badge(g.validation_status)}</div>
      <div class="d">${g.missing_fields.length ? `${g.missing_fields.length} required item${g.missing_fields.length > 1 ? "s" : ""} missing`
        : g.validation_status === "rejected" ? "Nothing usable" : "All required content found"}</div></div>
    <div class="card"><div class="k">Next step</div>
      <div class="v">${esc(routeLabel(g.routing_target))}</div>
      <div class="d">${g.suggested_extractor && g.routing_target !== g.suggested_extractor
        ? `Best guess: ${esc(routeLabel(g.suggested_extractor))}` : "&nbsp;"}</div></div>
    <div class="card"><div class="k">Quality</div>
      <div class="v">${g.quality_score}<span class="muted" style="font-size:13px"> / 100</span></div>
      <div class="meter"><span style="width:${g.quality_score}%;background:${qColor}"></span></div></div>`;

  // review / reject banner
  const critical = g.warnings.filter((i) => i.severity === "critical").map((i) => i.message);
  const reasons = g.validation_status === "rejected" ? critical : g.review_reasons;
  $("#banner").innerHTML = reasons.length && ["needs_review", "rejected"].includes(g.validation_status) ? `
    <div class="banner ${g.validation_status}">
      <h3>${g.validation_status === "rejected" ? "Why it was rejected" : "Why it needs review"}</h3>
      <ul>${reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul></div>` : "";

  renderTabs();
}

function renderTabs() {
  document.querySelectorAll(".tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === state.tab));
  for (const name of ["overview", "pages", "text", "json"]) $(`#tab-${name}`).hidden = name !== state.tab;
  ({ overview: renderOverview, pages: renderPages, text: renderText, json: renderJson })[state.tab]();
}

// every evidence item gets a key so the overview can point into the page viewer
function allEvidence(g) {
  const out = [];
  g.classification_evidence.forEach((e, i) => out.push({ key: `c${i}`, kind: "cls", e }));
  g.field_checks.forEach((f, i) => f.evidence.forEach((e, j) => out.push({ key: `f${i}.${j}`, kind: "field", e, field: f })));
  g.page_titles.forEach((e, i) => out.push({ key: `t${i}`, kind: "title", e }));
  return out;
}

function pageChip(e, key) {
  return `<button class="chip link" data-goto="${esc(key)}" title="${e.bbox ? "Show on the page" : "Open the page (exact location not available)"}">p${e.page_number}</button>`;
}

function renderOverview() {
  const g = state.current.gating;
  const max = Math.max(1, ...g.candidate_types.map((c) => c.score));
  const winner = g.detected_document_type;
  const scores = g.candidate_types.length ? `<div class="scores">${g.candidate_types.map((c) => `
      <div class="${c.document_type === winner ? "win" : ""}">${esc(TYPE_LABEL[c.document_type] || c.document_type)}</div>
      <div class="track ${c.document_type === winner ? "win" : ""}"><span style="width:${(100 * c.score) / max}%"></span></div>
      <div class="num">${c.score}</div>`).join("")}</div>` : "";

  const ev = g.classification_evidence;
  const evHtml = ev.length ? `<ul class="ev-list">${ev.map((e, i) => `
      <li><div><div class="ev-desc">${esc(e.description)}</div><span class="quote">${esc(e.matched_text)}</span></div>
        <div class="ev-meta">${e.weight ? `<span class="pts">+${e.weight}</span>` : ""}
          ${e.source === "ocr" && e.ocr_confidence != null ? `<span class="chip" title="OCR confidence">${e.ocr_confidence.toFixed(2)}</span>` : ""}
          ${pageChip(e, `c${i}`)}</div></li>`).join("")}</ul>`
    : "";  // the explanation above already says why nothing matched

  const fields = g.field_checks;
  const fieldsHtml = fields.length ? `<table class="checks">
      <tr><th></th><th>Content</th><th>Found text</th><th></th></tr>
      ${fields.map((f, i) => {
        const mark = f.found ? `<span class="mark yes" title="Found">✓</span>`
          : f.required ? `<span class="mark no" title="Required, not found">✕</span>`
          : `<span class="mark opt" title="Optional, not found">–</span>`;
        const e = f.evidence[0];
        return `<tr><td>${mark}</td>
          <td><div class="fname">${esc(pretty(f.name))}</div>
            <span class="chip">${f.required ? "required" : "optional"}</span></td>
          <td>${e ? `<span class="quote">${esc(e.matched_text)}</span>` : `<span class="muted small">${esc(f.description)}</span>`}
            ${f.note ? `<div class="note">${esc(f.note)}</div>` : ""}</td>
          <td>${e ? pageChip(e, `f${i}.0`) : ""}</td></tr>`;
      }).join("")}</table>`
    : `<p class="none">No content checks: ${g.validation_status === "rejected" ? "the document was rejected" : "the type is unknown"}.</p>`;

  const issues = g.warnings;
  const issuesHtml = issues.length ? `<ul class="issues">${issues.map((i) => `
      <li><span class="badge sev-${esc(i.severity)}">${esc(i.severity)}</span>
        <div>${esc(i.message)}${i.pages.length ? ` <span class="muted small">(page ${i.pages.join(", ")})</span>` : ""}</div>
        <span class="ded">${i.deduction ? `−${i.deduction}` : ""}</span></li>`).join("")}</ul>`
    : `<p class="none">No issues found.</p>`;

  const titles = g.page_titles.length > 1 ? `<div class="panel"><header><h2>Titles per page</h2>
      <span class="muted">used to spot several documents in one file</span></header><div class="body">
      <ul class="ev-list">${g.page_titles.map((e, i) => `<li><div><div class="ev-desc">${esc(TYPE_LABEL[RULE_PREFIX[e.rule_id.split(".")[0]]] || e.rule_id)}</div>
        <span class="quote">${esc(e.matched_text)}</span></div><div class="ev-meta">${pageChip(e, `t${i}`)}</div></li>`).join("")}</ul></div></div>` : "";

  $("#tab-overview").innerHTML = `<div class="grid-2">
    <div>
      <div class="panel"><header><h2>Why this type</h2><span class="muted">rules ${esc(g.rules_version)}</span></header>
        <div class="body"><p class="explain">${esc(g.classification_explanation)}</p>${scores}${evHtml}</div></div>
      ${titles}
    </div>
    <div>
      <div class="panel"><header><h2>Content checks</h2>
        <span class="muted">${fields.filter((f) => f.found).length} of ${fields.length} found</span></header>
        <div class="body">${fieldsHtml}</div></div>
      <div class="panel"><header><h2>Issues</h2><span class="muted">deductions from 100</span></header>
        <div class="body">${issuesHtml}</div></div>
    </div></div>`;
}

// ------------------------------------------------------------------ pages
function pct(v, total) { return `${(100 * v) / total}%`; }

function boxStyle(b, p) {
  return `left:${pct(b[0], p.width)};top:${pct(b[1], p.height)};width:${pct(b[2] - b[0], p.width)};height:${pct(b[3] - b[1], p.height)}`;
}

function renderPages() {
  const { meta, parsed, gating: g } = state.current;
  const el = $("#tab-pages");
  if (!parsed.pages.length) {
    el.innerHTML = `<p class="none">No pages could be read from this file.${parsed.errors.length ? " " + esc(parsed.errors.join(" ")) : ""}</p>`;
    return;
  }
  const p = parsed.pages.find((x) => x.page_number === state.page) || parsed.pages[0];
  state.page = p.page_number;
  const ev = allEvidence(g).filter((x) => x.e.page_number === p.page_number && x.e.bbox);
  const v = state.view;

  const nav = parsed.pages.map((x) => `<button data-page="${x.page_number}" class="${x.page_number === p.page_number ? "active" : ""}">
      Page ${x.page_number}<span class="pn-sub">${esc(x.method)}${x.ocr_mean_confidence != null ? ` · ${x.ocr_mean_confidence.toFixed(2)}` : ""}</span></button>`).join("");

  const blocks = p.blocks.map((b, i) => {
    const c = b.confidence;
    const cls = v.confColor && c != null ? (c < 0.5 ? "low" : c < 0.8 ? "mid" : "") : "";
    return `<div class="box ${cls}" data-block="${i}" style="${boxStyle(b.bbox, p)}"
      title="${esc(b.text)}${c != null ? ` (OCR ${c.toFixed(2)})` : ""}"></div>`;
  }).join("");
  const evBoxes = ev.map((x) => `<div class="ev ${x.kind} ${state.focus === x.key ? "focus" : ""}" data-ev="${x.key}"
      style="${boxStyle(x.e.bbox, p)}"></div>`).join("");

  const canShow = !["error", "skipped"].includes(p.method) || meta.file_type === "pdf";
  const viewer = canShow ? `<div class="page-wrap ${v.blocks ? "" : "hide-blocks"} ${v.evidence ? "" : "hide-ev"}">
      <img src="/api/documents/${meta.id}/pages/${p.page_number}.png" alt="Page ${p.page_number}"
        onerror="this.parentElement.innerHTML='<div class=&quot;page-msg&quot;>This page cannot be shown.</div>'">
      ${blocks}${evBoxes}</div>`
    : `<div class="page-wrap"><div class="page-msg">This page cannot be shown.</div></div>`;

  const focused = allEvidence(g).find((x) => x.key === state.focus);
  el.innerHTML = `<div class="pages-layout">
    <nav class="page-nav">${nav}</nav>
    <div>
      <div class="viewer-tools">
        <label><input type="checkbox" data-view="blocks" ${v.blocks ? "checked" : ""}> Text boxes (${p.blocks.length})</label>
        <label><input type="checkbox" data-view="evidence" ${v.evidence ? "checked" : ""}> Evidence (${ev.length})</label>
        <label><input type="checkbox" data-view="confColor" ${v.confColor ? "checked" : ""} ${p.ocr_applied ? "" : "disabled"}> Colour OCR lines by confidence</label>
        <span class="legend"><span><i style="background:rgb(var(--ev-cls))"></i>Type</span>
          <span><i style="background:rgb(var(--ev-field))"></i>Content</span>
          <span><i style="background:rgb(var(--ev-title))"></i>Title</span></span>
      </div>
      ${viewer}
    </div>
    <aside class="page-side">
      <div class="panel"><header><h2>Page ${p.page_number}</h2></header><div class="body">
        <dl class="kv">
          <dt>Read by</dt><dd>${p.method === "native" ? "Digital text" : p.method === "ocr" ? "OCR" : esc(p.method)}</dd>
          <dt>Characters</dt><dd>${p.char_count}</dd>
          <dt>Text boxes</dt><dd>${p.blocks.length}</dd>
          ${p.ocr_mean_confidence != null ? `<dt>OCR confidence</dt><dd>${p.ocr_mean_confidence.toFixed(2)}</dd>` : ""}
          <dt>Images cover</dt><dd>${Math.round(p.image_coverage * 100)}%</dd>
          <dt>Tables</dt><dd>${p.tables.length}</dd>
          <dt>Time</dt><dd>${(p.processing_ms / 1000).toFixed(1)} s</dd>
        </dl>
        ${p.error ? `<p class="note">${esc(p.error)}</p>` : ""}
        ${p.warnings.map((w) => `<p class="note">${esc(w)}</p>`).join("")}
        <div class="picked" id="picked">${focused ? pickedHtml(focused) : `<span class="muted small">Click a text box to see what was read.</span>`}</div>
      </div></div>
    </aside></div>`;

  if (state.focus) $(`.ev[data-ev="${CSS.escape(state.focus)}"]`, el)?.scrollIntoView({ block: "center", behavior: "smooth" });
}

function pickedHtml(x) {
  const what = x.kind === "cls" ? "Type evidence" : x.kind === "title" ? "Page title" : `Content: ${pretty(x.field.name)}`;
  return `<b>${esc(what)}</b>${x.e.description ? `<div class="muted small">${esc(x.e.description)}</div>` : ""}
    <span class="quote">${esc(x.e.matched_text)}</span>
    ${x.e.bbox ? "" : `<div class="note">The text spans several boxes, so no single box is highlighted.</div>`}`;
}

// ------------------------------------------------------------------ text + json
function renderText() {
  const { parsed } = state.current;
  $("#tab-text").innerHTML = parsed.pages.map((p) => `
    <div class="panel text-page"><header><h2>Page ${p.page_number}</h2>
      <span class="muted">${esc(p.method)}${p.ocr_mean_confidence != null ? ` · OCR ${p.ocr_mean_confidence.toFixed(2)}` : ""} · ${p.char_count} characters</span></header>
      ${p.text ? `<pre>${esc(p.text)}</pre>` : `<p class="none" style="padding:14px">No text on this page.</p>`}
      ${p.tables.map((t) => `<div class="muted small" style="padding:0 14px 6px">Table ${t.table_index + 1}: ${t.n_rows} × ${t.n_cols}</div>
        <table class="data">${t.rows.map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</table>`).join("")}
    </div>`).join("") || `<p class="none">No pages could be read.${parsed.errors.length ? " " + esc(parsed.errors.join(" ")) : ""}</p>`;
}

function renderJson() {
  const { meta, gating, parsed } = state.current;
  $("#tab-json").innerHTML = `<div class="panel json">
    <header><h2>Results</h2><span class="muted">
      <a href="/api/documents/${meta.id}/gating.json" download>gating.json</a> ·
      <a href="/api/documents/${meta.id}/parsed.json" download>parsed.json</a></span></header>
    <details open><summary>Layer 2: gating result</summary><pre>${esc(JSON.stringify(gating, null, 2))}</pre></details>
    <details id="parsed-json"><summary>Layer 1: parsed document (${parsed.pages.length} pages)</summary><pre></pre></details>
  </div>`;
  // the parsed JSON can be large: only build it when opened
  $("#parsed-json").addEventListener("toggle", (e) => {
    const pre = $("pre", e.target);
    if (e.target.open && !pre.textContent) pre.textContent = JSON.stringify(parsed, null, 2);
  });
}

// ------------------------------------------------------------------ events
function wire() {
  const input = $("#file-input"), drop = $("#drop");
  input.addEventListener("change", () => { enqueue([...input.files]); input.value = ""; });
  drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } });
  for (const ev of ["dragenter", "dragover"]) drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add("over"); });
  for (const ev of ["dragleave", "drop"]) drop.addEventListener(ev, () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => { e.preventDefault(); enqueue([...e.dataTransfer.files]); });
  // dropping a file anywhere else must not make the browser navigate away to it
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", (e) => e.preventDefault());

  $("#filter").addEventListener("input", renderList);
  $("#doc-list").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-id]");
    if (b) selectDoc(b.dataset.id);
  });

  $(".tabs").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-tab]");
    if (!b) return;
    state.tab = b.dataset.tab;
    renderTabs();
  });

  $("#tab-overview").addEventListener("click", (e) => {
    const b = e.target.closest("[data-goto]");
    if (!b) return;
    const x = allEvidence(state.current.gating).find((y) => y.key === b.dataset.goto);
    state.page = x.e.page_number;
    state.focus = x.key;
    state.tab = "pages";
    renderTabs();
  });

  $("#tab-pages").addEventListener("click", (e) => {
    const nav = e.target.closest("button[data-page]");
    if (nav) { state.page = Number(nav.dataset.page); state.focus = null; renderPages(); return; }
    const box = e.target.closest(".box");
    if (box) {
      const p = state.current.parsed.pages.find((x) => x.page_number === state.page);
      const b = p.blocks[Number(box.dataset.block)];
      $("#picked").innerHTML = `<b>${b.source === "ocr" ? "OCR line" : "Text block"} #${b.reading_order + 1}</b>
        ${b.confidence != null ? `<div class="muted small">OCR confidence ${b.confidence.toFixed(2)}</div>` : ""}
        <span class="quote">${esc(b.text)}</span>`;
    }
  });
  $("#tab-pages").addEventListener("change", (e) => {
    const key = e.target.dataset.view;
    if (!key) return;
    state.view[key] = e.target.checked;
    renderPages();
  });

  $("#btn-regate").addEventListener("click", async (e) => {
    const id = state.current.meta.id;
    e.target.disabled = true;
    try {
      await api(`/api/documents/${id}/regate`, { method: "POST" });
      await loadList();
      await selectDoc(id, { keepTab: true });
      toast("Checks re-run with the current rules.");
    } catch (err) { toast(err.message); }
    e.target.disabled = false;
  });

  $("#btn-delete").addEventListener("click", async () => {
    const { id, file_name } = state.current.meta;
    if (!confirm(`Delete “${file_name}” and its results from this computer?`)) return;
    try {
      await api(`/api/documents/${id}`, { method: "DELETE" });
      await loadList();
      showEmpty();
      toast("Deleted.");
    } catch (err) { toast(err.message); }
  });
}

async function init() {
  wire();
  await refreshStatus();
  setInterval(() => { if (!document.hidden) refreshStatus(); }, 2000);
  try { await loadList(); } catch (err) { toast(err.message); }
  const id = location.hash.slice(1);
  if (/^[0-9a-f]{16}$/.test(id)) selectDoc(id);
}

init();
