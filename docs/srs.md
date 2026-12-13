**SOFTWARE REQUIREMENTS SPECIFICATION**

**Sistem Informasi Kasir**

**Point of Sale (POS)**

Kasir/Penjualan • Produk dan Stok • Laporan dan Keuangan

Versi 1.7 (Draf) • 13 Desember 2026

Dokumen ini menjadi acuan analisis, desain, implementasi, dan pengujian
sistem kasir. Seluruh keputusan terbuka pada Bab 10 telah diputuskan;
dokumen tetap berstatus draf dan belum disahkan.

| **Atribut**       | **Keterangan**                                                                           |
|-------------------|------------------------------------------------------------------------------------------|
| **Jenis dokumen** | Software Requirements Specification (SRS)                                                |
| **Versi dokumen** | 1.7 – Draf                                                                               |
| **Tanggal**       | 13 Desember 2026                                                                         |
| **Status**        | Draf untuk validasi kebutuhan                                                            |
| **Platform**      | Aplikasi web                                                                             |
| **Backend**       | Python – Django                                                                          |
| **Database**      | MariaDB                                                                                  |
| **Frontend**      | Django Templates, Bootstrap, JavaScript                                                  |
| **Lingkup**       | Modul A Kasir/Penjualan; Modul B Manajemen Produk dan Stok; Modul C Laporan dan Keuangan |

# Riwayat Revisi

| **Versi** | **Tanggal**      | **Deskripsi perubahan**                                                                                                                                                                                                                                                                      | **Status** |
|-----------|------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|------------|
| **1.0**   | 3 Desember 2026  | Penyusunan awal SRS berdasarkan ruang lingkup tiga modul utama.                                                                                                                                                                                                                              | Draft      |
| **1.1**   | 5 Desember 2026  | Kebutuhan fungsional, aturan bisnis, nonfungsional, kriteria penerimaan, dan keputusan terbuka disajikan dalam tabel ber-ID; status kebutuhan ditambahkan; tidak ada perubahan ruang lingkup.                                                                                                | Draft      |
| **1.2**   | 6 Desember 2026  | Menegaskan bahwa sistem hanya memiliki satu kasir; menyesuaikan peran Kasir, FR-KU-05, OD-07, dan batasan sistem (BT-07).                                                                                                                                                                    | Draft      |
| **1.3**   | 6 Desember 2026  | Menerapkan keputusan OD-02 s.d. OD-06, OD-08, dan OD-09: satu komputer, online, pembayaran tunai dan QRIS (dapat digabung), stok tidak boleh negatif, diskon khusus perlu persetujuan supervisor, tanpa kuantitas pecahan, dan tanpa multi-cabang. Menambah BR-11, NFR-07, BT-08, dan AC-17. | Draft      |
| **1.4**   | 6 Desember 2026  | Menerapkan keputusan OD-07: buka/tutup kasir harian diperlukan (modal awal dan hitung kas). FR-KU-05 menjadi WAJIB; menambah AC-18.                                                                                                                                                          | Draft      |
| **1.5**   | 6 Desember 2026  | Menerapkan keputusan OD-01: HPP dihitung dengan metode rata-rata tertimbang. Menambah FR-ST-08; FR-LP-09 menjadi WAJIB. Bab 10 diubah menjadi Keputusan Desain karena seluruh butir sudah diputuskan.                                                                                        | Draft      |
| **1.6**   | 13 Desember 2026 | Menyesuaikan peran pengguna untuk ritel UMKM: Admin, Supervisor, dan Owner digabung menjadi Pemilik sehingga hanya ada dua role (Pemilik dan Kasir). Diskon khusus dan void disetujui dengan PIN Pemilik. Menambah matriks hak akses, OD-10, dan AC-19.                                      | Draft      |
| **1.7**   | 13 Desember 2026 | Hanya Pemilik yang menentukan diskon. Kasir tidak dapat memasukkan atau mengubah besaran diskon. Mengubah FR-KS-09, FR-KS-10, matriks hak akses, OD-06, dan AC-19; menambah AC-20 dan tabel discounts.                                                                                       | Draft      |

## Petunjuk membaca status persyaratan

| **Status**           | **Arti**                                                                                                |
|----------------------|---------------------------------------------------------------------------------------------------------|
| **WAJIB**            | Kebutuhan inti yang harus dipenuhi pada versi awal (MVP).                                               |
| **OPSIONAL**         | Dapat disediakan atau diaktifkan, tetapi tidak menghalangi penerimaan versi awal.                       |
| **PERLU KONFIRMASI** | Bergantung pada keputusan yang belum final (lihat Bab 10); rancangan akhir menunggu keputusan tersebut. |
| **DIPUTUSKAN**       | Khusus Bab 10: keputusan telah diberikan dan sudah diterapkan pada kebutuhan terkait.                   |

# 1. Pendahuluan

