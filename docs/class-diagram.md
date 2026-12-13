# Class diagram (SRS v1.7)

![Class diagram](gambar/class-diagram.png)

| Kelas | Atribut |
|---|---|
| Pengguna | username, passwordHash, pinHash, role (Pemilik/Kasir), bolehStokMasuk |
| SesiKasir | waktuBuka, waktuTutup, modalAwal, uangFisik, selisih |
| Transaksi | nomor, waktu, total, diskonKhusus, kembalian, status (Selesai/Void), alasanVoid, waktuVoid |
| ItemTransaksi | jumlah, hargaJualSnapshot, hppSnapshot, diskon |
| Pembayaran | metode (Tunai/QRIS), nominal |
| Produk | sku, barcode, nama, satuan, hargaBeli, hargaJual, hppRataRata, stok, stokMinimum, aktif |
| Kategori | nama, aktif |
| Diskon | jenis (Nominal/Persen), nilai, cakupan (Produk/Transaksi), aktif |
| PergerakanStok | waktu, jenis, jumlah, stokSebelum, stokSesudah, alasan, referensi |
| RiwayatHarga | waktu, hargaBeli, hargaJual |
| Pemasukan, Pengeluaran | tanggal, kategori, nominal, keterangan |
| LogAktivitas | waktu, aktivitas, objek/perubahan |

## Relasi
- Pengguna 1—0..* SesiKasir, Transaksi, PergerakanStok, Pemasukan, Pengeluaran, LogAktivitas
- SesiKasir 1—0..* Transaksi
- Transaksi 1—1..* ItemTransaksi dan 1—1..* Pembayaran (komposisi)
- Produk 1—0..* ItemTransaksi, PergerakanStok, RiwayatHarga
- Produk 0..1—0..* Diskon
- Kategori 1—0..* Produk
