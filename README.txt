BIOMETRIK DSE — HASIL ADMIN DENGAN TOMBOL

Alur:
1. Member mengirim list; bot mendeteksi provider dan menghitung estimasi.
2. Member transfer sesuai estimasi dan mengirim bukti.
3. Admin memverifikasi transaksi asli dan menyetujui top up.
4. Bot menambahkan saldo dan memberi tahu member: saldo bertambah dan order sedang diproses.
5. Admin memproses order.
6. Admin klik INPUT HASIL.
7. Bot menampilkan tombol SUKSES/GAGAL untuk setiap nomor; admin cukup klik tombol.
8. Admin klik KIRIM HASIL KE MEMBER.
9. Bot memotong saldo hanya untuk nomor SUKSES.
10. Nomor GAGAL tidak dipotong; bot mengirim daftar nomor gagal dan menyatakan saldo gagal tidak terpotong.
11. Bot mengucapkan terima kasih telah berlangganan BIOMETRIK DSE.

Alasan gagal default: "Tidak berhasil diproses".
Semua nomor harus dipilih SUKSES atau GAGAL sebelum hasil dikirim.
Pemotongan saldo dibuat satu kali per order melalui ledger.
Pertahankan database Railway saat update.
Start Command: python biometrik_dse_bot.py
