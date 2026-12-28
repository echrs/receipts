"use strict";

const app = document.getElementById("app");
const money = new Intl.NumberFormat("hr-HR", { style: "currency", currency: "EUR" });
const PERIODS = [
  ["this_month", "This month"],
  ["prev_month", "Last month"],
  ["this_year", "This year"],
  ["all", "All time"],
  ["custom", "Custom"],
];
const COMPARE_LABEL = {
  this_month: "vs same days last month",
  prev_month: "vs the month before",
  this_year: "vs same period last year",
  custom: "vs previous period",
};

let categories = [];
let editor = null;
let navigationId = 0;

const savedState = {
  get(key, fallback) {
    try {
      const value = sessionStorage.getItem(key) ?? localStorage.getItem(key);
      return value === null ? fallback : JSON.parse(value);
    } catch { return fallback; }
  },
  set(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch {}
  },
  setForThisTab(key, value) {
    try { sessionStorage.setItem(key, JSON.stringify(value)); } catch {}
  },
  remove(key) {
    try { sessionStorage.removeItem(key); localStorage.removeItem(key); } catch {}
  },
};

let period = savedState.get("period", { key: "this_month", start: "", end: "" });

const trustedHtml = (s) => ({ __raw: String(s) });
const escapeHtml = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const toHtml = (v) => {
  if (v === null || v === undefined || v === false) return "";
  if (Array.isArray(v)) return v.map(toHtml).join("");
  if (typeof v === "object" && "__raw" in v) return v.__raw;
  return escapeHtml(v);
};
const html = (strings, ...values) => trustedHtml(strings.reduce((out, s, i) => out + s + (i < values.length ? toHtml(values[i]) : ""), ""));
const render = (view) => {
  app.innerHTML = view.__raw;
  $$(".months").forEach((el) => { el.scrollLeft = el.scrollWidth; });
};
const $ = (sel, root = app) => root.querySelector(sel);
const $$ = (sel, root = app) => [...root.querySelectorAll(sel)];

const fmtMoney = (n) => money.format(n || 0);
const fmtQty = (n) => (Number.isInteger(n) ? String(n) : n.toLocaleString("hr-HR", { maximumFractionDigits: 3 }));
const shortMoney = (n) => (n >= 100 ? String(Math.round(n)) : n.toFixed(n >= 10 ? 0 : 1).replace(".", ","));
const localIso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
const fmtDate = (iso) => new Date(iso + "T00:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" });
const monthLabel = (ym, withYear) => {
  const d = new Date(ym + "-01T00:00:00");
  return d.toLocaleDateString("en-GB", withYear ? { month: "short", year: "2-digit" } : { month: "short" });
};

class ApiError extends Error {
  constructor(status, body) {
    super(body.detail || `Request failed (${status})`);
    this.status = status;
    this.body = body;
  }
}

async function api(path, options = {}) {
  const init = { ...options, headers: { ...(options.headers || {}) } };
  if (init.json !== undefined) {
    init.body = JSON.stringify(init.json);
    init.headers["Content-Type"] = "application/json";
    delete init.json;
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch {
    throw new ApiError(0, { detail: "Can't reach the server. Is it running?" });
  }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (typeof body.detail !== "string") body.detail = Array.isArray(body.detail) ? body.detail.map((d) => d.msg).join("; ") : undefined;
    throw new ApiError(res.status, body);
  }
  return body;
}

async function whileHere(request) {
  const startedOn = navigationId;
  const neverSettles = new Promise(() => {});
  try {
    const result = await request;
    return navigationId === startedOn ? result : neverSettles;
  } catch (err) {
    if (navigationId === startedOn) throw err;
    return neverSettles;
  }
}

const periodQuery = () => {
  const p = new URLSearchParams({ period: period.key });
  if (period.key === "custom") { p.set("start", period.start); p.set("end", period.end); }
  return p.toString();
};

const categoryOptions = (selected) =>
  categories.map((c) => html`<option value="${c.id}" ${trustedHtml(c.id === selected ? "selected" : "")}>${c.name}</option>`);

const errorView = (err) => html`<div class="banner error" role="alert">${err.message}</div>`;
const showErrorIn = (sel, err) => {
  const box = $(sel);
  if (!box) return;
  box.innerHTML = errorView(err).__raw;
  box.scrollIntoView({ block: "center" });
};
const showNoticeUntilNextScreen = (message, view = errorView({ message })) => {
  document.getElementById("notice").innerHTML = view.__raw;
};
const clearNotice = () => { document.getElementById("notice").innerHTML = ""; };
const orError = (view) => view.catch((err) => render(errorView(err)));
const loading = () => render(html`<div class="spinner" role="status" aria-label="Loading"></div>`);

function periodPicker() {
  return html`
    <div class="chips" role="group" aria-label="Period">
      ${PERIODS.map(([key, label]) => html`<button class="chip" data-period="${key}" aria-pressed="${period.key === key}">${label}</button>`)}
    </div>
    ${period.key === "custom" ? html`
      <div class="custom-range">
        <div><label for="p-start">From</label><input type="date" id="p-start" value="${period.start}"></div>
        <div><label for="p-end">To</label><input type="date" id="p-end" value="${period.end}"></div>
      </div>` : ""}`;
}

function bindPeriodPicker(view) {
  const onChange = async () => {
    try {
      await view();
    } catch (err) {
      render(html`${periodPicker()}${errorView(err)}`);
      bindPeriodPicker(view);
    }
  };
  $$("[data-period]").forEach((btn) => btn.addEventListener("click", () => {
    const key = btn.dataset.period;
    if (key === "custom" && !period.start) {
      const today = new Date();
      period = { key, start: localIso(new Date(today.getFullYear(), today.getMonth(), 1)), end: localIso(today) };
    } else {
      period = { ...period, key };
    }
    savedState.set("period", period);
    onChange();
  }));
  $$("#p-start, #p-end").forEach((input) => input.addEventListener("change", () => {
    period = { ...period, start: $("#p-start").value, end: $("#p-end").value };
    savedState.set("period", period);
    if (period.start && period.end) onChange();
  }));
}

function periodLabel(data) {
  if (!data.start) return "All time";
  return data.start === data.end ? fmtDate(data.start) : `${fmtDate(data.start)} – ${fmtDate(data.end)}`;
}

