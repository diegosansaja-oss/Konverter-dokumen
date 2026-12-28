# Konverter Dokumen

Aplikasi web konversi dokumen 100% client-side: gabung/pisah/atur urutan halaman PDF, gambar ⇄ PDF, kompres dan ubah format gambar, spreadsheet XLSX ⇄ CSV ⇄ JSON, Word ⇄ PowerPoint ⇄ PDF, serta kompres PDF dan PPTX. Semua file diproses lokal di browser pengunjung dan tidak dikirim ke server. Library dimuat dari CDN, jadi koneksi internet diperlukan saat halaman pertama dibuka.

## Isi paket
- `index.html` — seluruh aplikasi dalam satu file.
- `README.md` — panduan ini.

## Deploy gratis

### GitHub Pages
1. Buat repository baru di GitHub (public).
2. Unggah `index.html` ke root repository (Add file → Upload files → Commit changes).
3. Buka Settings → Pages.
4. Pada "Build and deployment", pilih Source: Deploy from a branch, Branch: `main`, folder `/ (root)`, lalu Save.
5. Tunggu 1–2 menit; alamat situs muncul di halaman Settings → Pages, formatnya `https://<username>.github.io/<repo>/`.

### Vercel
1. Masuk ke vercel.com, klik Add New → Project.
2. Impor repository GitHub yang berisi `index.html`, atau seret folder paket ini ke area deploy Vercel.
3. Framework Preset: Other. Build Command dan Output Directory dikosongkan.
4. Klik Deploy. Situs langsung online dengan alamat `*.vercel.app`.

### Cloudflare Pages
1. Masuk ke dash.cloudflare.com → Workers & Pages → Create → Pages → Upload assets.
2. Beri nama proyek, lalu unggah `index.html` (atau ZIP paket ini).
3. Klik Deploy site. Situs online dengan alamat `*.pages.dev`.

## Catatan
- Tidak ada backend, database, atau biaya server.
- PDF berpassword tidak bisa dibuka.
- File sangat besar dibatasi memori browser perangkat pengunjung.