## 1.1 Tujuan

Dokumen ini mendefinisikan kebutuhan fungsional dan nonfungsional Sistem
Informasi Kasir (Point of Sale/POS). Dokumen menjadi pedoman untuk
analisis, perancangan, pengembangan, implementasi, dan pengujian.

## 1.2 Ruang lingkup

Sistem merupakan aplikasi kasir berbasis web untuk mengelola transaksi
penjualan retail, data produk, persediaan, serta laporan penjualan dan
keuangan. Proses penjualan harus terintegrasi dengan pengurangan stok
dan pembaruan data laporan. Sistem difokuskan pada tiga modul utama:
Kasir/Penjualan, Manajemen Produk dan Stok, serta Laporan dan Keuangan.

## 1.3 Tujuan pengembangan

- Mempercepat proses transaksi dan mengurangi kesalahan pencatatan.

- Mempermudah pengelolaan produk dan persediaan.

- Menyediakan histori pergerakan stok yang dapat ditelusuri.

- Menyediakan laporan penjualan, HPP, dan keuntungan.

- Mempermudah pemantauan pemasukan, pengeluaran, dan kas.

- Menyediakan jejak audit untuk aktivitas penting.

## 1.4 Istilah

| **Istilah**        | **Pengertian**                                             |
|--------------------|------------------------------------------------------------|
| **POS**            | Point of Sale; sistem untuk memproses transaksi penjualan. |
| **SKU**            | Stock Keeping Unit; kode identifikasi produk internal.     |
| **Barcode**        | Kode yang dapat dipindai untuk mengidentifikasi produk.    |
| **HPP**            | Harga Pokok Penjualan.                                     |
| **Omzet**          | Nilai penjualan dalam periode tertentu.                    |
| **Laba kotor**     | Penjualan bersih dikurangi HPP.                            |
| **Stock movement** | Catatan setiap perubahan jumlah stok.                      |
| **Void**           | Pembatalan transaksi yang sudah tercatat.                  |
| **Cash flow**      | Arus kas masuk dan keluar.                                 |

# 2. Deskripsi Umum

## 2.1 Arsitektur dan teknologi

Sistem direncanakan menggunakan pendekatan monolithic web application.
Pemilihan library dan versi final ditetapkan pada tahap desain teknis;
versi awal tidak mewajibkan frontend terpisah seperti React atau Vue.

| **Komponen**            | **Teknologi yang direncanakan** |
|-------------------------|---------------------------------|
| **Bahasa backend**      | Python                          |
| **Framework**           | Django                          |
| **Database**            | MariaDB                         |
| **Frontend**            | HTML, CSS, Bootstrap            |
| **Interaksi antarmuka** | JavaScript                      |
| **Template engine**     | Django Templates                |
| **Grafik laporan**      | Chart.js                        |
| **Ekspor PDF**          | WeasyPrint atau ReportLab       |
| **Ekspor Excel**        | OpenPyXL                        |
| **Application server**  | Gunicorn                        |
| **Web server**          | Nginx                           |

## 2.2 Pengguna dan kewenangan

| **Peran**   | **Tanggung jawab utama**                                                                                                                                                                  |
|-------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| **Pemilik** | Mengelola produk, stok, keuangan, pengguna, dan pengaturan; melihat seluruh laporan; menentukan diskon dan menyetujui void. Pemilik dapat merangkap sebagai kasir dengan akunnya sendiri. |
| **Kasir**   | Membuka dan menutup kasir, melakukan transaksi, mencetak struk, dan melihat riwayat penjualan. Sistem hanya memiliki satu akun dengan role Kasir.                                         |

Sistem hanya memiliki dua role, yaitu Pemilik dan Kasir. Hak akses
minimum setiap role adalah sebagai berikut.

| **Fitur**                                        | **Pemilik** | **Kasir**                     |
|--------------------------------------------------|-------------|-------------------------------|
| **Buka/tutup kasir, transaksi, dan cetak struk** | Ya          | Ya                            |
| **Riwayat penjualan dan cetak ulang struk**      | Ya          | Ya                            |
| **Menentukan diskon**                            | Ya          | Tidak                         |
| **Void transaksi**                               | Menyetujui  | Mengajukan; perlu PIN Pemilik |
| **Stok masuk**                                   | Ya          | Hanya jika diizinkan Pemilik  |
| **Stok keluar dan penyesuaian stok**             | Ya          | Tidak                         |
| **Produk, kategori, dan harga**                  | Kelola      | Lihat melalui pencarian       |
| **Dashboard, laporan, keuangan, dan ekspor**     | Ya          | Tidak                         |
| **Pengguna, pengaturan, dan audit log**          | Ya          | Tidak                         |

## 2.3 Modul sistem