function barList(rows, { href } = {}) {
  const top = Math.max(...rows.map((r) => r.total), 0);
  return html`<ul class="bars">${rows.map((r) => {
    const width = top > 0 ? Math.max(0, (r.total / top) * 100) : 0;
    const inner = html`
      <div class="bar-head">
        <span class="name">${r.name}</span>
        <span class="num">${fmtMoney(r.total)}${r.pct !== undefined ? html` <span class="muted small">${r.pct}%</span>` : ""}${r.times !== undefined ? html` <span class="muted small">×${r.times}</span>` : ""}</span>
      </div>
      <div class="bar-track"><div class="bar-fill" style="width:${width.toFixed(1)}%"></div></div>`;
    return html`<li>${href ? html`<a href="${href(r)}">${inner}</a>` : html`<div class="row">${inner}</div>`}</li>`;
  })}</ul>`;
}

function monthBars(months) {
  if (!months.length) return html`<p class="muted small">No data yet.</p>`;
  const max = Math.max(...months.map((m) => m.total), 0);
  const spansYears = new Set(months.map((m) => m.month.slice(0, 4))).size > 1;
  return html`<div class="months" role="img" aria-label="${months.map((m) => `${monthLabel(m.month, true)}: ${fmtMoney(m.total)}`).join(", ")}">
    ${months.map((m) => html`
      <div class="month">
        <span class="val">${m.total ? shortMoney(m.total) : ""}</span>
        <div class="col" style="height:${max > 0 ? Math.max(0, (m.total / max) * 100).toFixed(1) : 0}%"></div>
        <span class="lab">${monthLabel(m.month, spansYears)}</span>
      </div>`)}
  </div>`;
}

function changeBadge(data) {
  if (data.change_pct === null || data.change_pct === undefined) return "";
  const up = data.change_pct > 0;
  const arrow = up ? "▲" : data.change_pct < 0 ? "▼" : "■";
  return html`<span class="change ${up ? "up" : "down"}">${arrow} ${Math.abs(data.change_pct)}% ${COMPARE_LABEL[period.key] || ""}</span>`;
}

function searchBox(value = "") {
  return html`<form class="search" id="search-form" role="search">
    <label class="visually-hidden" for="q">Search items</label>
    <input type="search" id="q" name="q" placeholder="Search items, e.g. cola" value="${value}" autocomplete="off">
  </form>`;
}

function bindSearchBox() {
  $("#search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = $("#q").value.trim();
    if (q) goToOrRedraw(`#/search?q=${encodeURIComponent(q)}`);
  });
}

function exportCard(data) {
  const links = (query) => html`
    <a class="btn" href="/api/export/items.csv?${query}" download>Items CSV</a>
    <a class="btn" href="/api/export/receipts.csv?${query}" download>Receipts CSV</a>`;
  return html`
    <section class="card">
      <h2>Export</h2>
      ${period.key !== "all" ? html`
        <p class="muted small">${periodLabel(data)}</p>
        <div class="btn-row">${links(periodQuery())}</div>
        <p class="muted small">All time</p>` : ""}
      <div class="btn-row">${links("period=all")}</div>
    </section>`;
}

const receiptRow = (r) => html`
  <li><a class="rowlink" href="#/receipt/${r.id}">
    <span class="grow"><span class="title">${r.store || "Unknown store"}</span><br>
      <span class="muted small">${fmtDate(r.date)} · ${r.lines} line${r.lines === 1 ? "" : "s"}</span>
      ${receiptSumCheck(r).ok ? "" : html` <span class="pill warn">lines ≠ total</span>`}</span>
    <span class="num">${fmtMoney(r.total)}</span>
  </a></li>`;

function unmatchedNote({ receipts, offBy }) {
  if (!receipts.length) return "";
  const subject = receipts.length === 1 ? "1 receipt doesn't" : `${receipts.length} receipts don't`;
  return html`
    <details class="unmatched">
      <summary class="banner warn">${subject} add up, so spend may be off by <span class="num">${fmtMoney(offBy)}</span></summary>
      <section class="card"><ul class="list">${receipts.map(receiptRow)}</ul></section>
    </details>`;
}

