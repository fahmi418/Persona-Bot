// Klien API. Kunci admin disimpan di sessionStorage: hilang saat tab ditutup, tidak ikut ke tab lain.

const KEY = "persona-admin-key";

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

let onUnauthorized = () => {};
export const setUnauthorizedHandler = (fn) => { onUnauthorized = fn; };

export function getKey() {
  try { return sessionStorage.getItem(KEY) || ""; } catch { return ""; }
}
export function setKey(value) {
  try { value ? sessionStorage.setItem(KEY, value) : sessionStorage.removeItem(KEY); } catch { /* mode privat */ }
}

function messageFrom(body, status) {
  const detail = body && body.detail;
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const parts = [];
    if (detail.message) parts.push(detail.message);
    if (detail.missing_fields && detail.missing_fields.length) parts.push(`Belum terisi: ${detail.missing_fields.join(", ")}.`);
    if (parts.length) return parts.join(" ");
  }
  if (Array.isArray(detail) && detail.length) {
    return detail.map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ");
  }
  return `Permintaan gagal (HTTP ${status}).`;
}

export async function api(path, { method = "GET", json, form, params, signal, quiet401 = false } = {}) {
  const url = new URL(`/api/v1${path}`, location.origin);
  for (const [k, v] of Object.entries(params || {})) {
    if (v !== undefined && v !== null && v !== "") url.searchParams.set(k, v);
  }
  const headers = { "x-api-key": getKey() };
  let body;
  if (json !== undefined) {
    headers["content-type"] = "application/json";
    body = JSON.stringify(json);
  } else if (form) {
    body = form;
  }
  let res;
  try {
    res = await fetch(url, { method, headers, body, signal });
  } catch (err) {
    if (err.name === "AbortError") throw err;
    throw new ApiError(0, "Server tidak bisa dihubungi. Periksa apakah proses engine masih berjalan.");
  }
  let data = null;
  if (res.headers.get("content-type")?.includes("application/json")) data = await res.json();
  if (res.status === 401) {
    setKey("");
    if (!quiet401) onUnauthorized();
    throw new ApiError(401, messageFrom(data, 401));
  }
  if (!res.ok) throw new ApiError(res.status, messageFrom(data, res.status));
  return data;
}