| **Modul**                          | **Cakupan**                                                    | **Kebutuhan fungsional**          |
|------------------------------------|----------------------------------------------------------------|-----------------------------------|
| **Modul A – Kasir/Penjualan**      | Transaksi, pembayaran, struk, riwayat, dan pembatalan.         | Bab 3.1 (FR-KS)                   |
| **Modul B – Produk dan Stok**      | Produk, kategori, harga, serta persediaan dan pergerakan stok. | Bab 3.2–3.3 (FR-PR, FR-ST)        |
| **Modul C – Laporan dan Keuangan** | Dashboard, laporan, pemasukan/pengeluaran, kas, dan ekspor.    | Bab 3.4–3.6 (FR-LP, FR-KU, FR-EK) |

# 3. Kebutuhan Fungsional

ID FR dikelompokkan berdasarkan modul agar rujukan tidak tertukar.
Status setiap kebutuhan dijelaskan pada bagian Petunjuk membaca status
persyaratan.

## 3.1 Modul A – Kasir dan penjualan

| **ID**       | **Pernyataan kebutuhan**                                                                                                                                                                                                                                               | **Status** |
|--------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|------------|
| **FR-KS-01** | Sistem menyediakan pencarian produk berdasarkan nama, SKU, atau barcode.                                                                                                                                                                                               | WAJIB      |
| **FR-KS-02** | Hasil pencarian menampilkan nama, SKU/barcode, harga jual, stok tersedia, dan kategori.                                                                                                                                                                                | WAJIB      |
| **FR-KS-03** | Sistem mendukung barcode scanner yang berfungsi sebagai input keyboard, baik untuk barcode pabrikan maupun barcode internal; hasil pemindaian dicocokkan dengan produk di database.                                                                                    | WAJIB      |
| **FR-KS-04** | Jika barcode tidak ditemukan, sistem menampilkan pemberitahuan yang jelas.                                                                                                                                                                                             | WAJIB      |
| **FR-KS-05** | Sistem menyediakan keranjang belanja untuk menambah produk, mengubah kuantitas, dan menghapus item; subtotal, diskon, dan total dihitung otomatis.                                                                                                                     | WAJIB      |
| **FR-KS-06** | Kuantitas produk pada keranjang berupa bilangan bulat (tidak mendukung pecahan), tidak boleh nol atau negatif, dan subtotal diperbarui otomatis saat kuantitas berubah.                                                                                                | WAJIB      |
| **FR-KS-07** | Kuantitas tidak boleh melebihi stok tersedia; stok tidak boleh bernilai negatif.                                                                                                                                                                                       | WAJIB      |
| **FR-KS-08** | Sistem menangani perubahan stok akibat transaksi yang berlangsung bersamaan.                                                                                                                                                                                           | WAJIB      |
| **FR-KS-09** | Hanya Pemilik yang menentukan diskon. Pemilik menetapkan diskon nominal atau persentase untuk produk atau transaksi di pengaturan; sistem menerapkannya otomatis saat transaksi dan menampilkan rinciannya. Kasir tidak dapat memasukkan atau mengubah besaran diskon. | WAJIB      |
| **FR-KS-10** | Diskon khusus di luar pengaturan hanya dapat dimasukkan oleh Pemilik, menggunakan akun Pemilik atau PIN Pemilik di komputer kasir; pemberinya dicatat dalam audit log.                                                                                                 | WAJIB      |
| **FR-KS-11** | Sistem mendukung metode pembayaran tunai dan QRIS, serta mencatat metode dan nominal pembayaran.                                                                                                                                                                       | WAJIB      |
| **FR-KS-12** | Sistem menghitung uang kembalian untuk pembayaran tunai dan menolak pembayaran yang kurang.                                                                                                                                                                            | WAJIB      |
| **FR-KS-13** | Sistem mendukung pembayaran campuran tunai dan QRIS dalam satu transaksi.                                                                                                                                                                                              | WAJIB      |
| **FR-KS-14** | Ketika transaksi berhasil, sistem menyimpan transaksi, detail produk, pembayaran, serta snapshot harga jual dan HPP, mengurangi stok, dan mencatat pergerakan stok.                                                                                                    | WAJIB      |
| **FR-KS-15** | Setiap transaksi memiliki nomor transaksi yang unik.                                                                                                                                                                                                                   | WAJIB      |
| **FR-KS-16** | Penyimpanan transaksi, pembayaran, dan pengurangan stok bersifat atomik; jika proses gagal, seluruh perubahan terkait dibatalkan.                                                                                                                                      | WAJIB      |
| **FR-KS-17** | Struk transaksi dapat dicetak dan memuat identitas toko, nomor transaksi, tanggal/waktu, dan kasir.                                                                                                                                                                    | WAJIB      |
| **FR-KS-18** | Struk memuat nama produk, kuantitas, harga satuan, diskon, dan total.                                                                                                                                                                                                  | WAJIB      |
| **FR-KS-19** | Struk memuat metode pembayaran, uang diterima, dan kembalian.                                                                                                                                                                                                          | WAJIB      |
| **FR-KS-20** | Struk mendukung format printer thermal 58 mm dan 80 mm sejauh kompatibel.                                                                                                                                                                                              | WAJIB      |
| **FR-KS-21** | Sistem menyimpan riwayat transaksi dan menyediakan pencarian berdasarkan nomor transaksi serta filter tanggal dan kasir.                                                                                                                                               | WAJIB      |
| **FR-KS-22** | Pengguna dapat melihat detail transaksi dan mencetak ulang struk.                                                                                                                                                                                                      | WAJIB      |
| **FR-KS-23** | Sistem menyediakan pembatalan (void) transaksi dengan persetujuan Pemilik (PIN Pemilik); transaksi yang sudah selesai tidak dihapus permanen.                                                                                                                          | WAJIB      |
| **FR-KS-24** | Alasan pembatalan wajib dicatat bersama pengguna dan waktu pembatalan.                                                                                                                                                                                                 | WAJIB      |
| **FR-KS-25** | Stok dikembalikan melalui pergerakan stok baru, dan laporan mengecualikan transaksi yang dibatalkan dari penjualan bersih.                                                                                                                                             | WAJIB      |

