BIOMETRIK DSE — WORKFLOW ADMIN PEMBAYARAN & HASIL

Upload isi ZIP langsung ke root repository GitHub.
Start Command Railway: python biometrik_dse_bot.py

ALUR TOP UP:
1. Member mengirim foto bukti transfer.
2. Bot meneruskan bukti ke admin dengan tombol CEK & SETUJUI TOP UP / TOLAK.
3. Admin memeriksa transaksi asli, klik setujui, lalu memasukkan nominal yang benar-benar diterima.
4. Admin klik KONFIRMASI TAMBAH SALDO.
5. Bot menambah saldo member dan mengirim pemberitahuan saldo.

ALUR PESANAN:
1. Admin setujui dan proses order.
2. Admin klik INPUT HASIL.
3. Admin mengirim semua nomor dalam format:
   SUKSES 081234567890
   GAGAL 085123456789 | Nomor tidak valid
4. Bot menampilkan ringkasan dan daftar gagal untuk diperiksa admin.
5. Admin klik KIRIM HASIL KE MEMBER.
6. Bot memotong saldo hanya untuk jumlah nomor SUKSES, satu kali saja.
7. Bot mengirim hasil dan ucapan terima kasih ke member.

PENTING:
- Pastikan seluruh nomor order diberi status SUKSES atau GAGAL sebelum hasil dikirim.
- Alasan wajib untuk setiap nomor gagal.
- Top up hanya dikreditkan setelah admin memeriksa transaksi asli; jangan percaya screenshot saja.
- Saldo/ledger menggunakan transaksi database dan referensi unik untuk mencegah kredit/potong ganda.
- Jangan menghapus database lama saat update.
