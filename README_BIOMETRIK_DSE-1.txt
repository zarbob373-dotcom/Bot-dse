BIOMETRIK DSE — PAKET BOT + DESAIN + TOP UP

Isi paket:
- biometrik_dse_bot.py : kode bot Telegram
- biometrik_dse_menu.png : poster menu /start
- qris_dse_store.jpg : gambar QRIS yang diberikan pemilik
- README_BIOMETRIK_DSE.txt : petunjuk instalasi

Cara pasang:
1. Letakkan semua file dalam satu folder.
2. Install: pip install "python-telegram-bot>=21,<22"
3. Atur BOT_TOKEN dan ADMIN_IDS.
4. Jalankan: python biometrik_dse_bot.py

Alur top up:
- Member memasukkan nominal.
- Bot mengirim gambar QRIS dan nomor DANA 089673476666.
- Member mengirim foto bukti.
- Admin memeriksa pembayaran di aplikasi penyelenggara, lalu menyetujui dengan /topup_ok ID.
- Saldo bertambah setelah persetujuan admin.

PENTING:
- QRIS pada gambar adalah QR statis; member harus memasukkan nominal yang tepat.
- Tidak ada deteksi pembayaran otomatis dari QRIS atau DANA pada paket ini.
- Jangan setujui pembayaran hanya berdasarkan screenshot; periksa transaksi masuk di aplikasi/merchant.
- Bot tidak terhubung ke API operator dan tidak melakukan registrasi biometrik.