## 3.2 Modul B – Produk, kategori, dan harga

| **ID**       | **Pernyataan kebutuhan**                                                                                                                     | **Status**   |
|--------------|----------------------------------------------------------------------------------------------------------------------------------------------|--------------|
| **FR-PR-01** | Sistem menyediakan fungsi tambah, lihat, edit, arsip, dan aktifkan kembali produk.                                                           | WAJIB        |
| **FR-PR-02** | Data produk memuat ID, SKU, barcode, nama, kategori, satuan, harga beli, harga jual, stok, stok minimum, dan status (aktif atau diarsipkan). | WAJIB        |
| **FR-PR-03** | Sistem menyediakan tambah, edit, lihat, dan arsip kategori; satu kategori dapat memiliki banyak produk.                                      | WAJIB        |
| **FR-PR-04** | SKU harus unik, dan barcode harus unik jika diisi.                                                                                           | WAJIB        |
| **FR-PR-05** | Sistem mendukung barcode pabrikan dan barcode internal toko; barcode dapat dimasukkan manual atau melalui scanner.                           | WAJIB        |
| **FR-PR-06** | Barcode internal dapat dihasilkan oleh sistem dan hanya untuk identifikasi internal, bukan registrasi GS1.                                   | WAJIB        |
| **FR-PR-07** | Sistem dapat mencetak label barcode.                                                                                                         | **OPSIONAL** |
| **FR-PR-08** | Sistem menyimpan harga beli dan harga jual; harga tidak boleh negatif.                                                                       | WAJIB        |
| **FR-PR-09** | Perubahan harga produk dapat ditelusuri.                                                                                                     | WAJIB        |
| **FR-PR-10** | Perubahan harga produk tidak mengubah transaksi historis; HPP transaksi menggunakan nilai pada saat penjualan.                               | WAJIB        |

**Atribut data produk**

| **Field produk** | **Keterangan**                                                         |
|------------------|------------------------------------------------------------------------|
| **ID**           | Identitas unik produk.                                                 |
| **SKU**          | Kode produk internal dan unik.                                         |
| **Barcode**      | Kode pemindaian produk; unik jika diisi.                               |
| **Nama**         | Nama produk.                                                           |
| **Kategori**     | Kategori produk.                                                       |
| **Satuan**       | Unit penjualan produk (misalnya pcs); kuantitas berupa bilangan bulat. |
| **Harga beli**   | Biaya perolehan produk.                                                |
| **Harga jual**   | Harga yang ditawarkan ke pelanggan.                                    |
| **Stok**         | Jumlah persediaan saat ini.                                            |
| **Stok minimum** | Ambang peringatan stok.                                                |
| **Status**       | Aktif atau diarsipkan.                                                 |

## 3.3 Modul B – Stok dan persediaan

