BIOMETRIK DSE — LIST → TRANSFER → VERIFIKASI ADMIN

Alur:
1. Member mengirim list nomor.
2. Bot mendeteksi prefix provider dan menghitung estimasi.
3. Bot meminta member transfer tepat sesuai estimasi, menampilkan QRIS/DANA,
   dan meminta foto bukti transfer disertai nominal yang ditulis di pesan.
4. Bot meneruskan foto bukti, user ID, dan nominal permintaan ke admin dengan
   tombol CEK & SETUJUI TOP UP / TOLAK TOP UP.
5. Admin memeriksa transaksi masuk asli. Setelah menekan setujui, admin memasukkan
   nominal yang benar-benar diterima dan menekan KONFIRMASI TAMBAH SALDO.
6. Bot menambahkan saldo. Setelah itu baru pesanan terkait diberitahukan ke admin
   dengan tombol persetujuan dan pemrosesan.

PENTING:
- Pesanan tidak dikirim ke antrean proses admin sebelum bukti pembayaran diverifikasi.
- Admin harus mencocokkan nominal, waktu, dan transaksi masuk di aplikasi merchant.
- Screenshot bukti saja tidak membuktikan dana sudah diterima.
- Pertahankan database Railway saat update.
- Start command: python biometrik_dse_bot.py
