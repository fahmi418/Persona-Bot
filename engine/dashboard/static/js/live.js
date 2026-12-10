import { h, fmtClock, replace } from "./dom.js";

/** Penanda "live": hijau saat data terakhir berhasil dimuat, jingga bila gagal. */
export function liveIndicator() {
  const el = h("p", { class: "live", role: "status", "data-state": "wait" }, "Menghubungkan");
  let lastOk = null;
  return {
    el,
    ok() {
      lastOk = new Date().toISOString();
      el.dataset.state = "ok";
      replace(el, h("span", { class: "live-dot", "aria-hidden": "true" }), `Live, diperbarui ${fmtClock(lastOk)}`);
    },
    fail(err) {
      el.dataset.state = "error";
      const since = lastOk ? `Data terakhir ${fmtClock(lastOk)}. ` : "";
      replace(el, h("span", { class: "live-dot", "aria-hidden": "true" }), `Terputus. ${since}${err?.message ?? ""}`);
    },
  };
}