| **ID**       | **Pernyataan kebutuhan**                                                                                                                                                                                         | **Status** |
|--------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|------------|
| **FR-ST-01** | Sistem mencatat penambahan stok (stok masuk) dengan produk, jumlah, tanggal, keterangan, dan pengguna; stok bertambah setelah pencatatan berhasil. Kasir hanya dapat mencatat stok masuk jika diizinkan Pemilik. | WAJIB      |
| **FR-ST-02** | Sistem mencatat stok keluar selain penjualan, seperti barang rusak, hilang, kedaluwarsa, atau penggunaan internal; alasan wajib dicatat.                                                                         | WAJIB      |
| **FR-ST-03** | Sistem memungkinkan Pemilik menyesuaikan stok berdasarkan pemeriksaan fisik dengan mencatat stok sistem, stok aktual, selisih, dan alasan penyesuaian.                                                           | WAJIB      |
| **FR-ST-04** | Sistem mencatat pengguna serta waktu setiap penyesuaian stok.                                                                                                                                                    | WAJIB      |
| **FR-ST-05** | Sistem mendeteksi produk dengan stok sama dengan atau di bawah batas minimum dan menampilkan stok saat ini, batas minimum, serta status.                                                                         | WAJIB      |
| **FR-ST-06** | Sistem menyimpan seluruh perubahan stok, termasuk stok awal, masuk, keluar, penjualan, pembatalan, dan penyesuaian.                                                                                              | WAJIB      |
| **FR-ST-07** | Setiap catatan pergerakan stok memuat tanggal/waktu, produk, jenis pergerakan, jumlah, stok sebelum/sesudah, referensi transaksi, dan pengguna.                                                                  | WAJIB      |
| **FR-ST-08** | Sistem menghitung HPP produk dengan metode rata-rata tertimbang: setiap stok masuk memperbarui HPP rata-rata = (nilai stok lama + nilai stok masuk) ÷ (jumlah stok lama + jumlah stok masuk).                    | WAJIB      |

## 3.4 Modul C – Dashboard dan laporan penjualan

| **ID**       | **Pernyataan kebutuhan**                                                                                                                                                                                         | **Status**   |
|--------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|--------------|
| **FR-LP-01** | Dashboard menampilkan omzet hari ini, jumlah transaksi, jumlah produk terjual, estimasi laba kotor, pengeluaran, produk terlaris, dan stok menipis.                                                              | WAJIB        |
| **FR-LP-02** | Sistem menyediakan laporan penjualan harian, mingguan, bulanan, dan rentang tanggal tertentu.                                                                                                                    | WAJIB        |
| **FR-LP-03** | Laporan penjualan menampilkan nomor transaksi, tanggal, kasir, total, diskon, metode pembayaran, dan status.                                                                                                     | WAJIB        |
| **FR-LP-04** | Transaksi yang dibatalkan ditandai dan tidak dihitung sebagai penjualan bersih.                                                                                                                                  | WAJIB        |
| **FR-LP-05** | Laporan keuntungan menghitung laba dari HPP yang tersimpan pada detail transaksi: laba kotor = penjualan bersih − HPP; laba bersih sederhana = laba kotor − pengeluaran operasional; dapat difilter per periode. | WAJIB        |
| **FR-LP-06** | Biaya lain dan penyesuaian diperhitungkan jika cakupan akuntansi diperluas.                                                                                                                                      | **OPSIONAL** |
| **FR-LP-07** | Laporan produk terlaris menyajikan jumlah terjual, total omzet produk, total HPP, dan kontribusi laba kotor.                                                                                                     | WAJIB        |
| **FR-LP-08** | Laporan stok menampilkan daftar produk, stok saat ini, stok minimum, produk stok rendah, dan histori masuk/keluar.                                                                                               | WAJIB        |
| **FR-LP-09** | Laporan stok menampilkan nilai persediaan berdasarkan metode rata-rata tertimbang.                                                                                                                               | WAJIB        |

## 3.5 Modul C – Pemasukan, pengeluaran, dan kas

| **ID**       | **Pernyataan kebutuhan**                                                                                                                                                                                | **Status** |
|--------------|---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|------------|
| **FR-KU-01** | Sistem menyediakan pencatatan pemasukan, yang dapat mencakup penerimaan penjualan dan pemasukan lain.                                                                                                   | WAJIB      |
| **FR-KU-02** | Sistem menyediakan pencatatan pengeluaran, yang dapat mencakup listrik, transportasi, operasional, dan lainnya.                                                                                         | WAJIB      |
| **FR-KU-03** | Setiap catatan pemasukan/pengeluaran memuat tanggal, jenis, kategori, nominal, keterangan, dan pengguna.                                                                                                | WAJIB      |
| **FR-KU-04** | Laporan kas menampilkan saldo awal, pemasukan tunai, pengeluaran tunai, saldo akhir, uang fisik hasil hitung, dan selisih kas.                                                                          | WAJIB      |
| **FR-KU-05** | Sistem menyediakan pencatatan buka dan tutup kasir harian: modal awal dicatat saat buka, dan uang fisik dihitung saat tutup; pergantian shift antar-kasir tidak diperlukan karena hanya ada satu kasir. | WAJIB      |

## 3.6 Modul C – Ekspor laporan

| **ID**       | **Pernyataan kebutuhan**                                                                                                     | **Status** |
|--------------|------------------------------------------------------------------------------------------------------------------------------|------------|
| **FR-EK-01** | Sistem dapat mengekspor laporan ke PDF yang memuat identitas toko, judul, periode, tabel data, total, dan tanggal pembuatan. | WAJIB      |
| **FR-EK-02** | Sistem dapat mengekspor laporan ke format .xlsx; data ekspor mengikuti filter laporan yang sedang digunakan.                 | WAJIB      |

