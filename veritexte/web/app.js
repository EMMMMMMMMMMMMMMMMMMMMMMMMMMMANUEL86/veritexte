/* VériTexte — interface web (aucune dépendance, aucun outil de construction). */
"use strict";

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

const KIND_LABEL = { copie: "Copie exacte", reformulation: "Reformulation", traduction: "Traduction" };
const SOURCE_LABEL = { local: "Base locale", wikipedia: "Wikipédia", hal: "HAL", openalex: "OpenAlex", core: "CORE", arxiv: "arXiv" };
const EXTENSIONS = [".pdf", ".docx", ".odt", ".txt"];
const CHUNK_CHARS = 20000;

/* Jeton d'accès (version PC) : passé une fois dans l'adresse, puis gardé pour la session. */
const TOKEN = (() => {
  const given = new URLSearchParams(location.search).get("jeton");
  if (given) {
    sessionStorage.setItem("veritexte.jeton", given);
    history.replaceState(null, "", location.pathname + location.hash);
  }
  return sessionStorage.getItem("veritexte.jeton");
})();
const AUTH = TOKEN ? { "X-VeriTexte-Jeton": TOKEN } : {};
/* Dans la version PC, les fichiers sont enregistrés par une boîte de dialogue native. */
const desktop = () => window.pywebview?.api?.enregistrer ? window.pywebview.api : null;

const state = {
  health: null,
  jobId: null,
  report: null,
  text: "",
  pages: [],
  sourceFilter: null, // index de la source affichée seule, ou null
  polling: null,
};

/* ------------------------------------------------------------------ */
/* Outils                                                               */
/* ------------------------------------------------------------------ */

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}
function safeUrl(url) {
  try {
    const u = new URL(url);
    return u.protocol === "https:" || u.protocol === "http:" ? u.href : null;
  } catch { return null; }
}
function excerpt(start, end, max = 180) {
  const s = state.text.slice(start, end).replace(/\s+/g, " ").trim();
  return s.length > max ? s.slice(0, max - 1).trimEnd() + "…" : s;
}
function fmtNumber(n) { return Number(n).toLocaleString("fr-FR"); }
function fmtPercent(n) { return `${Number(n).toLocaleString("fr-FR", { maximumFractionDigits: 1 })} %`; }
function fmtSize(bytes) { return bytes >= 1048576 ? `${(bytes / 1048576).toFixed(1)} Mo` : `${Math.ceil(bytes / 1024)} Ko`; }

async function api(path, options = {}) {
  const res = await fetch(path, { ...options, headers: { ...AUTH, ...(options.headers || {}) } });
  if (!res.ok) {
    let detail = `Erreur ${res.status}`;
    try { const body = await res.json(); if (body.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail); } catch {}
    throw new Error(detail);
  }
  return res.status === 204 ? null : res.json();
}

/* ------------------------------------------------------------------ */
/* Navigation                                                           */
/* ------------------------------------------------------------------ */

function showView(name) {
  for (const v of $$(".view")) v.hidden = v.id !== `view-${name}`;
  const nav = ["envoi", "progress", "report"].includes(name) ? "analyser" : name;
  for (const a of $$("[data-nav]")) a.classList.toggle("active", a.dataset.nav === nav);
  window.scrollTo(0, 0);
}

function route() {
  const hash = location.hash.replace("#", "") || "analyser";
  if (hash === "base") { showView("base"); loadBase(); }
  else if (hash === "apropos") showView("apropos");
  else if (state.report) showView("report");
  else if (state.jobId) showView("progress");
  else showView("envoi");
}

/* ------------------------------------------------------------------ */
/* Envoi                                                                */
/* ------------------------------------------------------------------ */

function maxBytes() { return (state.health?.max_mb || 70) * 1048576; }

