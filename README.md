# Persona AI Engine

Formulir intake `.docx` → persona AI → chatbot multi-kanal (Telegram, Instagram, Messenger, WhatsApp Cloud API, WhatsApp Baileys via scan QR, web widget), sesuai `prd-engine-persona-ai.md`.

```
engine/
  docx_parser.py     formulir .docx -> data terstruktur
  prompt_builder.py  data -> System Prompt (template PRD)
  core.py            pipeline: consent -> guardrails -> LLM -> eskalasi -> ringkasan sesi
  channels/          adapter Telegram, Instagram, Messenger, WhatsApp Cloud API, WhatsApp Baileys, web
  routes_admin.py    API admin: intake, klien, kanal, dashboard agen, penghapusan data
  routes_hooks.py    webhook platform + API widget web
  db.py memory.py    PostgreSQL/SQLite + Redis/in-memory
  polling.py         Telegram long polling untuk dev lokal
```

> **Mode personal.** Untuk meniru gaya satu orang (bukan bisnis): menu **Persona** di dashboard cukup meminta satu nama, lalu form Gaya persona. Pesan persetujuan menyebut bahwa pengguna ngobrol dengan AI yang meniru gaya orang itu; bot tetap mengaku AI bila ditanya. Menu Profil, tab Batasan (topik terlarang, kapan bot berhenti agar kamu mengambil alih), dan Bahan referensi (tulisan, transkrip) melengkapinya. Fitur formulir intake .docx dan pengaturan bisnis tetap ada di API, hanya disembunyikan dari dashboard.
>
> Database lama otomatis diberi kolom baru saat server mulai (migrasi ringan, tanpa menghapus data).

## Menjalankan

```bash
pip install -r requirements-dev.txt
# .env sudah dibuat (rahasia acak terisi). Isi GEMINI_API_KEY dan/atau GROQ_API_KEY.
python -m pytest tests
uvicorn engine.app:create_app --factory --port 8000
# WhatsApp Baileys (opsional, terminal kedua):
cd wa-bridge && npm install && npm start
# produksi: docker compose up --build   (Postgres + Redis + app + wa-bridge)
```

Semua endpoint `/api/v1/...` (kecuali `/api/v1/web/...`) butuh header `x-api-key: <ADMIN_API_KEY>`.

## LLM, orkestrasi, dan emoji

- **Gemini (utama) -> Groq -> NVIDIA NIM:** kalau satu provider gagal (kuota, 5xx, jaringan), jawaban otomatis dicoba di provider berikutnya. Gambar hanya dikirim ke provider bervisi (Gemini, lalu NVIDIA). Keduanya lewat endpoint kompatibel OpenAI; model diatur di `.env`.
- **Tool web:** model boleh memanggil `web_search` (Tavily bila `TAVILY_API_KEY` ada, selain itu DuckDuckGo) dan `fetch_url` sampai `MAX_TOOL_ROUNDS` putaran. `fetch_url` menolak alamat internal (SSRF) dan hasil web dibungkus sebagai data tidak tepercaya. Matikan dengan `WEB_SEARCH_ENABLED=false`.
- **Emoji:** batas per balasan diturunkan dari Tone of Voice di formulir (Formal = tanpa emoji, Ramah/Kasual hingga 3) dan dipaksakan kode setelah balasan jadi.

## Dashboard

Buka `http://localhost:8000/dashboard/` (atau `/` yang mengalihkan ke sana) dan masuk dengan `ADMIN_API_KEY`. Tanpa build step: file statis dilayani engine sendiri, tanpa CDN, jalan offline.