# 4. Aturan Bisnis

Aturan bisnis berlaku lintas modul dan menjadi dasar pengujian
integritas data.

| **ID**    | **Ketentuan**                                                                                                                        | **Status** |
|-----------|--------------------------------------------------------------------------------------------------------------------------------------|------------|
| **BR-01** | Nomor transaksi: setiap transaksi berhasil harus memiliki nomor transaksi unik.                                                      | WAJIB      |
| **BR-02** | Waktu pengurangan stok: stok berkurang ketika transaksi berhasil diselesaikan, bukan saat produk dimasukkan ke keranjang.            | WAJIB      |
| **BR-03** | Pembayaran: transaksi hanya dapat diselesaikan jika pembayaran memenuhi total tagihan.                                               | WAJIB      |
| **BR-04** | Pembatalan: wajib memiliki alasan dan histori; pengembalian stok dicatat sebagai movement baru.                                      | WAJIB      |
| **BR-05** | Snapshot harga: harga jual dan HPP pada transaksi disimpan sebagai snapshot agar histori tidak berubah saat harga produk diperbarui. | WAJIB      |
| **BR-06** | Perhitungan keuntungan: laba menggunakan HPP yang tersimpan pada saat transaksi, bukan harga beli produk saat ini.                   | WAJIB      |
| **BR-07** | Audit stok: setiap perubahan stok harus menghasilkan catatan stock_movements.                                                        | WAJIB      |
| **BR-08** | Pengarsipan produk: produk yang telah digunakan dalam transaksi tidak boleh dihapus permanen.                                        | WAJIB      |
| **BR-09** | Laporan: transaksi dibatalkan tidak dihitung dalam penjualan bersih dan laporan harus menghindari penghitungan ganda.                | WAJIB      |
| **BR-10** | Konsistensi: penyimpanan transaksi, pembayaran, dan pengurangan stok harus dilakukan secara atomik.                                  | WAJIB      |
| **BR-11** | Stok tidak boleh bernilai negatif; penjualan yang melebihi stok tersedia ditolak.                                                    | WAJIB      |

# 5. Kebutuhan Nonfungsional

| **ID**     | **Aspek**            | **Kriteria kebutuhan**                                                                                                                                                                                                      |
|------------|----------------------|-----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| **NFR-01** | Keamanan             | Password dan PIN Pemilik disimpan dalam bentuk hash; pengguna harus melalui autentikasi; hak akses diterapkan berdasarkan role Pemilik dan Kasir; validasi dilakukan di backend; aktivitas penting dicatat dalam audit log. |
| **NFR-02** | Performa             | Pencarian produk dan proses transaksi harus responsif pada satu komputer kasir; query database dioptimalkan.                                                                                                                |
| **NFR-03** | Integritas data      | Transaksi atomik, nomor transaksi unik, stok konsisten, dan perubahan stok dapat ditelusuri; sistem mencegah duplikasi akibat pengiriman permintaan berulang.                                                               |
| **NFR-04** | Kemudahan penggunaan | Antarmuka sederhana, konsisten, responsif, dengan navigasi jelas, validasi form, dan pesan kesalahan yang dapat dipahami.                                                                                                   |
| **NFR-05** | Backup dan pemulihan | Sistem mendukung backup database, pemulihan dari backup, dan dokumentasi prosedur backup/restore.                                                                                                                           |
| **NFR-06** | Kompatibilitas       | Sistem digunakan pada satu komputer kasir; mendukung browser modern, barcode scanner USB yang berperilaku seperti keyboard, dan printer thermal melalui mekanisme pencetakan yang kompatibel.                               |
| **NFR-07** | Konektivitas         | Sistem digunakan secara online dan memerlukan koneksi internet; mode offline dan sinkronisasi data tidak termasuk ruang lingkup.                                                                                            |

# 6. Rancangan Database Awal

Tabel berikut merupakan daftar awal. Struktur kolom, tipe data, indeks,
constraint, dan relasi final ditetapkan pada dokumen Database Design dan
ERD.

| **Nama tabel**          | **Fungsi**                              |
|-------------------------|-----------------------------------------|
| **users**               | Data pengguna.                          |
| **roles / permissions** | Role (Pemilik dan Kasir) dan hak akses. |
| **products**            | Data produk dan harga.                  |
| **categories**          | Kategori produk.                        |
| **discounts**           | Aturan diskon yang ditetapkan Pemilik.  |
| **stock_movements**     | Riwayat perubahan stok.                 |
| **transactions**        | Header transaksi penjualan.             |
| **transaction_items**   | Detail produk per transaksi.            |
| **payments**            | Pembayaran transaksi.                   |
| **expenses**            | Pengeluaran operasional.                |
| **cash_sessions**       | Sesi buka/tutup kasir.                  |
| **activity_logs**       | Audit aktivitas pengguna.               |

