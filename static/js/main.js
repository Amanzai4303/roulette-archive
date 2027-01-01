(() => {
  const $ = (sel) => document.querySelector(sel);

function getCookie(name) {
  if (!document.cookie) return null;
  for (const c of document.cookie.split(";")) {
    const t = c.trim();
    if (t.startsWith(name + "=")) {
      return decodeURIComponent(t.substring(name.length + 1));
    }
  }
  return null;
}

  let currentBatchId = null;
  let currentEntries = [];
  let filterDate = "";  // YYYY-MM-DD, or "" for no filter

  // --- helpers -------------------------------------------------------------

  async function apiGet(url) {
    const r = await fetch(url);
    if (r.status === 401) {
      window.location.href = "/login/";
      return { ok: false, status: 401, body: { error: "redirecting" } };
    }
    return { ok: r.ok, status: r.status, body: await r.json() };
  }
  async function apiPost(url, payload) {
    const r = await fetch(url, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": getCookie("csrftoken") || "",
      },
      body: JSON.stringify(payload ?? {}),
    });
    if (r.status === 401) {
      window.location.href = "/login/";
      return { ok: false, status: 401, body: { error: "redirecting" } };
    }
    return { ok: r.ok, status: r.status, body: await r.json() };
  }

  function setStatus(text, kind) {
    const el = $("#status");
    el.textContent = text || "";
    el.className = "status" + (kind ? " " + kind : "");
  }

  function formatParseErrors(errs) {
    const shown = errs.slice(0, 8);
    const lines = shown.map(e => `  line ${e.line_no}: '${e.raw}' — ${e.reason}`);
    const more = errs.length > 8 ? `\n  …and ${errs.length - 8} more` : "";
    return `Parse failed with ${errs.length} error${errs.length === 1 ? "" : "s"}:\n${lines.join("\n")}${more}`;
  }

  function setBusy(btn, busy) {
    btn.disabled = busy;
    if (busy) btn.dataset.label = btn.textContent, btn.textContent = "Working…";
    else btn.textContent = btn.dataset.label || btn.textContent;
  }

