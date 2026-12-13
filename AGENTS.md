# Sistem Kasir POS UMKM

## Dokumen acuan (baca sebelum bekerja)
- `docs/srs.md`: acuan utama (v1.7, draf). Jika dokumen lain bertentangan, SRS yang berlaku.
- `docs/usecase.md`, `docs/flowchart.md`, `docs/class-diagram.md`
- `docs/keputusan.md`: keputusan tambahan; butir DIPUTUSKAN melengkapi SRS dan wajib diikuti
- `docs/tugas.md`: urutan pekerjaan

Baca hanya bagian yang terkait dengan tugas, supaya hemat kuota.

## Stack
Python, Django (LTS), MariaDB, Django Templates, Bootstrap, JavaScript, Chart.js,
OpenPyXL, ReportLab atau WeasyPrint. Monolit, tanpa React/Vue.
Produksi: Gunicorn + Nginx di Linux.

## Aturan wajib
- Hanya dua role: Pemilik dan Kasir, hanya satu akun Kasir. Hak akses sesuai SRS 2.2, dicek di backend.
- Password dan PIN Pemilik disimpan sebagai hash.
- Uang memakai Decimal, bukan float. Kuantitas bilangan bulat.
- Transaksi, pembayaran, dan stok disimpan atomik (`transaction.atomic`, `select_for_update`).
- Stok tidak boleh negatif. Setiap perubahan stok dicatat di stock_movements.
- Simpan snapshot harga jual dan HPP di detail transaksi.
- Transaksi dan produk yang sudah dipakai tidak dihapus permanen.
- Cegah transaksi ganda akibat kirim ulang (NFR-03).
- Teks antarmuka berbahasa Indonesia.
- Rahasia disimpan di `.env`, jangan di-commit.

## Cara kerja
1. Kerjakan satu tugas dari `docs/tugas.md`, sebutkan ID FR/AC-nya.
2. Jelaskan rencana singkat sebelum mengubah kode.
3. Tulis tes, jalankan `python manage.py test`, laporkan hasil apa adanya.
4. Jika ada hal yang belum diatur SRS maupun `docs/keputusan.md`, tanyakan dulu.
5. Jangan menambah fitur di luar SRS (lihat Bab 7).
6. Setelah selesai, jelaskan cara mencoba di browser, lalu tandai tugas di `docs/tugas.md`.
