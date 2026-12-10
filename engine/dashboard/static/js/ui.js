import { h, replace } from "./dom.js";

// ---------- pemberitahuan ----------

export function toast(message, kind = "ok") {
  const box = document.getElementById("toasts");
  const node = h("p", { class: `toast ${kind === "error" ? "toast-error" : ""}` }, message);
  box.append(node);
  setTimeout(() => node.remove(), kind === "error" ? 8000 : 4000);
}

// ---------- dialog ----------

export function openDialog({ title, body, actions = [], wide = false, onClose }) {
  const previous = document.activeElement;
  const dialog = h("dialog", { class: `dialog ${wide ? "dialog-wide" : ""}`, "aria-labelledby": "dlg-title" });
  const close = () => dialog.close();
  dialog.append(
    h("form", { method: "dialog", class: "dialog-inner", onsubmit: (e) => e.preventDefault() },
      h("header", { class: "dialog-head" },
        h("h2", { id: "dlg-title" }, title),
        h("button", { type: "button", class: "btn btn-quiet", "aria-label": "Tutup dialog", onclick: close }, "Tutup")),
      h("div", { class: "dialog-body" }, body),
      actions.length ? h("footer", { class: "dialog-actions" }, actions.map((a) => actionButton(a, close))) : null));
  dialog.addEventListener("close", () => {
    dialog.remove();
    previous?.focus?.();
    onClose?.();
  });
  document.body.append(dialog);
  dialog.showModal();
  return { dialog, close };
}

function actionButton({ label, kind = "quiet", onClick, keepOpen = false }, close) {
  const button = h("button", { type: "button", class: `btn btn-${kind}` }, label);
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      const result = await onClick?.();
      if (!keepOpen && result !== false) close();
    } finally {
      button.disabled = false;
    }
  });
  return button;
}

export function confirmDialog({ title, message, confirmLabel, danger = false, requireText }) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (value) => { if (!settled) { settled = true; resolve(value); } };
    let input = null;
    const body = [h("p", {}, message)];
    if (requireText) {
      input = h("input", { class: "input", type: "text", autocomplete: "off", "aria-label": `Ketik ${requireText} untuk konfirmasi` });
      body.push(h("label", { class: "field" }, h("span", { class: "field-label" }, `Ketik "${requireText}" untuk melanjutkan`), input));
    }
    const { close } = openDialog({
      title,
      body,
      onClose: () => finish(false),
      actions: [
        { label: "Batal", kind: "quiet", onClick: () => finish(false) },
        {
          label: confirmLabel, kind: danger ? "danger" : "primary", keepOpen: true,
          onClick: () => {
            if (requireText && input.value.trim() !== requireText) { input.focus(); return false; }
            finish(true);
            close();
          },
        },
      ],
    });
    input?.focus();
  });
}

// ---------- status tampilan: kosong, memuat, galat ----------

export function loadingState(text = "Memuat data") {
  return h("p", { class: "state state-loading", role: "status" }, h("span", { class: "spinner", "aria-hidden": "true" }), text);
}

export function emptyState(title, hint, action) {
  return h("div", { class: "state state-empty" },
    h("p", { class: "state-title" }, title),
    hint ? h("p", { class: "state-hint" }, hint) : null,
    action ?? null);
}

export function errorState(err, retry) {
  return h("div", { class: "state state-error", role: "alert" },
    h("p", { class: "state-title" }, "Data belum bisa dimuat"),
    h("p", { class: "state-hint" }, err?.message ?? String(err)),
    retry ? h("button", { type: "button", class: "btn btn-quiet", onclick: retry }, "Coba lagi") : null);
}

// ---------- komponen kecil ----------

export function copyButton(text, label = "Salin") {
  const button = h("button", { type: "button", class: "btn btn-quiet btn-small" }, label);
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(text);
      toast("Tersalin ke clipboard.");
    } catch {
      toast("Browser menolak akses clipboard. Salin manual dari kotak teks.", "error");
    }
  });
  return button;
}

let fieldSeq = 0;

/** Label dikaitkan lewat for/id (nama kolom = teks label saja); petunjuk lewat aria-describedby. */
export function field(label, control, hint) {
  const id = control.id || `f-${++fieldSeq}`;
  control.id = id;
  const hintId = hint ? `${id}-hint` : null;
  if (hintId) control.setAttribute("aria-describedby", hintId);
  return h("div", { class: "field" },
    h("label", { class: "field-label", for: id }, label),
    control,
    hint ? h("span", { class: "field-hint", id: hintId }, hint) : null);
}

export function badge(text, tone = "neutral") {
  return h("span", { class: `tag tag-${tone}` }, text);
}

export function section(title, ...children) {
  return h("section", { class: "block" }, h("h2", { class: "block-title" }, title), ...children);
}

export function table(headers, rows, caption) {
  return h("div", { class: "table-wrap" },
    h("table", { class: "table" },
      caption ? h("caption", { class: "sr-only" }, caption) : null,
      h("thead", {}, h("tr", {}, headers.map((t) => h("th", { scope: "col", class: t.num ? "num" : "" }, t.label ?? t)))),
      h("tbody", {}, rows)));
}

// ---------- polling ----------

/** Jalankan fn sekarang lalu tiap `ms`; berhenti saat tab tersembunyi; tidak menumpuk permintaan. */
export function poll(fn, ms) {
  let stopped = false, running = false, timer = null;
  async function tick() {
    if (stopped || running) return;
    if (document.visibilityState === "hidden") return schedule();
    running = true;
    try { await fn(); } finally { running = false; schedule(); }
  }
  function schedule() {
    if (!stopped) { clearTimeout(timer); timer = setTimeout(tick, ms); }
  }
  const onVisible = () => { if (document.visibilityState === "visible") tick(); };
  document.addEventListener("visibilitychange", onVisible);
  tick();
  return {
    stop() { stopped = true; clearTimeout(timer); document.removeEventListener("visibilitychange", onVisible); },
    now: tick,
  };
}

export { replace };