function detectPatterns(entries) {
  // Returns Set of "rowIndex:L" / "rowIndex:R" for cells that must be red.
  // Operates on the full flat list — patterns freely cross visual chunk boundaries.
  const marks = new Set();
  const N = entries.length;
  if (N < 3) return marks;

  const isNum = (v) => typeof v === "number" && !Number.isNaN(v);
  const getL = (i) => entries[i] ? entries[i].book1 : null;
  const getR = (i) => entries[i] ? entries[i].book2 : null;
  const mark = (row, col) => marks.add(row + ":" + col);
  const allNum = (a, b, c) => isNum(a) && isNum(b) && isNum(c);

  for (let i = 0; i <= N - 3; i++) {
    const L0 = getL(i), L1 = getL(i + 1), L2 = getL(i + 2);
    const R0 = getR(i), R1 = getR(i + 1), R2 = getR(i + 2);

    // CASE 1A — zigzag, identical (L-R-L and R-L-R)
    if (allNum(L0, R1, L2) && L0 === R1 && R1 === L2) {
      mark(i, "L"); mark(i + 1, "R"); mark(i + 2, "L");
    }
    if (allNum(R0, L1, R2) && R0 === L1 && L1 === R2) {
      mark(i, "R"); mark(i + 1, "L"); mark(i + 2, "R");
    }

    // CASE 1B — zigzag, consecutive asc or desc
    if (allNum(L0, R1, L2) &&
        ((R1 === L0 + 1 && L2 === L0 + 2) || (R1 === L0 - 1 && L2 === L0 - 2))) {
      mark(i, "L"); mark(i + 1, "R"); mark(i + 2, "L");
    }
    if (allNum(R0, L1, R2) &&
        ((L1 === R0 + 1 && R2 === R0 + 2) || (L1 === R0 - 1 && R2 === R0 - 2))) {
      mark(i, "R"); mark(i + 1, "L"); mark(i + 2, "R");
    }

    // CASE 2 — same column: consecutive asc/desc OR three identical
    if (allNum(L0, L1, L2) &&
        ((L1 === L0 + 1 && L2 === L0 + 2) ||
         (L1 === L0 - 1 && L2 === L0 - 2) ||
         (L0 === L1 && L1 === L2))) {
      mark(i, "L"); mark(i + 1, "L"); mark(i + 2, "L");
    }
    if (allNum(R0, R1, R2) &&
        ((R1 === R0 + 1 && R2 === R0 + 2) ||
         (R1 === R0 - 1 && R2 === R0 - 2) ||
         (R0 === R1 && R1 === R2))) {
      mark(i, "R"); mark(i + 1, "R"); mark(i + 2, "R");
    }

    // CASE 3 — 2+1: identical (3A, 3B) OR consecutive (3C, 3D)
    if (allNum(L0, L1, R2) && L0 === L1 && L1 === R2) {
      mark(i, "L"); mark(i + 1, "L"); mark(i + 2, "R");
    }
    if (allNum(R0, R1, L2) && R0 === R1 && R1 === L2) {
      mark(i, "R"); mark(i + 1, "R"); mark(i + 2, "L");
    }
    // CASE 3C — L vertical consecutive, R diagonal matches either or extends
    // in the direction of the pair (ascending → max+1, descending → min−1)
    if (allNum(L0, L1, R2) && Math.abs(L0 - L1) === 1) {
      const ext = L1 === L0 + 1 ? L0 + 2 : L0 - 2;
      if (R2 === L0 || R2 === L1 || R2 === ext) {
        mark(i, "L"); mark(i + 1, "L"); mark(i + 2, "R");
      }
    }
    // CASE 3D — R vertical consecutive, L diagonal matches either or extends
    // in the direction of the pair (ascending → max+1, descending → min−1)
    if (allNum(R0, R1, L2) && Math.abs(R0 - R1) === 1) {
      const ext = R1 === R0 + 1 ? R0 + 2 : R0 - 2;
      if (L2 === R0 || L2 === R1 || L2 === ext) {
        mark(i, "R"); mark(i + 1, "R"); mark(i + 2, "L");
      }
    }

    // CASE 4 — ABA same column, middle differs by exactly 1 (up or down)
    if (allNum(L0, L1, L2) && L2 === L0 && Math.abs(L1 - L0) === 1) {
      mark(i, "L"); mark(i + 1, "L"); mark(i + 2, "L");
    }
    if (allNum(R0, R1, R2) && R2 === R0 && Math.abs(R1 - R0) === 1) {
      mark(i, "R"); mark(i + 1, "R"); mark(i + 2, "R");
    }

    // CASE 5 — N, N+1, N+1 same column
    if (allNum(L0, L1, L2) && L1 === L0 + 1 && L2 === L0 + 1) {
      mark(i, "L"); mark(i + 1, "L"); mark(i + 2, "L");
    }
    if (allNum(R0, R1, R2) && R1 === R0 + 1 && R2 === R0 + 1) {
      mark(i, "R"); mark(i + 1, "R"); mark(i + 2, "R");
    }

    // CASE 6 — zigzag, first and second consecutive, third = first or second
    if (allNum(L0, R1, L2) && Math.abs(L0 - R1) === 1 && (L2 === L0 || L2 === R1)) {
      mark(i, "L"); mark(i + 1, "R"); mark(i + 2, "L");
    }
    if (allNum(R0, L1, R2) && Math.abs(R0 - L1) === 1 && (R2 === R0 || R2 === L1)) {
      mark(i, "R"); mark(i + 1, "L"); mark(i + 2, "R");
    }
  }
  return marks;
}

  // --- batches -------------------------------------------------------------

  async function loadBatchList() {
    const url = filterDate
      ? `/api/batches/?date=${encodeURIComponent(filterDate)}`
      : "/api/batches/";
    const { body } = await apiGet(url);
    const ul = $("#batch-list");
    ul.innerHTML = "";
    for (const b of body.batches) {
      const li = document.createElement("li");
      li.className = "batch-item";
      if (b.is_closed) li.classList.add("closed");
      if (b.id === currentBatchId) li.classList.add("active");

      const label = document.createElement("span");
      label.className = "batch-label";
      label.textContent = `${b.date}${b.label ? " — " + b.label : ""} (${b.entry_count})`;
      label.addEventListener("click", () => {
        window.location.href = "/batch/" + b.id + "/";
      });
      li.appendChild(label);

      const del = document.createElement("button");
      del.className = "batch-delete";
      del.textContent = "×";
      del.title = "Delete this batch";
      del.addEventListener("click", (ev) => {
        ev.stopPropagation();
        deleteBatchById(b.id, b.date, b.label, b.entry_count);
      });
      li.appendChild(del);

      ul.appendChild(li);
    }

    const count = $("#batch-count");
    const total = body.batches.length;
    const shown = body.batches.length;
    if (filterDate) {
      count.textContent = `Showing ${shown} batch${shown === 1 ? "" : "es"} on ${filterDate}`;
    } else if (total === 0) {
      count.textContent = "No batches today";
    } else {
      count.textContent = `${total} batch${total === 1 ? "" : "es"} today`;
    }
  }

  async function deleteBatchById(id, date, label, entryCount) {
    const desc = `${date}${label ? " — " + label : ""}`;
    const msg = `Delete batch "${desc}" (${entryCount} entries)?\n\nThis cannot be undone.`;
    if (!confirm(msg)) return;
    await removeBatch(id);
  }

  async function deleteBatch() {
    if (!currentBatchId) return;
    const title = $("#active-batch-title").textContent;
    if (!confirm(`Delete batch "${title}"?\n\nThis cannot be undone.`)) return;
    const r = await fetch(`/api/batches/${currentBatchId}/delete/`, {
      method: "DELETE",
      headers: { "X-CSRFToken": getCookie("csrftoken") || "" },
    });
    if (!r.ok) { setStatus("delete failed", "error"); return; }
    window.location.href = "/";
  }

  async function removeBatch(id) {
    const r = await fetch(`/api/batches/${id}/delete/`, {
      method: "DELETE",
      headers: { "X-CSRFToken": getCookie("csrftoken") || "" },
    });
    if (!r.ok) { setStatus("delete failed", "error"); return; }
    await loadBatchList();
  }

  async function createBatch() {
    const date = $("#new-date").value;
    const label = $("#new-label").value;
    const { ok, body } = await apiPost("/api/batches/create/", { date, label });
    if (!ok) { setStatus(body.error || "create failed", "error"); return; }
    window.location.href = "/batch/" + body.id + "/";
  }

  async function openBatch(id) {
    const { ok, body } = await apiGet(`/api/batches/${id}/`);
    if (!ok) { setStatus("load failed", "error"); return false; }
    currentBatchId = id;
    currentEntries = body.entries || [];
    $("#active-batch-title").textContent =
      `${body.date}${body.label ? " — " + body.label : ""}` +
      (body.is_closed ? " [closed]" : "");

    // Status badge: open / closed but still editable today / locked
    const meta = $("#batch-meta");
    meta.innerHTML = "";
    const badge = document.createElement("span");
    if (!body.is_closed) {
      badge.className = "badge";
      badge.textContent = "open";
    } else if (body.editable) {
      badge.className = "badge closed-editable";
      badge.textContent = "closed — editable today";
    } else {
      badge.className = "badge locked";
      badge.textContent = "locked";
    }
    meta.appendChild(badge);

    $("#btn-close-batch").disabled = body.is_closed;
    $("#btn-save").disabled = !body.editable;
    $("#btn-pdf-save").disabled = !body.editable;
    $("#btn-preview").disabled = false;
    if (currentEntries.length > 0) {
      $("#result-section").hidden = false;
      renderResult(currentEntries);
    } else {
      $("#result-section").hidden = true;
      const summary = $("#result-summary");
      if (summary) summary.textContent = "";
    }
    setStatus(body.editable ? "" : "locked (closed on a previous day)", body.editable ? "" : "error");
    return true;
  }

  async function closeBatch() {
    if (!currentBatchId) return;
    if (!confirm("Close this batch? Entries will still be editable for the rest of today, then locked.")) return;
    const { ok, body } = await apiPost(`/api/batches/${currentBatchId}/close/`, {});
    if (!ok) { setStatus(body.error || "close failed", "error"); return; }
    await openBatch(currentBatchId);
  }

  // --- paste + preview + save ---------------------------------------------

  async function previewPaste() {
    if (!currentBatchId) return;
    const text = $("#paste-input").value;
    const order = "col";
    const btn = $("#btn-preview");
    setBusy(btn, true);
    let res;
    try {
      res = await apiPost(
        `/api/batches/${currentBatchId}/paste/`,
        { text, order, dry_run: true }
      );
    } finally {
      setBusy(btn, false);
    }
    const { ok, body } = res;
    if (!ok) {
      const errs = body.parse_errors || [];
      const msg = errs.length ? formatParseErrors(errs) : (body.error || "preview failed");
      setStatus(msg, "error");
      return;
    }
    // The dry-run response already carries book1/book2 lookups per pair.
    let msg = `Would create ${body.count} entries from ${body.spins.length} spins`;
    if (body.auto_splits && body.auto_splits.length) {
      const details = body.auto_splits.map(s => `${s.raw} → ${s.parts.join("+")}`).join(", ");
      msg += ` · auto-split ${body.auto_splits.length} token${body.auto_splits.length === 1 ? "" : "s"}: ${details}`;
    }
    setStatus(msg, "ok");
    renderPreview(body.entries);
  }

  function renderPreview(specEntries) {
    // Preview entries are enriched with doc values by the dry-run API.
    const rows = specEntries.map((e, i) => {
      if (e.kind === "gap") {
        return { position: i, kind: "gap" };
      }
      return {
        position: i,
        kind: "pair",
        a: e.a,
        b: e.b,
        book1: e.book1 == null ? null : e.book1,
        book2: e.book2 == null ? null : e.book2,
      };
    });
    $("#result-section").hidden = false;
    renderResult(rows);
  }

  async function savePaste() {
    if (!currentBatchId) return;
    const text = $("#paste-input").value;
    const order = "col";
    const btn = $("#btn-save");
    setBusy(btn, true);
    let res;
    try {
      res = await apiPost(
        `/api/batches/${currentBatchId}/paste/`,
        { text, order, dry_run: false }
      );
    } finally {
      setBusy(btn, false);
    }
    const { ok, body } = res;
    if (!ok) {
      const errs = body.parse_errors || [];
      const msg = errs.length ? formatParseErrors(errs) : (body.error || "save failed");
      setStatus(msg, "error");
      return;
    }
    $("#paste-input").value = "";
    let reloaded = false;
    try {
      reloaded = await openBatch(currentBatchId);  // reload with values joined
    } catch (err) {
      reloaded = false;
    }
    if (reloaded) {
      let msg = `saved ${body.created} entries from ${body.spins_parsed} spins`;
      if (body.auto_splits && body.auto_splits.length) {
        const details = body.auto_splits.map(s => `${s.raw} → ${s.parts.join("+")}`).join(", ");
        msg += ` · auto-split ${body.auto_splits.length}: ${details}`;
      }
      setStatus(msg, "ok");
    }
  }

  // --- PDF upload (Bad Homburg / Wiesbaden permanenz sheets) ----------------

  async function uploadPdf(dryRun) {
    if (!currentBatchId) return;
    const fileInput = $("#pdf-file");
    const file = fileInput.files && fileInput.files[0];
    if (!file) {
      setStatus("choose a PDF file first", "error");
      return;
    }
    const btnId = dryRun ? "#btn-pdf-preview" : "#btn-pdf-save";
    setBusy($(btnId), true);
    try {
      const form = new FormData();
      form.append("file", file);
      const url = `/api/batches/${currentBatchId}/upload-pdf/` +
                  (dryRun ? "?dry_run=true" : "");
      const r = await fetch(url, {
        method: "POST",
        body: form,
        headers: { "X-CSRFToken": getCookie("csrftoken") || "" },
      });
      if (r.status === 401) {
        window.location.href = "/login/";
        return;
      }
      const body = await r.json();
      if (!r.ok) {
        setStatus(body.error || "PDF upload failed", "error");
        return;
      }
      const pageSummary = body.page_counts
        ? " · pages: " + body.page_counts.join("+")
        : "";
      if (dryRun) {
        setStatus(
          `PDF (${body.source_format}) parsed: ${body.spins.length} spins, ` +
          `${body.count} entries${pageSummary}`,
          "ok"
        );
        renderPreview(body.entries);
      } else {
        fileInput.value = "";
        await openBatch(currentBatchId);  // reload with values joined
        setStatus(
          `saved ${body.created} entries from PDF ` +
          `(${body.source_format}, ${body.spins_parsed} spins)${pageSummary}`,
          "ok"
        );
      }
    } finally {
      setBusy($(btnId), false);
    }
  }

  // --- result rendering ----------------------------------------------------