function checkFile(file) {
  const ext = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
  if (!EXTENSIONS.includes(ext)) return `Format « ${ext} » non pris en charge : PDF, DOCX, ODT ou TXT.`;
  if (file.size === 0) return "Ce fichier est vide.";
  if (file.size > maxBytes()) return `Fichier trop lourd (${fmtSize(file.size)}) : ${state.health?.max_mb || 70} Mo au maximum.`;
  return null;
}

function upload(path, file, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", path);
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    if (TOKEN) xhr.setRequestHeader("X-VeriTexte-Jeton", TOKEN);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded / e.total); };
    xhr.onload = () => {
      let body = null;
      try { body = JSON.parse(xhr.responseText); } catch {}
      if (xhr.status >= 200 && xhr.status < 300) resolve(body);
      else reject(new Error(body?.detail || `Erreur ${xhr.status}`));
    };
    xhr.onerror = () => reject(new Error("Connexion au serveur impossible."));
    xhr.send(file);
  });
}

async function startAnalysis(file) {
  const problem = checkFile(file);
  const errorBox = $("#upload-error");
  if (problem) { errorBox.textContent = problem; errorBox.hidden = false; return; }
  errorBox.hidden = true;

  state.report = null;
  state.jobId = "envoi";
  $("#progress-file").textContent = `${file.name} — ${fmtSize(file.size)}`;
  $("#progress-error").hidden = true;
  $("#btn-cancel-view").hidden = true;
  $("#progress-title").textContent = "Envoi du fichier";
  setProgress(0, "Envoi du fichier…");
  location.hash = "analyser";
  showView("progress");

  const params = new URLSearchParams({
    filename: file.name,
    en_ligne: $("#opt-online").checked,
    reformulation: $("#opt-rephrase").checked,
    ia: $("#opt-ai").checked,
  });
  try {
    const { id } = await upload(`/api/analyses?${params}`, file, (f) => setProgress(f * 100, `Envoi du fichier… ${Math.round(f * 100)} %`));
    state.jobId = id;
    localStorage.setItem("veritexte.job", id);
    $("#progress-title").textContent = "Analyse en cours";
    pollJob();
  } catch (err) {
    showProgressError(err.message);
  }
}

function setProgress(percent, message) {
  $("#progress-fill").style.width = `${Math.max(0, Math.min(100, percent))}%`;
  $("#progress-bar").setAttribute("aria-valuenow", Math.round(percent));
  if (message) $("#progress-message").textContent = message;
}

function showProgressError(message) {
  state.jobId = null;
  localStorage.removeItem("veritexte.job");
  $("#progress-title").textContent = "L'analyse n'a pas pu aboutir";
  $("#progress-error").textContent = message;
  $("#progress-error").hidden = false;
  $("#btn-cancel-view").hidden = false;
}

function pollJob() {
  clearTimeout(state.polling);
  const id = state.jobId;
  const tick = async () => {
    if (state.jobId !== id) return;
    try {
      const job = await api(`/api/analyses/${id}`);
      if (job.status === "termine") { await openReport(job); return; }
      if (job.status === "erreur") { showProgressError(job.error || "Erreur inconnue."); return; }
      setProgress(job.progress * 100, job.message);
      state.polling = setTimeout(tick, 800);
    } catch (err) {
      showProgressError(err.message);
    }
  };
  tick();
}

/* ------------------------------------------------------------------ */
/* Rapport                                                              */
/* ------------------------------------------------------------------ */

async function openReport(job) {
  const data = await api(`/api/analyses/${job.id}/texte`);
  state.report = job.report;
  state.text = data.text || "";
  state.pages = data.pages || [];
  state.sourceFilter = null;
  renderReport();
  if (!location.hash || location.hash === "#analyser") showView("report");
}

