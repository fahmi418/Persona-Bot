# Arah desain: Dashboard Persona AI

Catatan asal: arah ini **diusulkan agen**, bukan ditulis pemilik produk. Koreksi bebas; semua nilai ada di
`engine/dashboard/static/app.css` sebagai token di `:root`.

## Identitas

Alat kerja untuk dua orang: agen CS yang harus tahu **siapa yang butuh manusia sekarang**, dan admin agensi yang
harus tahu **apakah bot sehat**. Bukan etalase. Padat, tenang, mudah dipindai berjam-jam.

Dial: ENERGY 1 / RHYTHM 2 / MOTION 1.
- ENERGY 1: layar kerja, bukan halaman pemasaran.
- RHYTHM 2: tiap layar punya bentuk sesuai tugasnya (antrean, dua panel, formulir bertab, tabel status), tetapi
  rangka, jarak, dan komponen konsisten.
- MOTION 1: hanya transisi hover/fokus. Data live memberi sorotan singkat sekali saat baris baru muncul, tanpa animasi berulang.

## Warna (2 inti + 1 aksen, plus netral)

- Netral hangat seperti kertas (terang) dan arang hangat (gelap). Alasan: dibaca lama, hindari putih dingin yang menyilaukan.
- Inti 1: hijau tua kebiruan (teal) untuk identitas, navigasi aktif, dan "bot sehat/aktif".
- Aksen: jingga bata, **hanya** untuk "butuh perhatian manusia" (eskalasi, error, peringatan). Karena hanya muncul
  saat ada yang harus dilakukan, kehadirannya sendiri adalah sinyal.
- Tidak ada warna per-kanal. Kanal dibedakan lewat label teks.
- Tema terang dan gelap sama-sama dikirim, mengikuti sistem, bisa diganti manual.

## Tipografi

Tumpukan font sistem. Alasan: alat internal, nol permintaan jaringan, nol unduhan font, jalan offline dan di
jaringan klien yang ketat. Angka tabular untuk kolom dan penghitung. Monospace sistem hanya untuk ID dan kunci.

## Motif identitas

**Antrean di atas.** Percakapan yang menunggu manusia selalu mendapat tempat pertama dan paling besar, di Pantau
maupun Percakapan. Tepi kiri berwarna pada baris hanya ada pada baris yang benar-benar menunggu agen (status nyata).

## Aturan isi

- Tidak ada angka, nama, atau pesan karangan. Kosong ditulis kosong, dengan sebab dan langkah berikutnya.
- Tidak ada emoji dan tidak ada tanda pisah panjang di teks UI.
- Bahasa Indonesia, kalimat langsung. Tombol memakai kata kerja spesifik ("Kirim sebagai agen", "Embed ulang").
- Teks dari pengguna akhir selalu dirender sebagai teks, tidak pernah sebagai HTML.
