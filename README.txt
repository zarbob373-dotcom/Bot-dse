BIOMETRIK DSE — RAILWAY FIX (ROOT REPOSITORY)

File di dalam ZIP ini harus diunggah langsung ke ROOT repository GitHub:
- biometrik_dse_bot.py
- biometrik_dse_menu.png
- qris_dse_store.jpg
- requirements.txt
- Procfile
- data/ (database akan dibuat di sini)

Railway:
- Start Command: python biometrik_dse_bot.py
- Procfile: worker: python biometrik_dse_bot.py
- Variables: BOT_TOKEN dan ADMIN_IDS

Perbaikan:
- Tombol pada pesan /start bergambar sekarang mengedit caption foto, bukan memanggil edit_message_text.
- Jika pesan berupa teks, bot tetap mengedit teks seperti biasa.
- Jalur gambar menu dan QRIS cocok dengan file yang berada di root repository.
- Database disimpan di data/biometrik_dse.sqlite3.

PENTING:
- Pertahankan folder data dan gunakan Railway Volume/persistent storage jika database harus tetap ada saat redeploy.
- Jangan unggah BOT_TOKEN ke GitHub.
- QRIS statis dan DANA masih diverifikasi manual oleh admin; belum ada auto-detection pembayaran.
- Prefix nomor hanya perkiraan provider, bukan verifikasi operator.