function renderReport() {
  const r = state.report;
  $("#r-title").textContent = r.file_name;
  $("#r-meta").textContent =
    `${r.pages} page(s) · ${fmtNumber(r.words)} mots · langue : ${r.language} · analysé en ${Math.round(r.duration_s)} s`;
  $("#btn-pdf").href = `/api/analyses/${state.jobId}/rapport.pdf` + (TOKEN ? `?jeton=${encodeURIComponent(TOKEN)}` : "");

  $("#s-score").textContent = fmtPercent(r.score);
  $("#s-score-sub").textContent = "du texte se retrouve dans une source (citations et bibliographie exclues)";
  $("#s-copy").textContent = fmtPercent(r.score_copy);
  $("#s-rephrase").textContent = fmtPercent(r.score_rephrased);
  $("#s-cited").textContent = `${fmtPercent(r.score_with_citations)} en comptant les citations`;

  const ai = r.ai;
  $("#stat-ai").hidden = !ai;
  if (ai) {
    $("#s-ai").textContent = ai.level.charAt(0).toUpperCase() + ai.level.slice(1);
    $("#s-ai").className = `stat-value level ${ai.level}`;
    $("#s-ai-sub").textContent = ai.words_analyzed
      ? `${fmtPercent(ai.share_high)} élevé · ${fmtPercent(ai.share_moderate)} modéré — ${ai.model_used ? "style + modèle de langue" : "style seulement"}`
      : "pas assez de texte rédigé";
  }

  const warnings = $("#r-warnings");
  warnings.replaceChildren(...r.warnings.map((w) => el("li", {}, w)));

  renderSources();
  renderAi();
  renderStyle();
  renderDocument();
}

function sourcePassages(si) {
  return state.report.sources[si].passages.map((p, pi) => ({ ...p, key: `p-${si}-${pi}` }));
}