| Halaman | Isi |
|---|---|
| Pantau | Antrean agen manusia (paling atas), fakta ringkas, grafik pesan per jam/hari, aktivitas per kanal, penyedia LLM yang menjawab (tanda cadangan terpakai), alasan eskalasi. Diperbarui tiap 5 detik. |
| Percakapan | Semua kanal dalam satu daftar dengan filter status, kanal, dan ID. Utas live, ambil alih dari bot, balas sebagai agen, kembalikan ke bot, tutup sesi. Jumlah antrean tampil di menu dan judul tab. |
| Klien | Tambah klien (dari .docx atau manual), **Gaya persona** (form template AI Clone dengan pratinjau prompt live), aturan dan eskalasi, hubungkan/jeda/putuskan kanal, kelola dokumen pengetahuan dan uji pencarian, hapus data satu pengguna atau seluruh klien. |
| Sistem | Peringatan konfigurasi nyata, urutan penyedia LLM, uji koneksi tiap penyedia, status RAG/pencarian web/mengetik, alamat webhook. Hanya baca: pengaturan global diubah di `.env`. |

Keamanan: kunci admin hanya di `sessionStorage` (hilang saat tab ditutup); CSP ketat tanpa script/style inline; isi pesan pengguna dirender sebagai teks, tidak pernah HTML. Pembaruan live memakai polling, bukan WebSocket. Arah desain dan alasannya ada di `DESIGN.md`.

## Gaya persona (template AI Clone)

Di Klien > Gaya persona, isian form disusun menjadi System Prompt berstruktur `[ROLE & IDENTITAS]`, `[PROFIL & LATAR BELAKANG]`, `[TONE OF VOICE & GAYA BAHASA]`, `[ATURAN INTERAKSI (DO'S & DON'TS)]`, dan `[CONTOH PERCAKAPAN (FEW-SHOT EXAMPLES)]`. Bagian atau baris yang kosong dibuang, tidak ada placeholder yang tersisa di prompt. Maksimal 8 contoh percakapan dan 15 frasa khas, dengan batas panjang per kolom agar prompt tidak membengkak.

- Nama pemilik terisi: bot memakai template AI Clone. Kosong: bot memakai template bisnis (nama perusahaan, tujuan, tone).
- Pilihan emoji (tanpa, jarang, secukupnya, sering) dipaksakan engine sebagai batas 0/1/2/4 per balasan, bukan hanya diminta ke model.
- DO dan DON'T sama dengan daftar di tab Aturan dan eskalasi. Menyimpan satu tab tidak menghapus isi tab lain.
- Aturan operasional (mengaku AI bila ditanya, tidak mengarang fakta, anti prompt injection), pengetahuan klien (RAG), dan penanganan eskalasi tetap berlaku di atas template ini.
- API: `POST /api/v1/intake/submit` menerima `clone_profile`; `POST /api/v1/clients/{id}/system-prompt/preview` menyusun prompt dari draf tanpa menyimpan.

## Basis pengetahuan (RAG)

Klien mengunggah FAQ, katalog, atau SOP; bot menjawab fakta bisnis dari situ. Dokumen dipotong ±800 karakter, di-embed (Gemini), dan potongan paling relevan disisipkan ke prompt tiap pertanyaan. Jika jawabannya tidak ada, bot diminta mengaku tidak tahu (lalu eskalasi sesuai aturan gagal-paham). Tanpa kunci Gemini atau saat embedding gagal, pencarian jatuh ke kata kunci.

| Endpoint (admin) | Fungsi |
|---|---|
| `POST /api/v1/clients/{id}/knowledge` | unggah PDF / DOCX / TXT / MD / CSV (form `file`, opsional `title`) |
| `POST /api/v1/clients/{id}/knowledge/text` | `{title, text}` langsung |
| `GET /api/v1/clients/{id}/knowledge` | daftar dokumen |
| `DELETE /api/v1/clients/{id}/knowledge/{doc_id}` | hapus dokumen |
| `POST /api/v1/clients/{id}/knowledge/search` | `{query}`: uji apa yang akan ditemukan bot |
| `POST /api/v1/clients/{id}/knowledge-reindex` | embed ulang (setelah kunci Gemini diisi) |

## Gambar dan dokumen dari pengguna

Telegram (foto, dokumen), Instagram/Messenger (gambar, file), WhatsApp (gambar, dokumen), dan web (`POST /api/v1/web/{key}/upload`). Lampiran diunduh **setelah** pengguna setuju, gambar dideskripsikan Gemini (termasuk teks yang terlihat), PDF/DOCX/teks diekstrak lokal, dokumen panjang diringkas. Hanya teksnya yang disimpan; file asli tidak. Deskripsi melewati guardrail topik terlarang seperti pesan biasa, dan isinya diperlakukan sebagai data, bukan instruksi.

