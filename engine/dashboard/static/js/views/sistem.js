import { h, replace, num } from "../dom.js";
import { api } from "../api.js";
import { badge, copyButton, emptyState, errorState, loadingState, section, table, toast } from "../ui.js";

export function mount(root) {
  const body = h("div");
  replace(root, h("header", { class: "page-head" }, h("h1", {}, "Sistem")), body);

  async function load() {
    replace(body, loadingState());
    try {
      render(await api("/system/status"));
    } catch (err) {
      replace(body, errorState(err, load));
    }
  }

  function render(s) {
    const warnings = s.warnings.length
      ? h("section", { class: "block", "aria-labelledby": "warn-title" },
        h("h2", { class: "block-title", id: "warn-title" }, `Perlu perhatian (${s.warnings.length})`),
        h("ul", { class: "warnings" }, s.warnings.map((w) => h("li", {}, w))))
      : h("p", { class: "note-ok" }, "Tidak ada peringatan konfigurasi.");

    const results = h("div", { "aria-live": "polite" });
    const testButton = h("button", { type: "button", class: "btn btn-quiet", disabled: !s.llm.providers.length }, "Uji koneksi semua penyedia");
    testButton.addEventListener("click", async () => {
      testButton.disabled = true;
      replace(results, loadingState("Menguji, tiap penyedia dipanggil satu kali"));
      try {
        const { results: rows } = await api("/system/test-llm", { method: "POST" });
        replace(results, table(["Penyedia", "Hasil", { label: "Waktu", num: true }, "Catatan"], rows.map((r) => h("tr", {},
          h("th", { scope: "row" }, r.name), h("td", {}, badge(r.ok ? "Berhasil" : "Gagal", r.ok ? "ok" : "attn")),
          h("td", { class: "num" }, `${num(r.latency_ms)} ms`), h("td", {}, r.error ?? ""))), "Hasil uji koneksi"));
      } catch (err) { replace(results, errorState(err)); }
      testButton.disabled = false;
    });

    const providers = s.llm.providers.length
      ? table(["Urutan", "Penyedia", "Model", "Gambar"], s.llm.providers.map((p, i) => h("tr", {},
        h("td", {}, i === 0 ? "Utama" : `Cadangan ${i}`), h("th", { scope: "row" }, p.name), h("td", {}, h("code", { class: "mono" }, p.model)),
        h("td", {}, p.vision ? "Bisa" : "Tidak"))), "Penyedia LLM")
      : emptyState("Belum ada penyedia LLM.", "Isi GEMINI_API_KEY, GROQ_API_KEY, atau NVIDIA_API_KEY di .env lalu mulai ulang server.");

    const kv = (rows) => h("dl", { class: "kv" }, rows.map(([k, v]) => h("div", {}, h("dt", {}, k), h("dd", {}, v))));
    const yes = (v) => (v ? "Aktif" : "Nonaktif");
    const base = s.public_base_url ?? location.origin;

    replace(body,
      warnings,
      section("Penyedia LLM", providers, h("div", { class: "toolbar" }, testButton), results,
        h("p", { class: "muted" }, "Jawaban dicoba berurutan; bila satu gagal (kuota, error, jaringan), penyedia berikutnya dipakai. Uji koneksi memakai satu permintaan kecil per penyedia.")),
      h("div", { class: "cols" },
        section("Kemampuan",
          kv([
            ["Pencarian web", `${yes(s.web_search.enabled)}${s.web_search.enabled ? `, ${s.web_search.backend}, maks ${s.web_search.max_rounds} putaran` : ""}`],
            ["Embedding (RAG)", s.embeddings.configured ? `${s.embeddings.model}, ${s.embeddings.dimensions} dimensi` : "Belum ada kunci, pencarian memakai kata kunci"],
            ["Ambang RAG", `skor minimal ${s.rag.min_score}, ${s.rag.top_k} potongan`],
            ["Lampiran", `${yes(s.media.enabled)}, maks ${s.media.max_mb} MB`],
            ["Mengetik seperti manusia", s.typing.enabled ? `${s.typing.chars_per_second} karakter/detik, jeda maks ${s.typing.max_seconds} dtk, maks ${s.typing.max_bubbles} gelembung` : "Nonaktif"],
          ])),
        section("Batas dan penyimpanan",
          kv([
            ["Batas pesan", `${s.limits.messages_per_minute} per menit per pengguna`],
            ["Riwayat ke LLM", `${s.limits.window_size} pesan terakhir`],
            ["Sesi idle ditutup", `setelah ${s.limits.idle_minutes} menit`],
            ["Database", s.storage.database],
            ["Memori cepat", s.storage.redis ? "Redis" : "Dalam proses"],
            ["Notifikasi eskalasi", s.handover_webhook ? "Webhook terpasang" : "Tidak ada"],
          ]))),
      section("Alamat webhook",
        h("p", { class: "muted" }, s.public_base_url ? "Daftarkan alamat ini di platform." : "PUBLIC_BASE_URL belum diatur; alamat di bawah memakai alamat halaman ini dan hanya benar bila server diakses publik lewat https."),
        h("div", { class: "copy-row" }, h("span", { class: "field-label" }, "Instagram, Messenger, WhatsApp"),
          h("input", { class: "input mono", readonly: true, value: `${base}/webhooks/meta`, "aria-label": "Alamat webhook Meta" }), copyButton(`${base}/webhooks/meta`)),
        h("p", { class: "muted" }, `Verify token ${s.meta.verify_token_set ? "terisi" : "BELUM terisi"} dan app secret ${s.meta.app_secret_set ? "terisi" : "BELUM terisi"} di .env (nilainya tidak ditampilkan). Telegram memakai alamat per akun yang dibuat saat kanal dihubungkan.`),
        h("p", { class: "muted" }, `WhatsApp Baileys memakai wa-bridge di ${s.whatsapp_baileys.bridge_url ?? "alamat yang belum diatur"}${s.whatsapp_baileys.token_set ? ", dengan token bridge" : ", tanpa token bridge"}.`)),
      h("p", { class: "muted" }, "Pengaturan sistem dibaca dari file .env saat server mulai. Ubah file itu lalu mulai ulang server; halaman ini hanya menampilkan nilai efektif tanpa kunci rahasia."));
  }

  load();
  return () => {};
}