function renderResult(entries) {
  const container = $("#result-grid");
  container.innerHTML = "";
  container.className = "result-columns";
  const marks = detectPatterns(entries);

  const CHUNK = 20;
  for (let i = 0; i < entries.length; i += CHUNK) {
    const chunkStart = i;
    const chunk = entries.slice(i, i + CHUNK);
    const col = document.createElement("div");
    col.className = "result-column";

    const header = document.createElement("div");
    header.className = "result-header";
    header.innerHTML = `<span>pair</span><span>book1</span><span>book2</span>`;
    col.appendChild(header);

    for (let k = 0; k < chunk.length; k++) {
      const e = chunk[k];
      const rowIndex = chunkStart + k;
      const row = document.createElement("div");
      row.className = "result-row" + (e.kind === "gap" ? " gap-row" : "");
      if (e.kind === "gap") {
        row.innerHTML = `<span class="pair">-</span><span class="v1"></span><span class="v2"></span>`;
      } else {
        const v1 = e.book1 == null ? "—" : e.book1;
        const v2 = e.book2 == null ? "—" : e.book2;
        const cls1 = marks.has(rowIndex + ":L") ? "v1 pattern-red" : "v1";
        const cls2 = marks.has(rowIndex + ":R") ? "v2 pattern-red" : "v2";
        row.innerHTML =
          `<span class="pair">${e.a}#${e.b}</span>` +
          `<span class="${cls1}">${v1}</span>` +
          `<span class="${cls2}">${v2}</span>`;
      }
      col.appendChild(row);
    }
    container.appendChild(col);
  }

  const pairs = entries.filter(e => e.kind === "pair").length;
  const gaps = entries.filter(e => e.kind === "gap").length;
  const parts = [];
  if (pairs) parts.push(`${pairs} pair${pairs === 1 ? "" : "s"}`);
  if (gaps)  parts.push(`${gaps} gap${gaps === 1 ? "" : "s"}`);
  const summary = document.getElementById("result-summary");
  if (summary) summary.textContent = parts.join(" · ");
}
  async function copyResult() {
    const COLS = 20;
    const columns = [];
    for (let i = 0; i < currentEntries.length; i += COLS) {
      columns.push(currentEntries.slice(i, i + COLS));
    }
    const lines = [];
    for (let r = 0; r < COLS; r++) {
      const parts = [];
      for (const col of columns) {
        const e = col[r];
        if (!e) {
          parts.push("\t\t\t");
        } else if (e.kind === "gap") {
          parts.push("-\t\t\t");
        } else {
          const v1 = e.book1 == null ? "—" : e.book1;
          const v2 = e.book2 == null ? "—" : e.book2;
          parts.push(`${e.a}#${e.b}\t${v1}\t${v2}\t`);
        }
      }
      const line = parts.join("").replace(/\t+$/, "");
      if (line) lines.push(line);
    }
    const text = lines.join("\n");
    try {
      await navigator.clipboard.writeText(text);
      setStatus("copied " + lines.length + " lines", "ok");
    } catch (err) {
      // Fallback: select from a temp textarea
      const ta = document.createElement("textarea");
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
      setStatus("copied (fallback)", "ok");
    }
  }

  // --- wire it up ----------------------------------------------------------

  document.addEventListener("DOMContentLoaded", () => {
    const hasBatchList = !!document.getElementById("batch-list");
    const hasBatchDetail = !!document.getElementById("batch-context");

    if (hasBatchList) {
      // Home page — batch list
      $("#new-date").value = new Date().toISOString().slice(0, 10);
      $("#btn-create").addEventListener("click", createBatch);
      $("#filter-date").addEventListener("change", (e) => {
        filterDate = e.target.value || null;
        loadBatchList();
      });
      $("#btn-filter-clear").addEventListener("click", () => {
        filterDate = null;
        $("#filter-date").value = "";
        loadBatchList();
      });
      loadBatchList();
    }

    if (hasBatchDetail) {
      // Batch detail page
      const ctx = $("#batch-context");
      currentBatchId = parseInt(ctx.dataset.batchId, 10);

      $("#btn-close-batch").addEventListener("click", closeBatch);
      $("#btn-delete-batch").addEventListener("click", deleteBatch);
      $("#btn-preview").addEventListener("click", previewPaste);
      $("#btn-save").addEventListener("click", savePaste);
      $("#btn-pdf-preview").addEventListener("click", () => uploadPdf(true));
      $("#btn-pdf-save").addEventListener("click", () => uploadPdf(false));
      $("#btn-copy").addEventListener("click", copyResult);
      $("#paste-input").addEventListener("keydown", (e) => {
        if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
          e.preventDefault();
          savePaste();
        }
      });

      openBatch(currentBatchId);
    }
  });

})();