## 6.1 Relasi utama

| **ID**     | **Relasi**                                                          |
|------------|---------------------------------------------------------------------|
| **REL-01** | Satu kategori dapat memiliki banyak produk.                         |
| **REL-02** | Satu transaksi memiliki banyak transaction_items.                   |
| **REL-03** | Satu transaksi dapat memiliki satu atau beberapa pembayaran.        |
| **REL-04** | Satu produk memiliki banyak stock_movements.                        |
| **REL-05** | Satu pengguna dapat membuat banyak transaksi dan catatan aktivitas. |

# 7. Batasan Sistem

Pada versi awal (MVP), sistem difokuskan pada tiga modul utama. Fitur
berikut belum termasuk ruang lingkup wajib dan dapat dipertimbangkan
pada versi berikutnya.

| **ID**    | **Di luar ruang lingkup versi awal**                                      |
|-----------|---------------------------------------------------------------------------|
| **BT-01** | Manajemen supplier lengkap dan purchase order.                            |
| **BT-02** | Manajemen pelanggan/member dan program loyalitas.                         |
| **BT-03** | Multi-cabang dan sinkronisasi cloud.                                      |
| **BT-04** | Integrasi akuntansi penuh.                                                |
| **BT-05** | Integrasi langsung payment gateway.                                       |
| **BT-06** | Aplikasi Android native.                                                  |
| **BT-07** | Pengelolaan lebih dari satu kasir, termasuk pergantian shift antar-kasir. |
| **BT-08** | Mode offline dan sinkronisasi data.                                       |

# 8. Kriteria Penerimaan Sistem

Sistem dinyatakan memenuhi kebutuhan awal apabila seluruh kriteria
berikut telah diuji dan diterima.

| **ID**    | **Kriteria penerimaan**                                                                                         | **Terkait**                |
|-----------|-----------------------------------------------------------------------------------------------------------------|----------------------------|
| **AC-01** | Pemilik dapat menambah, mengedit, dan mengarsipkan produk.                                                      | FR-PR-01                   |
| **AC-02** | Sistem dapat mencari produk menggunakan barcode.                                                                | FR-KS-03                   |
| **AC-03** | Kasir dapat menambahkan produk ke keranjang.                                                                    | FR-KS-05                   |
| **AC-04** | Sistem menghitung subtotal, diskon, dan total dengan benar.                                                     | FR-KS-05, FR-KS-09         |
| **AC-05** | Sistem dapat memproses pembayaran dan menghitung kembalian.                                                     | FR-KS-11, FR-KS-12         |
| **AC-06** | Sistem dapat mencetak atau menampilkan struk.                                                                   | FR-KS-17 s.d. FR-KS-19     |
| **AC-07** | Stok berkurang setelah transaksi berhasil.                                                                      | FR-KS-14                   |
| **AC-08** | Pembatalan transaksi mengembalikan stok dan tercatat.                                                           | FR-KS-23 s.d. FR-KS-25     |
| **AC-09** | Seluruh perubahan stok tercatat pada histori.                                                                   | FR-ST-06, FR-ST-07         |
| **AC-10** | Dashboard menampilkan ringkasan penjualan.                                                                      | FR-LP-01                   |
| **AC-11** | Laporan penjualan dapat difilter berdasarkan periode.                                                           | FR-LP-02                   |
| **AC-12** | Laporan keuntungan menggunakan HPP yang benar.                                                                  | FR-LP-05                   |
| **AC-13** | Pengeluaran dapat dicatat dan ditampilkan.                                                                      | FR-KU-02, FR-KU-03         |
| **AC-14** | Laporan dapat diekspor ke PDF dan Excel.                                                                        | FR-EK-01, FR-EK-02         |
| **AC-15** | Hak akses Pemilik dan Kasir berjalan sesuai matriks pada Bab 2.2.                                               | NFR-01                     |
| **AC-16** | Data tetap konsisten ketika terjadi kegagalan proses atau transaksi bersamaan.                                  | FR-KS-08, FR-KS-16, NFR-03 |
| **AC-17** | Sistem menolak penjualan yang membuat stok menjadi negatif.                                                     | FR-KS-07, BR-11            |
| **AC-18** | Kasir dapat mencatat modal awal saat buka dan menghitung uang fisik saat tutup; sistem menampilkan selisih kas. | FR-KU-04, FR-KU-05         |
| **AC-19** | Diskon khusus dan void tidak dapat diproses tanpa akun atau PIN Pemilik yang benar.                             | FR-KS-10, FR-KS-23         |
| **AC-20** | Diskon yang ditetapkan Pemilik diterapkan otomatis, dan Kasir tidak dapat mengubah besarannya.                  | FR-KS-09                   |

