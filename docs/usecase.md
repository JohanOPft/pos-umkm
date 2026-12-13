# Use Case (SRS v1.7)

![Use case](gambar/usecase.png)

| ID | Use case | Aktor | Rujukan |
|---|---|---|---|
| UC-01 | Login | Kasir, Pemilik | NFR-01 |
| UC-02 | Buka/tutup kasir | Kasir, Pemilik | FR-KU-04, FR-KU-05 |
| UC-03 | Transaksi penjualan | Kasir, Pemilik | FR-KS-01 s.d. 20 |
| UC-04 | Beri diskon khusus | Pemilik | FR-KS-10 |
| UC-05 | Riwayat dan cetak ulang struk | Kasir, Pemilik | FR-KS-21, 22 |
| UC-06 | Ajukan void | Kasir, Pemilik | FR-KS-23 s.d. 25 |
| UC-07 | Setujui void | Pemilik | FR-KS-23 |
| UC-08 | Catat stok masuk | Pemilik; Kasir jika diizinkan | FR-ST-01, 08 |
| UC-09 | Stok keluar dan penyesuaian | Pemilik | FR-ST-02 s.d. 04 |
| UC-10 | Kelola produk dan kategori | Pemilik | FR-PR-01 s.d. 10 |
| UC-11 | Atur diskon | Pemilik | FR-KS-09 |
| UC-12 | Dashboard dan laporan | Pemilik | FR-LP-01 s.d. 09 |
| UC-13 | Ekspor laporan | Pemilik | FR-EK-01, 02 |
| UC-14 | Catat pemasukan dan pengeluaran | Pemilik | FR-KU-01 s.d. 03 |
| UC-15 | Kelola pengguna dan pengaturan | Pemilik | Bab 2.2 |
| UC-16 | Lihat audit log | Pemilik | NFR-01 |

## Skenario utama (semua mensyaratkan sudah login)

### UC-02 Buka/tutup kasir
- Kondisi awal: saat buka belum ada sesi aktif; saat tutup ada sesi aktif.
- Alur: isi modal awal; saat tutup hitung dan isi uang fisik; sistem menghitung saldo akhir dan selisih.
- Alternatif: selisih tidak nol, sistem menampilkannya.
- Hasil: sesi kasir tercatat.

### UC-03 Transaksi penjualan
- Kondisi awal: produk aktif tersedia.
- Alur: cari/pindai produk; isi jumlah; sistem cek stok dan terapkan diskon; pilih tunai, QRIS, atau gabungan; simpan dan kurangi stok; cetak struk.
- Alternatif: produk tidak ditemukan atau stok kurang (pesan); pembayaran kurang (belum bisa selesai); gagal simpan (semua dibatalkan).
- Hasil: transaksi tersimpan, stok berkurang.

### UC-04 Diskon khusus
- Kondisi awal: keranjang berisi produk.
- Alur: Pemilik isi PIN; isi diskon; total dihitung ulang dan dicatat di audit log.
- Alternatif: PIN salah, diskon tidak diterapkan.

### UC-06 dan UC-07 Void
- Kondisi awal: transaksi selesai dan belum dibatalkan.
- Alur: Kasir pilih transaksi dan isi alasan; Pemilik setujui dengan PIN; tandai void, kembalikan stok lewat movement baru, catat pengguna dan waktu.
- Alternatif: alasan kosong atau PIN salah, void ditolak.
- Hasil: tidak dihitung dalam penjualan bersih.

### UC-08 Stok masuk
- Kondisi awal: produk terdaftar; Kasir sudah diberi izin bila ia yang mencatat.
- Alur: pilih produk; isi jumlah, tanggal, keterangan; sistem hitung HPP rata-rata, tambah stok, catat movement.
- Alternatif: jumlah bukan bilangan bulat positif, minta perbaikan.
- Hasil: stok dan HPP diperbarui.
