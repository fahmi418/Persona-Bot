// Pembangun DOM. Semua teks lewat textContent, tidak pernah innerHTML:
// isi pesan berasal dari pengguna akhir dan harus diperlakukan sebagai data.

export function h(tag, attrs = {}, ...children) {
  const el = tag === "svg" || attrs.ns === "svg"
    ? document.createElementNS("http://www.w3.org/2000/svg", tag)
    : document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value == null || value === false || key === "ns") continue;
    if (key === "class") el.setAttribute("class", value);
    else if (key.startsWith("on") && typeof value === "function") el.addEventListener(key.slice(2), value);
    else if (key === "dataset") Object.assign(el.dataset, value);
    else if (key === "value") el.value = value;
    else if (key === "checked" || key === "disabled" || key === "selected" || key === "hidden") el[key] = Boolean(value);
    else el.setAttribute(key, value === true ? "" : value);
  }
  append(el, children);
  return el;
}

export function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child == null || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

export function svg(tag, attrs = {}, ...children) {
  return h(tag, { ...attrs, ns: "svg" }, ...children);
}

export function replace(el, ...children) {
  el.replaceChildren();
  return append(el, children);
}

const nf = new Intl.NumberFormat("id-ID");
export const num = (n) => nf.format(n ?? 0);

export function fmtClock(iso) {
  return iso ? new Date(iso).toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit" }) : "";
}

export function fmtDateTime(iso) {
  return iso
    ? new Date(iso).toLocaleString("id-ID", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })
    : "";
}

export function ago(iso, now = Date.now()) {
  if (!iso) return "";
  const s = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (s < 45) return "baru saja";
  if (s < 3600) return `${Math.round(s / 60)} mnt lalu`;
  if (s < 86400) return `${Math.floor(s / 3600)} j ${Math.round((s % 3600) / 60)} mnt lalu`;
  return `${Math.floor(s / 86400)} hari lalu`;
}

export function waited(iso, now = Date.now()) {
  if (!iso) return "";
  const m = Math.max(0, Math.round((now - new Date(iso).getTime()) / 60000));
  if (m < 1) return "kurang dari 1 mnt";
  if (m < 60) return `${m} mnt`;
  return `${Math.floor(m / 60)} j ${m % 60} mnt`;
}

export const CHANNELS = {
  telegram: "Telegram",
  whatsapp_baileys: "WhatsApp (Baileys, scan QR)",
  instagram: "Instagram",
  messenger: "Messenger",
  whatsapp: "WhatsApp Cloud API",
  web: "Web widget",
};

export const REASONS = {
  lead_complete: "Kebutuhan klien lengkap",
  user_request: "Pengguna minta bicara langsung",
  legal_or_negative: "Keluhan hukum atau emosi negatif",
  repeat_failure: "Bot gagal paham berulang",
  high_value_transaction: "Transaksi bernilai besar",
  agent_takeover: "Kamu ambil alih",
};

export const channelName = (c) => CHANNELS[c] ?? c;
export const reasonName = (r) => REASONS[r] ?? r ?? "";

export function statusOf(conv) {
  if (conv.status === "escalated") return conv.awaiting_human ? "Menunggu balasanmu" : "Kamu yang membalas";
  if (conv.status === "active_bot") return "Ditangani bot";
  return "Ditutup";
}

export function lines(text) {
  return text.split("\n").map((t) => t.trim()).filter(Boolean);
}

export function debounce(fn, ms) {
  let timer;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
}