# 9. Tahapan Pengembangan

| **Fase** | **Nama**                   | **Ruang lingkup pekerjaan**                                                  | **Hasil yang diharapkan**                 |
|----------|----------------------------|------------------------------------------------------------------------------|-------------------------------------------|
| **1**    | Fondasi                    | Setup Django/MariaDB, autentikasi, role, permission, struktur database.      | Kerangka aplikasi dan akses pengguna.     |
| **2**    | Produk                     | CRUD produk, kategori, SKU, barcode, harga.                                  | Modul produk siap digunakan.              |
| **3**    | Stok                       | Stok masuk/keluar, penyesuaian, histori, peringatan minimum.                 | Persediaan dapat dikelola dan ditelusuri. |
| **4**    | Kasir                      | Pencarian, barcode, keranjang, diskon, pembayaran, struk, histori, void.     | Alur transaksi end-to-end.                |
| **5**    | Laporan                    | Dashboard, penjualan, keuntungan, stok, pemasukan/pengeluaran, kas, ekspor.  | Laporan operasional dan keuangan.         |
| **6**    | Pengujian dan implementasi | Uji fungsional, integritas, keamanan, perangkat, backup/restore, deployment. | Aplikasi siap digunakan.                  |

# 10. Keputusan Desain

Seluruh butir berikut telah diputuskan dan diterapkan pada kebutuhan
terkait. Keputusan baru yang muncul ditambahkan sebagai butir OD
berikutnya dengan status PERLU KONFIRMASI.

| **ID**    | **Keputusan**         | **Hasil / pertanyaan**                                                                                                                       | **Terkait**                            | **Status**     |
|-----------|-----------------------|----------------------------------------------------------------------------------------------------------------------------------------------|----------------------------------------|----------------|
| **OD-01** | Metode HPP            | Menggunakan metode rata-rata tertimbang (Average Cost); FIFO tidak digunakan.                                                                | FR-ST-08, FR-KS-14, FR-LP-05, FR-LP-09 | **DIPUTUSKAN** |
| **OD-02** | Lingkungan penggunaan | Sistem digunakan pada satu komputer.                                                                                                         | NFR-06                                 | **DIPUTUSKAN** |
| **OD-03** | Konektivitas          | Sistem digunakan secara online; mode offline dan sinkronisasi tidak diperlukan.                                                              | NFR-07, BT-08                          | **DIPUTUSKAN** |
| **OD-04** | Pembayaran            | Metode pembayaran tunai dan QRIS, dapat digabung dalam satu transaksi.                                                                       | FR-KS-11, FR-KS-13                     | **DIPUTUSKAN** |
| **OD-05** | Stok negatif          | Stok tidak boleh negatif.                                                                                                                    | FR-KS-07, BR-11, AC-17                 | **DIPUTUSKAN** |
| **OD-06** | Penentuan diskon      | Hanya Pemilik yang menentukan diskon. Diskon di luar pengaturan dimasukkan oleh Pemilik.                                                     | FR-KS-09, FR-KS-10, AC-19, AC-20       | **DIPUTUSKAN** |
| **OD-07** | Buka/tutup kasir      | Diperlukan: modal awal dicatat saat buka dan uang fisik dihitung saat tutup. Shift antar-kasir tidak diperlukan karena hanya ada satu kasir. | FR-KU-04, FR-KU-05, AC-18              | **DIPUTUSKAN** |
| **OD-08** | Satuan pecahan        | Tidak didukung; kuantitas berupa bilangan bulat.                                                                                             | FR-KS-06, FR-PR-02                     | **DIPUTUSKAN** |
| **OD-09** | Ekspansi              | Tidak perlu disiapkan untuk multi-cabang.                                                                                                    | BT-03                                  | **DIPUTUSKAN** |
| **OD-10** | Peran pengguna        | Dua role: Pemilik dan Kasir. Persetujuan diberikan dengan PIN Pemilik.                                                                       | Bab 2.2, FR-KS-10, FR-KS-23, AC-19     | **DIPUTUSKAN** |

# 11. Penutup

Dokumen SRS ini menjadi dasar pengembangan Sistem Informasi Kasir (POS)
versi awal. Pengembangan diprioritaskan pada kecepatan transaksi,
ketepatan persediaan, dan keakuratan laporan keuangan.

Setiap modul harus terintegrasi dengan database yang konsisten, aman,
dapat diaudit, dan dapat dikembangkan lebih lanjut. Setiap transaksi
penjualan harus tercatat dengan benar, perubahan stok dapat ditelusuri,
dan laporan harus dihasilkan dari data yang valid.

> **Catatan status: Dokumen ini merupakan draf SRS versi 1.7. Seluruh
> butir Bab 10 telah diputuskan; dokumen perlu divalidasi oleh pemangku
> kepentingan sebelum ERD final dan pengembangan dimulai.**
