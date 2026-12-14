# Keputusan tambahan (melengkapi SRS v1.7)
Semua butir disetujui pemilik proyek.

| No | Keputusan | Status |
|---|---|---|
| K-01 | Stok masuk wajib mengisi harga beli per unit; terisi otomatis dengan harga beli terakhir dan bisa diubah. | DIPUTUSKAN |
| K-02 | Saat void, barang kembali ke stok dengan HPP snapshot transaksi, lalu HPP rata-rata dihitung ulang otomatis. | DIPUTUSKAN |
| K-03 | Diskon produk dihitung dulu, lalu diskon transaksi. Satu produk hanya punya satu diskon aktif; diskon transaksi otomatis juga satu yang aktif. | DIPUTUSKAN |
| K-04 | Nilai diskon dibulatkan ke rupiah terdekat (0,5 ke atas). HPP rata-rata disimpan 2 desimal. | DIPUTUSKAN |
| K-05 | Transaksi menyimpan diskon transaksi otomatis di kolom tersendiri (diskonTransaksi), terpisah dari diskonKhusus. | DIPUTUSKAN |
| K-06 | Void hanya boleh selama sesi kasir transaksi tersebut belum ditutup. Uang dikembalikan manual dan metode pengembaliannya dicatat. | DIPUTUSKAN |
| K-07 | Transaksi tidak boleh dibuat tanpa sesi kasir terbuka. | DIPUTUSKAN |
| K-08 | QRIS dikonfirmasi manual: kasir mengecek notifikasi di aplikasi toko, lalu menekan "Sudah diterima". | DIPUTUSKAN |
| K-09 | Tambahkan tabel incomes (pemasukan) dan price_histories (riwayat harga). | DIPUTUSKAN |
| K-10 | Percobaan PIN diskon khusus dibatasi 5 kali salah dalam 15 menit per akun yang sedang login; setelah itu akun dikunci 15 menit. Penjualan tanpa PIN tetap dapat berjalan. | DIPUTUSKAN |
| K-11 | Diskon produk nominal berlaku per unit dan dikalikan kuantitas; potongan per unit tidak boleh melebihi harga jual per unit. | DIPUTUSKAN |
| K-12 | Pemasukan dan pengeluaran manual memiliki metode Tunai atau Non-tunai. Tunai wajib terikat pada sesi kasir yang sedang terbuka dan memengaruhi saldo laci; Non-tunai tidak memengaruhi saldo laci dan tidak terikat pada sesi. | DIPUTUSKAN |
| K-13 | Laporan kas periode menampilkan saldo dan selisih per sesi, disertai total arus kas periode. Saldo awal/akhir dari beberapa sesi tidak dijumlahkan. | DIPUTUSKAN |
| K-14 | Saldo kas sesi = saldo awal + tunai bersih seluruh penjualan (termasuk yang void) − refund tunai + pemasukan tunai manual − pengeluaran tunai manual. Selisih = uang fisik − saldo kas sesi. Refund tunai void adalah sebesar total transaksi. Sesi tertutup tidak dapat diubah. | DIPUTUSKAN |
| K-15 | Laporan laba bersih sederhana mengurangi laba kotor dengan seluruh pengeluaran operasional, tunai maupun non-tunai; pemasukan manual tidak dimasukkan. Diskon transaksi dialokasikan proporsional berdasarkan nilai item setelah diskon produk, lalu diskon khusus berdasarkan sisa nilai item setelah diskon transaksi. Alokasi memakai dua desimal metode largest remainder; sisa sen diberikan menurut pecahan terbesar dengan ikatan diputuskan oleh urutan ID item transaksi, sehingga total alokasi sama persis dengan diskon tersimpan. | DIPUTUSKAN |