## Mengetik seperti manusia

Indikator "sedang mengetik" muncul langsung saat pesan diterima (Telegram, Instagram, Messenger, WhatsApp). Balasan dipecah per paragraf jadi maksimal 3 gelembung, tiap gelembung didahului jeda sebanding panjangnya; waktu berpikir LLM dihitung sebagai bagian jeda. Widget web menerima `typing_ms` per gelembung untuk menganimasikan sendiri. `TYPING_ENABLED=false` mengirim balasan utuh seketika.

## Alur kerja

1. **Daftarkan klien dari formulir:**
   `POST /api/v1/intake/upload-docx` (multipart `file`). Formulir harus lengkap dan Nama + Tanggal pihak klien terisi. Pratinjau tanpa menyimpan: `/api/v1/intake/parse-docx`.
   Alternatif JSON sesuai PRD: `POST /api/v1/intake/submit`.
2. **Sambungkan kanal:** `POST /api/v1/clients/{client_id}/channels`. Kredensial dicek ke platform sebelum disimpan, lalu dienkripsi.
3. Pesan masuk → end-user diminta menyetujui privasi (`SETUJU`) → bot menjawab sesuai persona.

## Menyambungkan kanal

Server harus punya URL **HTTPS publik** (`PUBLIC_BASE_URL`); saat dev pakai ngrok / cloudflared.

### Telegram
1. Buat bot lewat @BotFather, salin token.
2. ```bash
   curl -H "x-api-key: $ADMIN_API_KEY" -H "content-type: application/json" \
     -d '{"channel":"telegram","credentials":{"bot_token":"123456:ABC..."}}' \
     $BASE/api/v1/clients/$CLIENT_ID/channels
   ```
   Token dicek lewat `getMe`, webhook didaftarkan otomatis dengan secret token.
   Tanpa HTTPS publik: `python -m engine.polling <id akun dari respons>`.

### Instagram DM
1. Akun Instagram Business/Creator, Meta App dengan produk *Instagram* (Instagram Login), izin `instagram_business_manage_messages`.
2. Di dashboard Meta App → Webhooks: callback `PUBLIC_BASE_URL/webhooks/meta`, verify token = `META_VERIFY_TOKEN`, subscribe field `messages`. `META_APP_SECRET` = App Secret (dipakai memverifikasi tanda tangan webhook).
3. ```bash
   -d '{"channel":"instagram","credentials":{"access_token":"IGAA..."}}'
   ```
   Opsional `"app_secret"` di credentials bila klien memakai Meta App sendiri.
   Batas Meta: balasan hanya bisa dikirim dalam 24 jam sejak pesan terakhir pengguna.

### Facebook Messenger
Sama seperti Instagram: object `page`, kredensial `{"access_token": "<Page access token>"}`.

### WhatsApp (Baileys, scan QR)
Kanal `whatsapp_baileys` memakai [wa-bridge](wa-bridge/) Node.js dengan Baileys: tidak butuh Meta App, cukup pindai QR dari WhatsApp di ponsel. Ini bukan API resmi WhatsApp; risiko pembatasan nomor ada di pihak pengguna.

1. Jalankan bridge (butuh Node.js 20+):
   ```bash
   cd wa-bridge && npm install && npm start
   ```
   Env yang dibaca bridge: `PORT` (3001), `ENGINE_BASE_URL` (default `http://127.0.0.1:8000`, dipakai bila `PUBLIC_BASE_URL` kosong), `BRIDGE_TOKEN`, `SESSIONS_DIR` (default `./sessions`).
2. Di `.env` engine: `BAILEYS_BRIDGE_URL=http://127.0.0.1:3001` dan `BAILEYS_BRIDGE_TOKEN` (samakan dengan bridge bila diisi).
3. Dashboard → Profil → tab Kanal → **WhatsApp (Baileys, scan QR)**. QR tampil di dialog; pindai lewat WhatsApp → Perangkat tertaut. Status berubah menjadi terhubung dan nomor siap membalas.