function renderSources() {
  const panel = $("#tab-sources");
  const sources = state.report.sources;
  $("#c-sources").textContent = sources.length ? `(${sources.length})` : "";
  if (!sources.length) {
    panel.replaceChildren(el("p", { class: "empty" }, "Aucune source trouvée. Le texte ne ressemble à aucun document de la base ni des sources en ligne consultées."));
    return;
  }
  panel.replaceChildren(...sources.map((s, si) => {
    const url = s.url && safeUrl(s.url);
    const list = el("ul", { class: "passages", hidden: true },
      sourcePassages(si).map((p) => {
        const cls = p.cited ? "cite" : p.kind;
        const label = `p. ${p.page} · ${KIND_LABEL[p.kind] || p.kind}${p.kind !== "copie" ? ` (${p.similarity.toFixed(2)})` : ""}${p.cited ? " · cité" : ""}`;
        return el("li", { class: `passage ${cls}`, tabindex: 0, title: "Voir dans le texte",
          onclick: () => scrollToMark(p.key), onkeydown: (e) => { if (e.key === "Enter") scrollToMark(p.key); } },
          el("div", { class: "muted" }, label),
          el("div", {}, excerpt(p.start, p.end)),
          el("div", { class: "src" }, `Source : « ${p.source_excerpt.slice(0, 220)}${p.source_excerpt.length > 220 ? "…" : ""} »`));
      }));
    const toggle = el("button", { class: "btn small", type: "button",
      onclick: () => { list.hidden = !list.hidden; toggle.textContent = list.hidden ? `Passages (${s.passages.length})` : "Masquer"; } },
      `Passages (${s.passages.length})`);
    const filter = el("button", { class: "btn small", type: "button", onclick: () => setSourceFilter(si) }, "Surligner seulement");
    return el("div", { class: `item${state.sourceFilter === si ? " selected" : ""}`, id: `src-${si}` },
      el("div", { class: "item-head" },
        el("span", { class: "item-rank" }, `${si + 1}.`),
        el("span", { class: "item-title" }, s.title),
        el("span", { class: "item-score" }, fmtPercent(s.score))),
      el("div", { class: "item-meta" },
        el("span", { class: "badge" }, SOURCE_LABEL[s.source] || s.source), " ",
        `${fmtNumber(s.copied_words)} mots copiés · ${fmtNumber(s.rephrased_words)} reformulés`,
        url ? el("div", {}, el("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, url)) : null),
      el("div", { class: "item-actions" }, toggle, filter),
      list);
  }));
}

function renderAi() {
  const panel = $("#tab-ia");
  const ai = state.report.ai;
  if (!ai) {
    $("#c-ia").textContent = "";
    panel.replaceChildren(el("p", { class: "empty" }, "Indices IA non demandés pour cette analyse."));
    return;
  }
  const flagged = ai.segments.filter((s) => s.level !== "faible");
  const withSigns = ai.segments.filter((s) => s.level === "faible" && s.signs.length);
  $("#c-ia").textContent = flagged.length ? `(${flagged.length})` : "";
  const item = (seg, i) => el("li", { class: "passage ia", tabindex: 0, onclick: () => scrollToMark(`ai-${i}`),
    onkeydown: (e) => { if (e.key === "Enter") scrollToMark(`ai-${i}`); } },
    el("div", {}, el("span", { class: `badge ${seg.level}` }, seg.level), ` p. ${seg.page}`),
    el("div", {}, excerpt(seg.start, seg.end, 160)),
    seg.reasons.length ? el("ul", { class: "reasons" }, seg.reasons.map((r) => el("li", {}, r))) : null,
    seg.signs.length ? el("div", { class: "signs" }, "Signes : ", seg.signs.slice(0, 6).map((s) => `« ${s.excerpt} »`).join(", ")) : null);
  const index = new Map(ai.segments.map((s, i) => [s, i]));
  panel.replaceChildren(
    el("p", { class: "note" }, ai.disclaimer),
    flagged.length
      ? el("ul", { class: "passages" }, flagged.map((s) => item(s, index.get(s))))
      : el("p", { class: "empty" }, "Aucun passage au niveau modéré ou élevé."),
    withSigns.length ? el("h3", { class: "small muted" }, "Signes isolés (indice faible)") : null,
    withSigns.length ? el("ul", { class: "passages" }, withSigns.map((s) => item(s, index.get(s)))) : null,
  );
}

function renderStyle() {
  const panel = $("#tab-style");
  const breaks = state.report.style_breaks;
  $("#c-style").textContent = breaks.length ? `(${breaks.length})` : "";
  panel.replaceChildren(
    el("p", { class: "note" }, "Passages dont le style (longueur des phrases et des mots, vocabulaire, ponctuation, langue) tranche avec le reste du document. À relire : texte d'un autre auteur, ou simplement partie plus technique."),
    breaks.length
      ? el("ul", { class: "passages" }, breaks.map((b, i) => el("li", { class: "passage style", tabindex: 0,
          onclick: () => scrollToMark(`st-${i}`), onkeydown: (e) => { if (e.key === "Enter") scrollToMark(`st-${i}`); } },
          el("div", { class: "muted" }, `p. ${b.page}`),
          el("div", {}, excerpt(b.start, b.end, 160)),
          el("ul", { class: "reasons" }, b.reasons.map((r) => el("li", {}, r))))))
      : el("p", { class: "empty" }, "Aucune rupture de style (ou document trop court : 1 500 mots au moins)."));
}

function setSourceFilter(si) {
  state.sourceFilter = state.sourceFilter === si ? null : si;
  $("#filter-info").hidden = state.sourceFilter === null;
  if (state.sourceFilter !== null) $("#filter-name").textContent = state.report.sources[si].title;
  for (const [i, node] of $$("#tab-sources .item").entries()) node.classList.toggle("selected", i === state.sourceFilter);
  renderDocument();
}

/* Marques à surligner : passages des sources, indices IA, ruptures de style. */
function collectMarks() {
  const r = state.report;
  const marks = [];
  r.sources.forEach((s, si) => {
    if (state.sourceFilter !== null && state.sourceFilter !== si) return;
    sourcePassages(si).forEach((p) => {
      const kind = p.cited ? "cite" : p.kind;
      const title = `${s.title} — ${KIND_LABEL[p.kind] || p.kind}${p.kind !== "copie" ? ` (similarité ${p.similarity.toFixed(2)})` : ""}${p.cited ? " — cité, non compté" : ""}`;
      marks.push({ start: p.start, end: p.end, key: p.key, layer: "src", cls: kind, rank: { copie: 0, traduction: 1, reformulation: 2, cite: 3 }[kind] ?? 4, title, source: si });
    });
  });
  if (r.ai) r.ai.segments.forEach((seg, i) => {
    if (seg.level === "faible") return;
    marks.push({ start: seg.start, end: seg.end, key: `ai-${i}`, layer: "ia", cls: `ia ${seg.level}`,
      title: `Indice IA ${seg.level}${seg.reasons.length ? " : " + seg.reasons.join(" ; ") : ""}` });
  });
  r.style_breaks.forEach((b, i) => marks.push({ start: b.start, end: b.end, key: `st-${i}`, layer: "style", cls: "style",
    title: `Rupture de style : ${b.reasons.join(" ; ")}` }));
  return marks.filter((m) => m.end > m.start);
}

function renderDocument() {
  const text = state.text;
  const marks = collectMarks().sort((a, b) => a.start - b.start);

  // Points de coupure : bords des marques, débuts de page, découpage en blocs.
  const cuts = new Set([0, text.length]);
  for (const m of marks) { cuts.add(m.start); cuts.add(Math.min(m.end, text.length)); }
  const pageStarts = new Map();
  if (state.pages.length > 1) state.pages.forEach(([start], i) => { if (i > 0) { pageStarts.set(start, i + 1); cuts.add(start); } });
  const chunkStarts = new Set();
  for (let pos = CHUNK_CHARS; pos < text.length; pos += CHUNK_CHARS) {
    const nl = text.indexOf("\n", pos);
    if (nl < 0) break;
    chunkStarts.add(nl + 1); cuts.add(nl + 1);
    pos = nl + 1;
  }
  for (const p of pageStarts.keys()) chunkStarts.add(p);
  const points = [...cuts].sort((a, b) => a - b);

  const parts = ['<div class="chunk">'];
  const active = [];
  const seen = new Set();
  let next = 0;
  for (let i = 0; i < points.length - 1; i++) {
    const a = points[i], b = points[i + 1];
    if (chunkStarts.has(a) && a > 0) parts.push('</div><div class="chunk">');
    if (pageStarts.has(a)) parts.push(`<span class="page-mark">Page ${pageStarts.get(a)}</span>`);
    for (let j = active.length - 1; j >= 0; j--) if (active[j].end <= a) active.splice(j, 1);
    while (next < marks.length && marks[next].start <= a) { if (marks[next].end > a) active.push(marks[next]); next++; }
    const piece = esc(text.slice(a, b));
    if (!active.length) { parts.push(piece); continue; }
    const src = active.filter((m) => m.layer === "src").sort((x, y) => x.rank - y.rank)[0];
    const others = active.filter((m) => m.layer !== "src");
    const classes = ["m"];
    if (src) classes.push(src.cls);
    for (const m of others) classes.push(m.cls);
    const titles = [src, ...others].filter(Boolean).map((m) => m.title).join("\n");
    const ids = [src, ...others].filter((m) => m && !seen.has(m.key));
    for (const m of ids) seen.add(m.key);
    const anchors = ids.map((m) => `<a id="mk-${m.key}" class="anchor"></a>`).join("");
    const data = src ? ` data-source="${src.source}"` : "";
    parts.push(`${anchors}<span class="${esc(classes.join(" "))}" title="${esc(titles)}"${data}>${piece}</span>`);
  }
  parts.push("</div>");
  const doc = $("#doc");
  doc.innerHTML = parts.join("");
  applyLayers();
}

function applyLayers() {
  const doc = $("#doc");
  for (const box of $$(".doc-toolbar [data-layer]")) doc.classList.toggle(`hide-${box.dataset.layer}`, !box.checked);
}

function scrollToMark(key) {
  const anchor = document.getElementById(`mk-${key}`);
  if (!anchor) return;
  // Les blocs hors écran ne sont pas mis en page (content-visibility) : on force le défilement en deux temps.
  anchor.scrollIntoView({ block: "center" });
  requestAnimationFrame(() => {
    anchor.scrollIntoView({ behavior: "smooth", block: "center" });
    let span = anchor.nextElementSibling;
    while (span && !span.classList.contains("m")) span = span.nextElementSibling;
    if (span) { span.classList.remove("flash"); void span.offsetWidth; span.classList.add("flash"); }
  });
}

/* Clic dans le texte : ouvre la source correspondante dans le panneau. */
function onDocClick(e) {
  const span = e.target.closest(".m[data-source]");
  if (!span) return;
  selectTab("sources");
  const item = document.getElementById(`src-${span.dataset.source}`);
  if (item) {
    item.scrollIntoView({ behavior: "smooth", block: "nearest" });
    for (const n of $$("#tab-sources .item")) n.classList.toggle("selected", n === item);
  }
}

function selectTab(name) {
  for (const b of $$(".tabs [data-tab]")) b.setAttribute("aria-selected", String(b.dataset.tab === name));
  for (const p of $$(".tab-panel")) p.hidden = p.id !== `tab-${name}`;
}

/* Message bref, non bloquant (une alerte bloquerait la fenêtre de la version PC). */
function toast(message, isError = false) {
  const box = el("div", { class: `toast${isError ? " error" : ""}`, role: "status" }, message);
  document.body.append(box);
  setTimeout(() => box.remove(), 6000);
}

async function saveWithDialog(kind, e) {
  const pc = desktop();
  if (!pc) return false;
  e?.preventDefault();
  try {
    const path = await pc.enregistrer(state.jobId, kind, state.report.file_name);
    if (path) toast(`Enregistré : ${path}`);
  } catch (err) {
    toast(`Enregistrement impossible : ${err.message || err}`, true);
  }
  return true;
}

async function downloadJson() {
  if (await saveWithDialog("json")) return;
  const blob = new Blob([JSON.stringify(state.report, null, 2)], { type: "application/json" });
  const a = el("a", { href: URL.createObjectURL(blob), download: `${state.report.file_name.replace(/\.[^.]+$/, "")} - rapport VeriTexte.json` });
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

function newAnalysis() {
  clearTimeout(state.polling);
  state.jobId = null; state.report = null; state.text = ""; state.pages = [];
  localStorage.removeItem("veritexte.job");
  $("#file-input").value = "";
  location.hash = "analyser";
  showView("envoi");
}

/* ------------------------------------------------------------------ */
/* Base de comparaison                                                  */
/* ------------------------------------------------------------------ */

async function loadBase() {
  const tbody = $("#base-list");
  try {
    const docs = await api("/api/base");
    if (!docs.length) {
      tbody.replaceChildren(el("tr", {}, el("td", { colspan: 6, class: "muted" }, "La base est vide.")));
      return;
    }
    tbody.replaceChildren(...docs.map((d) => {
      const url = d.url && safeUrl(d.url);
      const date = d.added_at ? new Date(d.added_at * 1000) : null;
      return el("tr", {},
        el("td", {}, url ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer" }, d.title) : d.title),
        el("td", {}, SOURCE_LABEL[d.source] || d.source),
        el("td", {}, d.language || "?"),
        el("td", { class: "num" }, fmtNumber(d.words)),
        el("td", {}, date && !isNaN(date) ? date.toLocaleDateString("fr-FR") : ""),
        el("td", {}, el("button", { class: "btn small danger", type: "button", onclick: () => removeDoc(d) }, "Supprimer")));
    }));
  } catch (err) {
    tbody.replaceChildren(el("tr", {}, el("td", { colspan: 6, class: "error" }, err.message)));
  }
}

async function removeDoc(doc) {
  if (!confirm(`Retirer « ${doc.title} » de la base ?`)) return;
  try { await api(`/api/base/${doc.id}`, { method: "DELETE" }); } catch (err) { toast(err.message, true); }
  loadBase();
}

async function addDoc(e) {
  e.preventDefault();
  const file = $("#base-file").files[0];
  const status = $("#base-status");
  if (!file) return;
  const problem = checkFile(file);
  if (problem) { status.textContent = problem; return; }
  const params = new URLSearchParams({ filename: file.name });
  const title = $("#base-title").value.trim();
  if (title) params.set("title", title);
  status.textContent = "Envoi…";
  try {
    const doc = await upload(`/api/base?${params}`, file, (f) => { status.textContent = f < 1 ? `Envoi… ${Math.round(f * 100)} %` : "Lecture du document…"; });
    status.textContent = `« ${doc.title} » ajouté (${fmtNumber(doc.words)} mots).`;
    $("#base-form").reset();
    loadBase();
  } catch (err) {
    status.textContent = err.message;
  }
}

/* ------------------------------------------------------------------ */
/* Démarrage                                                            */
/* ------------------------------------------------------------------ */

function bind() {
  const drop = $("#dropzone");
  const input = $("#file-input");
  input.addEventListener("change", () => { if (input.files[0]) startAnalysis(input.files[0]); });
  drop.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); } });
  for (const type of ["dragenter", "dragover"]) drop.addEventListener(type, (e) => { e.preventDefault(); drop.classList.add("over"); });
  for (const type of ["dragleave", "drop"]) drop.addEventListener(type, () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => { e.preventDefault(); const f = e.dataTransfer.files[0]; if (f) startAnalysis(f); });

  $("#btn-new").addEventListener("click", newAnalysis);
  $("#btn-cancel-view").addEventListener("click", newAnalysis);
  $("#btn-json").addEventListener("click", downloadJson);
  $("#btn-pdf").addEventListener("click", (e) => { if (desktop()) saveWithDialog("pdf", e); });
  $("#filter-clear").addEventListener("click", () => setSourceFilter(state.sourceFilter));
  for (const b of $$(".tabs [data-tab]")) b.addEventListener("click", () => selectTab(b.dataset.tab));
  for (const box of $$(".doc-toolbar [data-layer]")) box.addEventListener("change", applyLayers);
  $("#doc").addEventListener("click", onDocClick);
  $("#base-form").addEventListener("submit", addDoc);
  window.addEventListener("hashchange", route);
}

async function init() {
  bind();
  try {
    state.health = await api("/api/sante");
    $("#limits").textContent = `PDF, DOCX, ODT ou TXT — ${state.health.max_mb} Mo au maximum`;
    if (!state.health.sources_en_ligne.length) { $("#opt-online").checked = false; $("#opt-online").disabled = true; }
    if (!state.health.reformulations) { $("#opt-rephrase").checked = false; $("#opt-rephrase").disabled = true; }
  } catch {
    $("#upload-error").textContent = "Le serveur VériTexte ne répond pas.";
    $("#upload-error").hidden = false;
  }
  // Reprend la dernière analyse (rechargement de la page pendant ou après l'analyse).
  const saved = localStorage.getItem("veritexte.job");
  if (saved) {
    try {
      const job = await api(`/api/analyses/${saved}`);
      state.jobId = saved;
      if (job.status === "termine") await openReport(job);
      else if (job.status === "erreur") { localStorage.removeItem("veritexte.job"); state.jobId = null; }
      else { $("#progress-file").textContent = job.file_name; pollJob(); }
    } catch { localStorage.removeItem("veritexte.job"); state.jobId = null; }
  }
  route();
  // Signe de vie : la version PC ouverte dans le navigateur s'arrête quand la page est fermée.
  setInterval(() => api("/api/sante").catch(() => {}), 30000);
}

init();