async function viewOverview() {
  loading();
  const [data, unsortedItems, receipts] = await whileHere(Promise.all([
    api(`/api/overview?${periodQuery()}`), api("/api/unsorted"), api("/api/receipts"),
  ]));
  render(html`
    ${searchBox()}
    ${periodPicker()}
    <section class="card hero">
      <div class="muted small">${periodLabel(data)}</div>
      <div class="big num">${fmtMoney(data.total)}</div>
      <div class="meta"><span>${data.receipts} receipt${data.receipts === 1 ? "" : "s"}</span>${changeBadge(data)}</div>
    </section>
    ${unmatchedNote(unmatchedReceipts(receipts, data))}
    ${unsortedItems.length ? html`<a class="banner warn" style="display:block;text-decoration:none" href="#/rules">${unsortedItems.length} item${unsortedItems.length === 1 ? "" : "s"} in "Other" need a category →</a>` : ""}
    <section class="card">
      <h2>By category</h2>
      ${data.categories.length ? barList(data.categories, { href: (c) => `#/category/${c.id}` }) : html`<p class="empty">No receipts in this period. <a href="#/scan">Scan one</a>.</p>`}
    </section>
    ${data.top_products.length ? html`
      <section class="card">
        <h2>Top products</h2>
        ${barList(data.top_products, { href: (p) => `#/search?q=${encodeURIComponent(p.name)}` })}
      </section>` : ""}
    ${exportCard(data)}
  `);
  bindSearchBox();
  bindPeriodPicker(viewOverview);
}

async function viewCategory(id) {
  loading();
  const data = await whileHere(api(`/api/categories/${id}/detail?${periodQuery()}`));
  render(html`
    <a class="back" href="#/">← Overview</a>
    <h1>${data.name}</h1>
    ${periodPicker()}
    <section class="card hero">
      <div class="big num">${fmtMoney(data.total)}</div>
      <div class="meta"><span>${data.share_pct}% of spending</span></div>
    </section>
    <section class="card"><h2>Per month</h2>${monthBars(data.monthly)}</section>
    <section class="card">
      <h2>Products</h2>
      ${data.products.length ? barList(data.products, { href: (p) => `#/search?q=${encodeURIComponent(p.name)}` }) : html`<p class="empty">Nothing here in this period.</p>`}
    </section>
  `);
  bindPeriodPicker(() => viewCategory(id));
}

async function viewSearch(q) {
  loading();
  const data = await whileHere(api(`/api/search?q=${encodeURIComponent(q)}&${periodQuery()}`));
  render(html`
    <a class="back" href="#/">← Overview</a>
    ${searchBox(q)}
    ${periodPicker()}
    <section class="card hero">
      <div class="muted small">“${data.query}”</div>
      <div class="big num">${fmtMoney(data.total)}</div>
      <div class="meta"><span>${data.lines} purchase${data.lines === 1 ? "" : "s"}</span><span>${fmtQty(data.quantity)} units</span></div>
    </section>
    <section class="card"><h2>Per month</h2>${monthBars(data.monthly)}</section>
    <section class="card">
      <h2>Matching lines</h2>
      ${data.items.length ? html`<ul class="list">${data.items.map((i) => html`
        <li><a class="rowlink" href="#/receipt/${i.receipt_id}">
          <span class="grow"><span class="title">${i.clean_name}</span><br><span class="muted small">${fmtDate(i.date)} · ${i.store || "Unknown store"} · ${fmtQty(i.quantity)}×</span></span>
          <span class="num">${fmtMoney(i.line_total)}</span>
        </a></li>`)}</ul>` : html`<p class="empty">No items match “${q}” in this period.</p>`}
    </section>
  `);
  bindSearchBox();
  bindPeriodPicker(() => viewSearch(q));
}

let photosForNextScan = [];

const photoList = (r) => (r.photos && r.photos.length ? r.photos : r.photo ? [r.photo] : []);
const photoImages = (names, { cls = "photo card", link = true } = {}) => names.map((name, i) => {
  const img = html`<img class="${cls}" src="/photos/${name}" alt="Receipt photo${names.length > 1 ? ` ${i + 1} of ${names.length}` : ""}" loading="lazy">`;
  return link ? html`<a href="/photos/${name}" target="_blank" rel="noopener">${img}</a>` : img;
});

function clearFromQueue(sent) {
  sent.forEach((item) => URL.revokeObjectURL(item.url));
  photosForNextScan = photosForNextScan.filter((item) => !sent.includes(item));
}

const isScanGone = (err) => err.status === 404;
const isKeptInPending = (err) => Boolean(err.body && err.body.pending_id);
const isGeminiBusy = (err) => [429, 503].includes(err.status);

function refreshPendingListIfShowing() {
  if ($("#pending-msg")) orError(viewPending());
}

function updateScreenAfterLeavingScan(err) {
  if ($("#read")) return viewScan(err?.message);
  refreshPendingListIfShowing();
  if (err && !isScanGone(err)) showNoticeUntilNextScreen(`The scan didn't finish. ${err.message}`);
}

// Must match MAX_PHOTOS_PER_SCAN in app/main.py.
const MAX_PHOTOS_PER_SCAN = 10;

function addToQueue(fileList) {
  const files = [...fileList];
  if (!files.length) return;
  if (photosForNextScan.length + files.length > MAX_PHOTOS_PER_SCAN) {
    const left = MAX_PHOTOS_PER_SCAN - photosForNextScan.length;
    const message = `You can add up to ${MAX_PHOTOS_PER_SCAN} photos for one receipt. ${left > 0 ? `You can add ${left} more.` : "Remove a photo to add another."}`;
    return photosForNextScan.length ? viewScanQueue(message) : viewScan(message);
  }
  files.forEach((file) => photosForNextScan.push({ file, url: URL.createObjectURL(file) }));
  viewScanQueue();
}

function viewScanQueue(message) {
  render(html`
    <h1>Scan a receipt</h1>
    ${message ? html`<div class="banner error" role="alert">${message}</div>` : ""}
    <button class="btn primary read-btn" id="read">Read receipt${photosForNextScan.length > 1 ? ` (${photosForNextScan.length} photos)` : ""}</button>
    <ul class="scan-queue" aria-label="Photos to read">${photosForNextScan.map((item, i) => html`
      <li>
        <img class="thumb" src="${item.url}" alt="Photo ${i + 1}">
        <button class="btn link danger" data-remove-photo="${i}" aria-label="Remove photo ${i + 1}">Remove</button>
      </li>`)}</ul>
    <label class="btn later-btn" for="photo-more">Add more photos</label>
    <input class="visually-hidden" type="file" id="photo-more" accept="image/*" multiple>
    <button class="btn later-btn" id="queue-later">Scan later</button>
    <p class="muted small">Long receipt? Take photos top to bottom. All photos are read together as one receipt.</p>
    <p class="muted small">"Scan later" only uploads the photos. Read them from <a href="#/pending">Pending</a> when you have time, without using any Gemini quota now.</p>
  `);
  const queueForm = ({ later = false } = {}) => {
    const form = new FormData();
    photosForNextScan.forEach((item) => form.append("file", item.file));
    if (later) form.append("later", "true");
    return form;
  };
  $("#read").addEventListener("click", async () => {
    const form = queueForm();
    const sent = [...photosForNextScan];
    await runScan(async () => {
      try {
        const result = await api("/api/scan", { method: "POST", body: form });
        clearFromQueue(sent);
        return result;
      } catch (err) {
        if (isKeptInPending(err)) clearFromQueue(sent);
        throw err;
      }
    });
  });
  $("#queue-later").addEventListener("click", async () => {
    const form = queueForm({ later: true });
    const sent = [...photosForNextScan];
    const startedOn = navigationId;
    render(html`<div class="spinner" role="status"></div><p class="empty">Uploading…</p>`);
    try {
      await api("/api/scan", { method: "POST", body: form });
    } catch (err) {
      return navigationId === startedOn ? viewScanQueue(err.message) : updateScreenAfterLeavingScan(err);
    } finally {
      refreshPendingBadge();
    }
    clearFromQueue(sent);
    if (navigationId === startedOn) goToOrRedraw("#/pending");
    else updateScreenAfterLeavingScan();
  });
  $("#photo-more").addEventListener("change", (e) => addToQueue(e.target.files));
  $$("[data-remove-photo]").forEach((btn) => btn.addEventListener("click", () => {
    const [removed] = photosForNextScan.splice(Number(btn.dataset.removePhoto), 1);
    URL.revokeObjectURL(removed.url);
    if (photosForNextScan.length) viewScanQueue();
    else viewScan();
  }));
}

function viewScan(message) {
  if (photosForNextScan.length) return viewScanQueue(message);
  render(html`
    <h1>Scan a receipt</h1>
    ${message ? html`<div class="banner error" role="alert">${message}</div>` : ""}
    <label class="scan-drop" for="photo">
      <strong>Add photos</strong>
      <span class="muted">Take or pick one or more photos of the receipt. Use several for a long receipt.</span>
      <span class="muted small">Lay the receipt flat, fill the frame, avoid glare.</span>
    </label>
    <input class="visually-hidden" type="file" id="photo" accept="image/*" multiple>
  `);
  $("#photo").addEventListener("change", (e) => addToQueue(e.target.files));
}

const READING_MESSAGES = [
  { afterSeconds: 0, text: "Reading the receipt… this usually takes 10 to 30 seconds." },
  { afterSeconds: 35, text: "Still reading… this one is slow, or the first model is busy and the backups are being tried. It can take a few minutes. Keep this page open." },
];
const SHOW_ELAPSED_AFTER_SECONDS = 12;

function readingStatus(findTarget, { quietAtStart = false } = {}) {
  const started = Date.now();
  const show = () => {
    const elapsed = (Date.now() - started) / 1000;
    const current = READING_MESSAGES.findLast(({ afterSeconds }) => elapsed >= afterSeconds);
    const message = quietAtStart && current === READING_MESSAGES[0] ? "" : current.text;
    const seconds = elapsed >= SHOW_ELAPSED_AFTER_SECONDS ? ` (${Math.round(elapsed)} s)` : "";
    const target = findTarget();
    if (target) target.textContent = message + seconds;
  };
  show();
  const timer = setInterval(show, 1000);
  return () => clearInterval(timer);
}

async function runScan(request) {
  render(html`<div class="spinner" role="status"></div><p class="empty" id="reading" aria-live="polite"></p>`);
  const status = $("#reading");
  const stopStatus = readingStatus(() => status);
  const startedOn = navigationId;
  try {
    const result = await request();
    if (navigationId !== startedOn) return updateScreenAfterLeavingScan();
    startEditor({ mode: "new", pending_id: result.pending_id, receipt: result.draft, duplicate_id: result.duplicate_id });
  } catch (err) {
    if (navigationId !== startedOn) return updateScreenAfterLeavingScan(err);
    if (isKeptInPending(err)) return viewScanError(err);
    viewScan(err.message);
  } finally {
    stopStatus();
    refreshPendingBadge();
  }
}

function viewScanError(err) {
  const { photo, pending_id: pendingId } = err.body;
  const photos = photoList(err.body);
  render(html`
    <h1>Couldn't read it</h1>
    <div class="banner ${isGeminiBusy(err) ? "warn" : "error"}" role="alert">${err.message}</div>
    ${photoImages(photos)}
    <div class="btn-row">
      <button class="btn primary" id="retry">Try again</button>
      <button class="btn" id="manual">Enter manually</button>
    </div>
    <p class="muted small">It's kept in <a href="#/pending">Pending</a>, so you can also retry it later.</p>
    <div id="discard-error"></div>
    <button class="btn danger" id="discard">Discard</button>
  `);
  $("#retry").addEventListener("click", () => runScan(() => api(`/api/pending/${pendingId}/retry`, { method: "POST" })));
  $("#manual").addEventListener("click", () => {
    const today = localIso(new Date());
    startEditor({
      mode: "new",
      pending_id: pendingId,
      blank_date: today,
      receipt: { store: "", date: today, total: 0, currency: "EUR", photo, photos, items: [] },
    });
  });
  $("#discard").addEventListener("click", async () => {
    if (!confirm("Discard this photo?")) return;
    await discardFromScreen(pendingId, { errorBox: "#discard-error", onDiscarded: () => goToOrRedraw("#/scan") });
  });
}

async function deletePending(id) {
  try {
    await api(`/api/pending/${id}`, { method: "DELETE" });
  } catch (err) {
    if (!isScanGone(err)) throw err;
  }
}

async function discardPendingAndItsEdits(id) {
  await deletePending(id);
  if (editor && editor.pending_id === id) {
    const onScreen = isEditorShowing(editor);
    editor = null;
    if (onScreen) location.hash = "#/pending";
  }
  const saved = savedState.get("editor", null);
  if (saved && saved.pending_id === id) savedState.remove("editor");
  refreshPendingBadge();
}

async function discardFromScreen(id, { errorBox, onDiscarded }) {
  const startedOn = navigationId;
  const isStillHere = () => navigationId === startedOn;
  try {
    await discardPendingAndItsEdits(id);
  } catch (err) {
    if (isStillHere()) showErrorIn(errorBox, err);
    return;
  }
  if (isStillHere()) onDiscarded();
  else refreshPendingListIfShowing();
}

const isUntouchedManualEntry = ({ blank_date: blankDate, receipt: r }) => Boolean(blankDate)
  && (!r.date || r.date === blankDate) && !r.store.trim() && !r.total
  && !r.items.some((i) => i.clean_name.trim() || i.line_total);

async function openPending(id) {
  const saved = savedState.get("editor", null);
  if (saved && saved.mode === "new" && saved.pending_id === id && !isUntouchedManualEntry(saved)) return startEditor(saved);
  const result = await whileHere(api(`/api/pending/${id}`));
  startEditor({ mode: "new", pending_id: id, receipt: result.draft, duplicate_id: result.duplicate_id });
}

const STATUS_LABEL = { ready: "Ready to review", failed: "Failed", queued: "Not read yet" };

async function viewPending(message = "") {
  loading();
  const entries = await whileHere(api("/api/pending"));
  const retryable = entries.filter((e) => e.status !== "ready");
  render(html`
    <h1>Pending</h1>
    <p class="muted small" style="margin-top:-6px">Scans that aren't saved as receipts yet.</p>
    <div id="pending-msg">${message ? html`<div class="banner ok" role="status">${message}</div>` : ""}</div>
    ${retryable.length > 1 ? html`<button class="btn primary" id="retry-all" style="width:100%;margin-bottom:12px">Retry all (${retryable.length})</button>` : ""}
    <section class="card">
      ${entries.length ? html`<ul class="list pending-list">${entries.map((e) => html`
        <li data-entry="${e.id}">
          <span class="thumb-link thumbs">${photoList(e).map((name) => html`<a href="/photos/${name}" target="_blank" rel="noopener"><img class="thumb" src="/photos/${name}" alt="Receipt photo" loading="lazy"></a>`)}</span>
          <span class="grow">
            <span class="title">${e.store || "Receipt"}${e.total ? html` · <span class="num">${fmtMoney(e.total)}</span>` : ""}</span><br>
            <span class="muted small">${e.date ? fmtDate(e.date) : `Uploaded ${fmtDate(e.created_at.slice(0, 10))}`}</span>
            <span class="pill ${e.status === "failed" ? "warn" : ""}">${STATUS_LABEL[e.status]}</span>
            ${e.last_error ? html`<br><span class="small error-text">${e.last_error}</span>` : ""}
            <span class="entry-actions">
              ${e.status === "ready" ? html`<button class="btn primary" data-review="${e.id}">Review</button>` : html`<button class="btn" data-retry="${e.id}">Retry</button>`}
              <button class="btn link danger" data-discard="${e.id}">Discard</button>
            </span>
          </span>
        </li>`)}</ul>` : html`<p class="empty">Nothing pending. <a href="#/scan">Scan a receipt</a>.</p>`}
    </section>
  `);

  const showMessage = (view) => { $("#pending-msg").innerHTML = view.__raw; };
  $$("[data-review]").forEach((btn) => btn.addEventListener("click", () => openPending(Number(btn.dataset.review)).catch((err) => showMessage(errorView(err)))));
  $$("[data-retry]").forEach((btn) => btn.addEventListener("click", () =>
    runScan(() => api(`/api/pending/${btn.dataset.retry}/retry`, { method: "POST" }))));
  $$("[data-discard]").forEach((btn) => btn.addEventListener("click", async () => {
    if (!confirm("Discard this scan and its photo?")) return;
    await discardFromScreen(Number(btn.dataset.discard), {
      errorBox: "#pending-msg",
      onDiscarded: () => orError(viewPending("Scan discarded.")),
    });
  }));
  $("#retry-all")?.addEventListener("click", () => retryAll(retryable));
  showRetryAllProgress();
}

let retryAllProgressText = "";

function showRetryAllProgress() {
  const box = $("#pending-msg");
  if (!box || !retryAllProgressText) return;
  box.innerHTML = html`<div class="banner ok" role="status">${retryAllProgressText} <span id="retry-progress"></span></div>`.__raw;
  $$("#retry-all, [data-retry], [data-discard]").forEach((btn) => { btn.disabled = true; });
}

async function retryAll(entries) {
  let ready = 0;
  let failed = 0;
  let stopped = "";
  for (const [index, entry] of entries.entries()) {
    retryAllProgressText = `Reading ${index + 1} of ${entries.length}…`;
    showRetryAllProgress();
    const stopStatus = readingStatus(() => $("#retry-progress"), { quietAtStart: true });
    try {
      await api(`/api/pending/${entry.id}/retry`, { method: "POST" });
      ready += 1;
    } catch (err) {
      failed += 1;
      if (isGeminiBusy(err)) { stopped = err.message; break; }
    } finally {
      stopStatus();
      refreshPendingBadge();
    }
  }
  retryAllProgressText = "";
  if (!$("#pending-msg")) return;
  const skipped = entries.length - ready - failed;
  const summary = `${ready} ready, ${failed} failed${skipped ? `, ${skipped} not tried` : ""}.`;
  orError(viewPending(stopped ? `Stopped early: ${stopped} ${summary}` : `Done: ${summary}`));
}

async function refreshPendingBadge() {
  const badge = document.getElementById("pending-badge");
  try {
    const { count } = await api("/api/pending/count");
    badge.textContent = count;
    badge.hidden = count === 0;
    badge.setAttribute("aria-label", `${count} pending`);
  } catch {
    badge.hidden = true;
  }
}

function startEditor(state) {
  editor = state;
  saveEditorState();
  if (location.hash !== "#/review") location.hash = "#/review";
  else viewEditor();
}

function saveEditorState() { savedState.setForThisTab("editor", editor); }

const amountText = (entry, amount) => entry.unreadable_amount ?? inputMoney(amount);

const markInvalid = (input, error) => input.setAttribute("aria-invalid", String(Boolean(error)));

function showFieldError(input, message) {
  const box = document.getElementById(input.getAttribute("aria-describedby"));
  if (box.textContent !== (message ?? "")) box.textContent = message ?? "";
  markInvalid(input, message);
}

function editorItem(item, index) {
  return html`
    <div class="line-item" data-index="${index}">
      <label for="name-${index}" class="visually-hidden">Item name</label>
      <input type="text" id="name-${index}" data-field="clean_name" value="${item.clean_name}" placeholder="Item name" aria-describedby="name-error-${index}">
      <div class="field-error" id="name-error-${index}" role="alert"></div>
      ${item.raw_name && item.raw_name !== item.clean_name ? html`<div class="raw">${item.raw_name}</div>` : html`<div class="raw"></div>`}
      <div class="controls">
        <input type="text" inputmode="decimal" data-field="line_total" value="${amountText(item, item.line_total)}" aria-label="Price" aria-describedby="price-error-${index}">
        <select data-field="category_id" aria-label="Category">${categoryOptions(item.category_id)}</select>
        <button type="button" class="remove" data-remove aria-label="Remove line">✕</button>
      </div>
      <div class="field-error" id="price-error-${index}" role="alert"></div>
    </div>`;
}

function photoDeletedNote(receipt) {
  if (receipt.photo || receipt.photo_deleted_after_days === null || receipt.photo_deleted_after_days === undefined) return "";
  const days = receipt.photo_deleted_after_days;
  const when = days === 0 ? "when the receipt was saved" : `after ${days} day${days === 1 ? "" : "s"}`;
  return html`<p class="card muted small photo-gone">Photo deleted ${when}.</p>`;
}

function dateNote(iso) {
  const warning = dateWarning(iso, new Date());
  const weekday = iso ? new Date(iso + "T00:00:00").toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" }) : "";
  return html`${weekday ? html`<div class="muted small">${weekday}</div>` : ""}${warning ? html`<div class="banner warn date-warning" role="status">${warning}</div>` : ""}`;
}

function sumNote() {
  if (amountError(editor.receipt) || editor.receipt.items.some((i) => lineErrors(i).amount)) {
    return html`<div class="banner warn" role="status">Can't check the total yet. An amount is missing or can't be read.</div>`;
  }
  const total = Number(editor.receipt.total) || 0;
  const { sum, diff, ok } = sumCheck(editor.receipt.items, total);
  if (ok) return html`<div class="banner ok">Lines add up to the total (${fmtMoney(sum)}).</div>`;
  return html`<div class="banner warn" role="status">Lines add up to ${fmtMoney(sum)}, but the total is ${fmtMoney(total)} (${diff > 0 ? "missing" : "over by"} ${fmtMoney(Math.abs(diff))}). Check for a misread price or a missing line.</div>`;
}

function viewEditor() {
  if (!editor) editor = savedState.get("editor", null);
  if (!editor) { location.hash = "#/scan"; return; }
  const r = editor.receipt;
  render(html`
    <h1>${editor.mode === "new" ? "Check the receipt" : "Edit receipt"}</h1>
    ${editor.duplicate_id ? html`<div class="banner warn">Looks like this receipt is already saved. <a href="#/receipt/${editor.duplicate_id}">View it</a></div>` : ""}
    <div id="editor-error"></div>
    ${r.photo ? html`<details class="card"><summary>${photoList(r).length > 1 ? `Photos (${photoList(r).length})` : "Photo"}</summary><div class="photo-stack">${photoImages(photoList(r), { cls: "photo", link: false })}</div></details>` : photoDeletedNote(r)}
    <section class="card">
      <div class="field"><label for="store">Store</label><input type="text" id="store" value="${r.store}"></div>
      <div class="field date-field">
        <label for="date">Date on the receipt</label>
        <input type="date" id="date" value="${r.date || ""}" required aria-describedby="date-note">
        <div id="date-note">${dateNote(r.date)}</div>
      </div>
      <div class="field"><label for="total">Total (€)</label><input type="text" inputmode="decimal" id="total" value="${amountText(r, r.total)}" aria-describedby="total-error">
        <div class="field-error" id="total-error" role="alert"></div></div>
    </section>
    <section class="card" id="lines">
      <h2>${r.items.length} line${r.items.length === 1 ? "" : "s"}</h2>
      ${r.items.map(editorItem)}
      <button type="button" class="btn link" id="add-line">+ Add line</button>
    </section>
    <div class="sumcheck" id="sumcheck">${sumNote()}</div>
    <div class="btn-row">
      <button class="btn primary" id="save">Save</button>
      <button class="btn danger" id="cancel">${editor.mode === "new" ? "Discard" : "Cancel"}</button>
    </div>
    ${editor.pending_id ? html`<p class="muted small" style="text-align:center"><a href="#/pending">Review later</a>. It stays in Pending until you save it.</p>` : ""}
  `);

  const refreshSum = () => {
    $("#sumcheck").innerHTML = sumNote().__raw;
    $("#total").classList.toggle("flagged", !sumCheck(r.items, r.total).ok);
  };
  $("#store").addEventListener("input", (e) => { r.store = e.target.value; saveEditorState(); });
  $("#date").addEventListener("input", (e) => {
    r.date = e.target.value;
    $("#date-note").innerHTML = dateNote(r.date).__raw;
    $("#date").classList.toggle("flagged", Boolean(dateWarning(r.date, new Date())));
    saveEditorState();
  });
  $("#date").classList.toggle("flagged", Boolean(dateWarning(r.date, new Date())));
  refreshSum();
  const showTotalError = () => showFieldError($("#total"), amountError(r));
  $("#total").addEventListener("input", (e) => {
    Object.assign(r, typedAmount("total", e.target.value));
    if (!amountError(r)) showTotalError();
    saveEditorState();
    refreshSum();
  });
  $("#total").addEventListener("change", (e) => markInvalid(e.target, amountError(r)));
  showTotalError();

  $$(".line-item").forEach((row) => {
    const item = r.items[Number(row.dataset.index)];
    const nameInput = $("[data-field=clean_name]", row);
    const priceInput = $("[data-field=line_total]", row);
    const showPriceError = () => showFieldError(priceInput, lineErrors(item).amount);
    priceInput.addEventListener("change", () => markInvalid(priceInput, lineErrors(item).amount));
    showPriceError();
    $$("[data-field]", row).forEach((input) => input.addEventListener(input.tagName === "SELECT" ? "change" : "input", () => {
      const field = input.dataset.field;
      if (field === "line_total") { Object.assign(item, typedAmount("line_total", input.value)); refreshSum(); }
      else if (field === "category_id") { item.category_id = Number(input.value); item.category_source = "manual"; }
      else { item.clean_name = input.value; item.name_source = "manual"; if (item.unreadable_amount !== undefined) refreshSum(); }
      if (!lineErrors(item).amount) showPriceError();
      if (!lineErrors(item).name) showFieldError(nameInput, null);
      saveEditorState();
    }));
    $("[data-remove]", row).addEventListener("click", () => {
      r.items.splice(Number(row.dataset.index), 1);
      saveEditorState();
      viewEditor();
    });
  });

  $("#add-line").addEventListener("click", () => {
    const other = categories.find((c) => c.name === "Other");
    r.items.push({ raw_name: "", clean_name: "", quantity: 1, unit_price: null, line_total: 0, category_id: other.id, category_source: "manual", name_source: "manual" });
    saveEditorState();
    viewEditor();
    $$(".line-item input[data-field=clean_name]").at(-1).focus();
  });

  $("#cancel").addEventListener("click", async () => {
    const state = editor;
    if (state.mode === "new") {
      if (!confirm("Discard this receipt and its photo?")) return;
      try {
        if (state.pending_id) await deletePending(state.pending_id);
      } catch (err) {
        if (isEditorShowing(state)) showErrorIn("#editor-error", err);
        else showNoticeUntilNextScreen(`Couldn't discard the scan. ${err.message}`);
        return;
      }
      closeEditor(state, "#/scan");
    } else {
      closeEditor(state, `#/receipt/${state.id}`);
    }
  });

  $("#save").addEventListener("click", () => saveEditor(false));
}

function showEditorFieldErrors(receipt) {
  showFieldError($("#total"), amountError(receipt));
  $$(".line-item").forEach((row) => {
    const { name, amount } = lineErrors(receipt.items[Number(row.dataset.index)]);
    showFieldError($("[data-field=clean_name]", row), name);
    showFieldError($("[data-field=line_total]", row), amount);
  });
  const firstInvalid = $("[aria-invalid=true]");
  firstInvalid?.focus({ preventScroll: true });
  firstInvalid?.scrollIntoView({ block: "center" });
  return Boolean(firstInvalid);
}

async function saveEditor(force) {
  const state = editor;
  const r = state.receipt;
  const showError = (msg) => { $("#editor-error").innerHTML = html`<div class="banner error" role="alert">${msg}</div>`.__raw; window.scrollTo(0, 0); };
  $("#editor-error").innerHTML = "";
  if (showEditorFieldErrors(r)) return;
  if (!r.date) return showError("Please set the receipt date.");
  const items = r.items
    .filter((i) => !isEmptyLine(i))
    .map((i) => ({ ...i, clean_name: i.clean_name.trim(), raw_name: lineName(i) }));
  if (!items.length) return showError("Add at least one line with a name.");
  const body = { ...r, items, force };
  const button = $("#save");
  button.disabled = true;
  try {
    if (state.mode === "new") {
      const { id } = await api("/api/receipts", { method: "POST", json: body });
      closeEditor(state, `#/receipt/${id}`);
    } else {
      await api(`/api/receipts/${state.id}`, { method: "PUT", json: body });
      closeEditor(state, `#/receipt/${state.id}`);
    }
  } catch (err) {
    button.disabled = false;
    if (err.status === 409 && err.body.receipt_id) return openAlreadySavedReceipt(state, err.body.receipt_id);
    if (!isEditorShowing(state)) return showNoticeUntilNextScreen(`Couldn't save the receipt. ${err.message}`);
    if (err.status === 409 && err.body.duplicate_id) {
      if (confirm(`${err.message} Save it anyway?`)) return saveEditor(true);
      return;
    }
    showError(err.message);
  }
}

const isSameScanReopened = (a, b) => a.mode === "new" && b.mode === "new" && a.receipt.photo === b.receipt.photo;
const isEditing = (state) => editor !== null && (editor === state || isSameScanReopened(editor, state));
const isEditorShowing = (state) => location.hash === "#/review" && isEditing(state);

function closeEditor(state, nextHash) {
  const wasShowing = isEditorShowing(state);
  if (isEditing(state)) {
    editor = null;
    savedState.remove("editor");
  }
  refreshPendingBadge();
  if (wasShowing) location.hash = nextHash;
  else updateScreenAfterLeavingScan();
}

function openAlreadySavedReceipt(state, id) {
  const message = "This receipt was already saved. If you changed something since, edit the saved one.";
  const tell = () => showNoticeUntilNextScreen(message, html`<div class="banner ok" role="status">${message}</div>`);
  const tellAfterNextNavigation = () => window.addEventListener("hashchange", tell, { once: true });
  if (isEditorShowing(state)) tellAfterNextNavigation();
  else tell();
  closeEditor(state, `#/receipt/${id}`);
}

async function viewReceipts() {
  loading();
  const receipts = await whileHere(api("/api/receipts"));
  render(html`
    <h1>Receipts</h1>
    <section class="card">
      ${receipts.length ? html`<ul class="list">${receipts.map(receiptRow)}</ul>` : html`<p class="empty">No receipts yet. <a href="#/scan">Scan your first one</a>.</p>`}
    </section>
  `);
}

async function viewReceipt(id) {
  loading();
  const r = await whileHere(api(`/api/receipts/${id}`));
  const { sum: itemsTotal, ok: sumOk } = sumCheck(r.items, r.total);
  render(html`
    <a class="back" href="#/receipts">← Receipts</a>
    <h1>${r.store || "Unknown store"}</h1>
    <p class="muted" style="margin-top:-8px">${fmtDate(r.date)} · <span class="num">${fmtMoney(r.total)}</span></p>
    ${sumOk ? "" : html`<div class="banner warn">Lines add up to ${fmtMoney(itemsTotal)}, not ${fmtMoney(r.total)}.</div>`}
    ${r.photo ? photoImages(photoList(r)) : photoDeletedNote(r)}
    <section class="card">
      <ul class="list">${r.items.map((i) => html`
        <li>
          <span class="grow"><span class="title">${i.clean_name}</span><br>
            <span class="muted small">${i.category}${i.category_source === "rule" ? " · by rule" : ""}${i.quantity !== 1 ? ` · ${fmtQty(i.quantity)}×` : ""}</span></span>
          <span class="num">${fmtMoney(i.line_total)}</span>
        </li>`)}</ul>
    </section>
    <div class="btn-row">
      <button class="btn" id="edit">Edit</button>
      <button class="btn danger" id="delete">Delete</button>
    </div>
    <div id="delete-error"></div>
  `);
  $("#edit").addEventListener("click", () => startEditor({
    mode: "edit",
    id: r.id,
    receipt: {
      store: r.store, date: r.date, total: r.total, currency: r.currency, photo: r.photo, photos: r.photos,
      photo_deleted_after_days: r.photo_deleted_after_days,
      items: r.items.map(({ raw_name, clean_name, quantity, unit_price, line_total, category_id, category_source, name_source }) =>
        ({ raw_name, clean_name, quantity, unit_price, line_total, category_id, category_source, name_source })),
    },
  }));
  $("#delete").addEventListener("click", async () => {
    if (!confirm("Delete this receipt and its photo?")) return;
    try { await whileHere(api(`/api/receipts/${r.id}`, { method: "DELETE" })); } catch (err) { return showErrorIn("#delete-error", err); }
    location.hash = "#/receipts";
  });
}

function ruleForm(rule) {
  return html`
    <form class="card" id="rule-form">
      <h2>${rule.id ? "Edit rule" : "New rule"}</h2>
      <div id="rule-msg"></div>
      <div class="field"><label for="r-pattern">Item name contains</label>
        <input type="text" id="r-pattern" value="${rule.pattern || ""}" placeholder="e.g. cola" required></div>
      <div class="field"><label class="check"><input type="checkbox" id="r-regex" ${trustedHtml(rule.is_regex ? "checked" : "")}> Regular expression</label></div>
      <div class="field"><label for="r-category">Category</label><select id="r-category">${categoryOptions(rule.category_id ?? categories[0].id)}</select></div>
      <div class="field"><label for="r-clean">Rename to (optional)</label>
        <input type="text" id="r-clean" value="${rule.clean_name || ""}" placeholder="Keep the name as it is"></div>
      <div class="btn-row">
        <button class="btn primary" type="submit">${rule.id ? "Save rule" : "Add rule"}</button>
        ${rule.id || rule.pattern ? html`<button class="btn" type="button" id="r-cancel">Cancel</button>` : ""}
      </div>
    </form>`;
}

async function viewRules(prefill = {}, message = "") {
  loading();
  const [ruleList, unsortedItems] = await whileHere(Promise.all([api("/api/rules"), api("/api/unsorted")]));
  render(html`
    <h1>Rules</h1>
    <p class="muted small" style="margin-top:-6px">Rules put matching items into a category, on new receipts and on everything already saved. They beat the AI's guess but never override a category you picked or a name you typed by hand.</p>
    ${message ? html`<div class="banner ok" role="status">${message}</div>` : ""}
    ${ruleForm(prefill)}
    ${unsortedItems.length ? html`
      <section class="card">
        <h2>Needs a category</h2>
        <p class="muted small">These landed in "Other". Make a rule to sort them.</p>
        <ul class="list">${unsortedItems.map((u, i) => html`
          <li>
            <span class="grow"><span class="title">${u.clean_name}</span><br><span class="muted small">${u.raw_name} · ×${u.lines} · ${fmtMoney(u.total)}</span></span>
            <button class="btn" data-make-rule="${i}">Make rule</button>
          </li>`)}</ul>
      </section>` : ""}
    <section class="card">
      <h2>Your rules</h2>
      ${ruleList.length ? html`<ul class="list">${ruleList.map((r) => html`
        <li>
          <span class="grow"><span class="title">${r.is_regex ? html`<code>/${r.pattern}/</code>` : `“${r.pattern}”`} → ${r.category}</span>
            ${r.clean_name ? html`<br><span class="muted small">renamed to ${r.clean_name}</span>` : ""}</span>
          <button class="btn link" data-edit-rule="${r.id}">Edit</button>
          <button class="btn link danger" data-delete-rule="${r.id}" aria-label="Delete rule ${r.pattern}">Delete</button>
        </li>`)}</ul>` : html`<p class="empty">No rules yet.</p>`}
    </section>
  `);

  $("#rule-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = {
      pattern: $("#r-pattern").value,
      is_regex: $("#r-regex").checked,
      category_id: Number($("#r-category").value),
      clean_name: $("#r-clean").value || null,
    };
    try {
      const result = await whileHere(prefill.id
        ? api(`/api/rules/${prefill.id}`, { method: "PUT", json: body })
        : api("/api/rules", { method: "POST", json: body }));
      orError(viewRules({}, `Rule saved. ${result.updated_items} existing item${result.updated_items === 1 ? "" : "s"} updated.`));
    } catch (err) {
      $("#rule-msg").innerHTML = errorView(err).__raw;
    }
  });
  $("#r-cancel")?.addEventListener("click", () => orError(viewRules()));
  $$("[data-make-rule]").forEach((btn) => btn.addEventListener("click", () => {
    const u = unsortedItems[Number(btn.dataset.makeRule)];
    orError(viewRules({ pattern: u.clean_name }));
  }));
  $$("[data-edit-rule]").forEach((btn) => btn.addEventListener("click", () => {
    orError(viewRules(ruleList.find((r) => r.id === Number(btn.dataset.editRule))));
  }));
  $$("[data-delete-rule]").forEach((btn) => btn.addEventListener("click", async () => {
    if (!confirm("Delete this rule? Items it already sorted keep their category.")) return;
    try { await whileHere(api(`/api/rules/${btn.dataset.deleteRule}`, { method: "DELETE" })); } catch (err) { return showErrorIn("#rule-msg", err); }
    orError(viewRules({}, "Rule deleted."));
  }));
  if (prefill.pattern && !prefill.id) $("#r-category").focus();
}

