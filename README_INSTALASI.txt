BIOMETRIK DSE - build dengan pencatatan management keuangan

FILE:
- bot.py: source bot
- requirements.txt: dependensi Python

ENVIRONMENT VARIABLES WAJIB:
- BOT_TOKEN = token bot Telegram
- ADMIN_IDS = Telegram user ID admin utama (angka; jika lebih dari satu pisahkan koma)
  Alternatif nama variabel yang juga dibaca: ID_ADMIN

OPSIONAL:
- BOT_USERNAME = username bot tanpa @ (default BioRegDSEBot)
- PROMO_GROUP_ID = ID grup promo

PERINTAH ADMIN:
- /keuangan atau /keuangan all : seluruh pemasukan
- /keuangan today : pemasukan hari ini (WIB)
- /keuangan month : pemasukan bulan ini (WIB)
- /catatmasuk 100000 keterangan : catat pemasukan lain yang benar-benar sudah diterima

PENCATATAN OTOMATIS:
- Top up member masuk ke buku kas hanya setelah admin menyetujui nominal.
- Pelunasan order masuk setelah admin menekan TANDAI LUNAS.
- Saldo member dipisahkan dari buku kas.
- Tidak ada menu atau pencatatan uang keluar.
- Transaksi memakai referensi unik untuk mencegah pencatatan ganda.

DOKUMEN LIST MEMBER:
Mendukung XLSX (semua sheet), XLS, CSV, TXT, DOCX, dan PDF berbasis teks.
PDF hasil scan gambar tanpa teks belum didukung OCR.

PENTING UNTUK RAILWAY:
Pasang persistent volume dan arahkan penyimpanan agar file biometrik_dse.sqlite3 tetap berada pada volume tersebut. Tanpa persistent volume, database dapat hilang saat deployment/redeploy. Jangan hapus atau mengganti database lama.

JALANKAN:
python bot.py