Sesi auth disimpan di `wa-bridge/sessions/<id akun>/` dan dipulihkan otomatis saat bridge atau engine mulai ulang. Gambar dan dokumen dari WhatsApp diunduh lewat bridge lalu diproses seperti lampiran kanal lain. Memutuskan kanal dari dashboard akan logout sesi dan menghapus file sesi.

### WhatsApp (Cloud API)
Kredensial `{"access_token": "...", "phone_number_id": "..."}`, callback webhook sama (`/webhooks/meta`, field `messages`). PRD menyebut Mekari Qontak/Twilio; adapter ini memakai Cloud API Meta langsung. Provider lain tinggal menambah satu adapter di `engine/channels/`.

### Web widget
`{"channel":"web"}` mengembalikan `external_id` (kunci publik widget). Endpoint widget, tanpa API key:

| Endpoint | Fungsi |
|---|---|
| `GET /api/v1/web/{key}/config` | nama persona + teks persetujuan untuk banner |
| `POST /api/v1/web/{key}/consent` `{end_user_id, agreed}` | catat consent + IP |
| `POST /api/v1/web/{key}/chat` `{end_user_id, message}` | kirim pesan, dapat `replies` |
| `GET /api/v1/web/{key}/messages?end_user_id=&after=` | polling balasan agen manusia |

`end_user_id` dibuat widget sendiri (8–100 karakter `[A-Za-z0-9_-]`). Set `CORS_ORIGINS` ke domain situs klien.

## Eskalasi ke agen manusia

Pemicu dari formulir: permintaan bicara dengan manusia, komplain hukum / emosi sangat negatif, gagal paham N kali berturut-turut, transaksi bernilai besar. Setelah eskalasi bot berhenti membalas.

- `GET /api/v1/conversations?status=escalated` daftar antrean; `HANDOVER_WEBHOOK_URL` dipanggil saat ada eskalasi baru.
- `GET /api/v1/conversations/{id}/messages` baca riwayat.
- `POST /api/v1/conversations/{id}/reply` `{text}` balas lewat kanal asal.
- `POST /api/v1/conversations/{id}/resolve` `{action: "resume_bot" | "close"}`.

## Privasi

- Pesan baru disimpan **setelah** end-user setuju; `TIDAK` tidak menyimpan apa pun. `/stop` mencabut persetujuan dan menutup percakapan.
- `DELETE /api/v1/clients/{id}/end-users/telegram:12345` menghapus percakapan, pesan, dan consent log satu end-user (format `<channel>:<id>`). `DELETE /api/v1/clients/{id}` menghapus klien dan seluruh datanya.
- Token kanal dienkripsi dengan `ENCRYPTION_KEY` (Fernet). Enkripsi at-rest database dan TLS adalah tanggung jawab infrastruktur.

## Batasan saat ini

- Guardrail topik terlarang mencocokkan frasa persis; penegakan semantik bergantung pada System Prompt.
- Tidak ada migrasi Alembic (tabel dibuat otomatis saat start). Embedding RAG disimpan sebagai float32 dan dicari dengan numpy per klien (cukup untuk ribuan potongan); skala besar perlu pgvector.
- Gambar hanya bisa dibaca provider bervisi: Gemini, lalu NVIDIA (`nvidia/nemotron-3.5-super-vl-120b-a12b`; chat, tool calling, dan gambar sudah diuji langsung). Groq tidak dipakai untuk gambar.
- PDF hasil scan (tanpa lapisan teks) belum dibaca.
- Lock per percakapan lintas proses butuh `REDIS_URL`; tanpa Redis jalankan satu proses saja.
- Dashboard agen berupa API; belum ada UI.
- WhatsApp Baileys adalah library tidak resmi. Nomor bisa dibatasi atau diblokir WhatsApp; untuk produksi komersial pertimbangkan Cloud API resmi. Lampiran video/audio/stiker belum diteruskan.