const routes = [
  { pattern: /^#?\/?$/, show: () => viewOverview(), tab: "overview" },
  { pattern: /^#\/scan$/, show: () => viewScan(), tab: "scan" },
  { pattern: /^#\/review$/, show: () => viewEditor(), tab: "scan" },
  { pattern: /^#\/receipts$/, show: () => viewReceipts(), tab: "receipts" },
  { pattern: /^#\/receipt\/(\d+)$/, show: ([, id]) => viewReceipt(id), tab: "receipts" },
  { pattern: /^#\/category\/(\d+)$/, show: ([, id]) => viewCategory(id), tab: "overview" },
  { pattern: /^#\/search\?q=(.*)$/, show: ([, query]) => viewSearch(decodeURIComponent(query)), tab: "overview" },
  { pattern: /^#\/rules$/, show: () => viewRules(), tab: "rules" },
  { pattern: /^#\/pending$/, show: () => viewPending(), tab: "pending" },
];

const currentHash = () => location.hash || "#/";

function goToOrRedraw(hash) {
  if (hash === currentHash()) route();
  else location.hash = hash;
}

async function route() {
  navigationId += 1;
  clearNotice();
  const hash = currentHash();
  const { pattern, show, tab } = routes.find((r) => r.pattern.test(hash)) ?? routes[0];
  $$(".tabbar a", document).forEach((a) => a.classList.toggle("active", a.dataset.tab === tab));
  window.scrollTo(0, 0);
  refreshPendingBadge();
  try {
    await show(hash.match(pattern));
  } catch (err) {
    render(errorView(err));
  }
}

(async function start() {
  try {
    categories = await api("/api/categories");
  } catch (err) {
    render(errorView(err));
    return;
  }
  window.addEventListener("hashchange", route);
  document.addEventListener("click", (e) => {
    if (e.target.closest("a")?.getAttribute("href") === currentHash()) route();
  });
  route();
})();
