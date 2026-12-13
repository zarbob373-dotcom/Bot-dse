# BOT LIST DSE v59 - TEKS MENU / PIN DI GRUP KEBAL AUTO-HAPUS: pesan yang berisi kata menu (MENU, HARGA, JAM KERJA, CARA LIST, SILAHKAN KIRIM LIST, dst) TIDAK diproses & TIDAK dihapus. Sebelumnya teks menu berisi angka (harga 4500, contoh 0857******* 6479, jam 08:00) kebaca sebagai list yang ditolak semua -> auto-hapus -> pesan pin langsung hilang. Huruf fancy (𝒞𝒜ℛ𝒜, ℋ𝒜ℛ𝒢𝒜, 𝟰𝟱𝟬𝟬) dinormalisasi NFKD jadi ASCII dulu baru dicek. FIX CRASH GRUP (v58): menu/QRIS dikirim sebagai pesan mandiri. Menu grup tombol INLINE (v57). Respon instan (v56). Alur v53 tetap: provider diklik -> SILAHKAN KIRIM LIST ANDA, habis kirim list -> langsung CEK PEMBAYARAN, lalu langsung PEMBAYARAN. Bukti transfer TIDAK dihapus (diedit caption LUNAS/DITOLAK). TRI DILAYANI 0895-0899, harga sama kayak ISAT Rp4.500. SEMUA MENU HAPUS + KIRIM BARU: tiap klik menu, pesan menu sebelumnya DIHAPUS, baru kirim pesan menu baru (bukan edit di tempat). GANTIAN PENUH: PEMBAYARAN hapus pesan menu, MENU/CEK/RIWAYAT hapus foto QRIS, jadi cuma 1 pesan bot yang tampil. HARGA TERBARU: ISAT 4500, XL/AXIS 5000, SMARTFREN 4500 (SMARTFREN dilayani lagi).: klik menu cukup 1x edit (bukan 40x edit, Telegram tidak nolak flood), kirim baru ngembaliin pesan yang benar (bukan pesan yang sudah dihapus), kunci per chat biar tap cepat tidak balapan kirim pesan baru. TEKS SINGKAT TANPA PENGULANGAN.: tiap info disebut 1x, kata "bot" dihapus dari teks anggota, kalimat dipangkas.: tiap klik tombol menu, teks lama di pesan yang sama dihalus (di-edit bertahap) jadi teks menu baru, bukan numpuk pesan baru. Foto QRIS lama dihapus dulu baru kirim foto baru. Konfirmasi list / DITOLAK / SUKSES tetap kirim pesan baru (tidak ketimpa menu). PENGERJAAN SUKSES khusus admin: tombolnya hanya muncul di chat pribadi admin, anggota tidak melihat tombolnya; cek admin diperketat (chat pribadi hanya ADMIN_ID). Tombol MENU permanen di bawah (keyboard): tap MENU langsung muncul menu, tanpa ketik /menu. RIWAYAT LIST diatur per tanggal: HARI INI, KEMARIN, lalu tanggal sebelumnya masing-masing jadi kelompok.  tiap list masuk otomatis kecatat jadi riwayat per paket (1 pesan = 1 paket). Anggota: /riwayat = riwayat kamu. Admin: /riwayat = semua, /riwayat @username = 1 anggota. Provider: ISAT - XL - AXIS. REKAP PEMBAYARAN + DETEKSI PEMBAYARAN: anggota kirim FOTO bukti transfer -> bot deteksi otomatis -> admin konfirmasi LUNAS via tombol -> bot rekap per anggota (/rekap admin, /cekbayar anggota) + /versi
# HARGA REKAP: ISAT/TRI Rp4.500, XL/AXIS Rp5.000, SMARTFREN Rp4.500. PROMO: total >= 50 PCS -> potongan Rp500/PCS.
# HARGA_LAMA hanya untuk rekap baris lama berlabel SF (sebelumnya).
# CATATAN JUJUR: bot TIDAK bisa cek saldo DANA langsung. Deteksi pembayaran = bot mendeteksi foto bukti transfer + admin konfirmasi LUNAS via tombol.
# File qris_dse.jpg (barcode QRIS + DANA 089673476666 di bawahnya) harus diupload ke GitHub repo yang sama,
# sejajar bot_list.py. Kalau file tidak ada, bot kirim teks DANA saja.
# CARA PASANG: download file ini, di GitHub HAPUS bot_list.py lama, upload file ini,
# lalu RENAME jadi bot_list.py (klik file-nya, ikon pensil, ganti nama). JANGAN COPY-PASTE.
# ATURAN v25: semua balasan bot muncul kayak lagi DIKETIK: huruf muncul satu-satu,
# Bot TIDAK PERNAH menulis lagi nomor yang salah: langsung DIPERBAIKI, yang tampil cuma nomor benar.
# Yang salah LANGSUNG TERHAPUS, bot NGELIST ULANG semua nomor yang benar
# dengan format NOMOR SPASI 4 ICCID TERAKHIR, biar bisa langsung dicopy.
# awal cepat, makin ke belakang makin lambat. Bot LANGSUNG HAPUS karakter salah (# / - , + dll),
# BERITAHU format salah, SIMPAN yang benar, HAPUS yang salah.
# Contoh: 085657456540#4924 -> 085657456540 4924 (hapus: #) -> DISIMPAN
# Kalau SEMUA baris salah baru DITOLAK SEMUA.
# 1 pesan = 1 paket. List diteruskan ke admin + /ceklist - SUKSES = MANUAL (admin klik tombol), sisanya OTOMATIS
# Provider: ISAT - TRI - XL - AXIS - SMARTFREN (TSEL tidak dilayani)
import os, re, csv, json, asyncio, time, unicodedata
from datetime import datetime, timezone, timedelta
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, KeyboardButton, BotCommand, MenuButtonCommands
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters

TOKEN = os.getenv('TOKEN_LIST') or os.getenv('TOKEN') or ''
ADMIN_ID = int(os.getenv('ADMIN_ID') or '8024668838')
NL = chr(10)
DIV = '━━━━━━━━━━━━━━━━'
FILE_LIST = 'lists.csv'
FILE_SAPA = 'disapa.json'
LAST_SUKSES = {}
COOLDOWN_SUKSES = 5

POLA_LIST = re.compile(r'^08[0-9*]{7,11}\s+\d{4}$')
TOMBOL_TEKS = '✅ PENGERJAAN SUKSES'
TOMBOL_BAYAR = '💳 PEMBAYARAN'
TOMBOL_CEK_BAYAR = '💰 CEK PEMBAYARAN'
TOMBOL_RIWAYAT = '📜 RIWAYAT LIST'
TOMBOL_MENU = '📋 MENU'
TOMBOL_REGISTRASI = '📝 REGISTRASI'
HARGA = {'ISAT': 4500, 'TRI': 4500, 'XL': 5000, 'AXIS': 5000, 'SMARTFREN': 4500}
HARGA_LAMA = {'SF': 5000}
BATAS_PROMO_PCS = 50
POTONGAN_PROMO_PER_PCS = 500
NOMOR_DANA = '089673476666'
FILE_QRIS = 'qris_dse.jpg'

def perbaiki_list(baris):
    s = baris.strip()
    dihapus = ' '.join(sorted(set(c for c in s if not (c.isdigit() or c == '*' or c == ' '))))
    if POLA_LIST.match(s):
        return s, dihapus
    token = re.sub(r'[^0-9*]', '', s)
    if token.startswith('62'):
        token = '0' + token[2:]
    if not 13 <= len(token) <= 17:
        return None, dihapus
    nomor, iccid = token[:-4], token[-4:]
    if not iccid.isdigit():
        return None, dihapus
    if not re.fullmatch(r'08[0-9*]{7,11}', nomor):
        return None, dihapus
    return nomor + ' ' + iccid, dihapus

def alasan_salah(baris):
    s = baris.strip()
    token = re.sub(r'[\s\-.,;:+()/]', '', s)
    if re.match(r'^08[0-9*]{7,11}$', token):
        return 'ICCID kurang, tambah 4 digit terakhir'
    return 'format salah, bot tidak bisa menyusun'

PROVIDER = {
    'ISAT': {'0814', '0815', '0816', '0855', '0856', '0857', '0858'},
    'TRI': {'0895', '0896', '0897', '0898', '0899'},
    'XL': {'0817', '0818', '0819', '0859', '0877', '0878'},
    'AXIS': {'0831', '0832', '0833', '0838'},
    'SMARTFREN': {'0881', '0882', '0883', '0884', '0885', '0886', '0887', '0888', '0889'},
    'TSEL': {'0811', '0812', '0813', '0821', '0822', '0823', '0851', '0852', '0853'},
}

def tebal(s):
    out = []
    for c in s:
        if 'A' <= c <= 'Z':
            out.append(chr(0x1D5A0 + ord(c) - 65))
        elif 'a' <= c <= 'z':
            out.append(chr(0x1D5CA + ord(c) - 97))
        elif '0' <= c <= '9':
            out.append(chr(0x1D7CE + ord(c) - 48))
        else:
            out.append(c)
    return ''.join(out)

def tebal_miring(s):
    out = []
    for c in s:
        if 'A' <= c <= 'Z':
            out.append(chr(0x1D63C + ord(c) - 65))
        elif 'a' <= c <= 'z':
            out.append(chr(0x1D656 + ord(c) - 97))
        elif '0' <= c <= '9':
            out.append(chr(0x1D7CE + ord(c) - 48))
        else:
            out.append(c)
    return ''.join(out)

SAPAAAN = tebal('BOT LIST DSE') + NL + 'Kirim list format:' + NL + 'NOMOR SPASI 4 ICCID TERAKHIR' + NL + 'Contoh: 0857******* 6479' + NL + NL + 'Karakter selain angka & spasi auto terhapus.' + NL + 'Nomor salah auto diperbaiki.' + NL + 'Provider: ISAT - TRI - XL - AXIS - SMARTFREN (tanpa TSEL)' + NL + 'Tombol di bawah: REGISTRASI | PEMBAYARAN | CEK PEMBAYARAN | RIWAYAT LIST'

PESAN_SUKSES = tebal_miring('PENGERJAAN SUKSES') + ' ✅' + NL + tebal_miring('Cek hasilnya, lalu bayar.') + NL + tebal_miring('Kirim FOTO bukti ke grub BIOMETRIK DSE') + ' 🙏'

KEYBOARD_MEMBER = ReplyKeyboardMarkup([[KeyboardButton(TOMBOL_MENU), KeyboardButton(TOMBOL_REGISTRASI)], [KeyboardButton(TOMBOL_BAYAR), KeyboardButton(TOMBOL_CEK_BAYAR)], [KeyboardButton(TOMBOL_RIWAYAT)]], resize_keyboard=True, one_time_keyboard=False)
KEYBOARD_ADMIN = ReplyKeyboardMarkup([[KeyboardButton(TOMBOL_MENU), KeyboardButton(TOMBOL_REGISTRASI)], [KeyboardButton(TOMBOL_BAYAR), KeyboardButton(TOMBOL_CEK_BAYAR)], [KeyboardButton(TOMBOL_RIWAYAT), KeyboardButton(TOMBOL_TEKS)]], resize_keyboard=True, one_time_keyboard=False)
KEYBOARD = KEYBOARD_MEMBER

def pilih_keyboard(msg):
    # Tombol PENGERJAAN SUKSES khusus admin: hanya muncul di chat pribadi admin.
    # Di grup selalu keyboard anggota (tanpa SUKSES), admin di grup pakai perintah /sukses.
    try:
        if msg and msg.chat and msg.chat.type == 'private' and msg.from_user and msg.from_user.id == ADMIN_ID:
            return KEYBOARD_ADMIN
    except Exception:
        pass
    return KEYBOARD_MEMBER
# TOMBOL LIST DITERIMA v55: 1 baris kiri-kanan CEK PEMBAYARAN | PEMBAYARAN. Tombol SUKSES dihapus dari sini, admin pakai tombol SUKSES di keyboard / perintah /sukses.
TOMBOL_LIST_DITERIMA = InlineKeyboardMarkup([[InlineKeyboardButton('💰 CEK PEMBAYARAN', callback_data='cekbayar'), InlineKeyboardButton('💳 PEMBAYARAN', callback_data='bayar')]])

# MENU INLINE v57: tombol menu di dalam pesan (bukan keyboard bawah), KHUSUS GRUP.
# Tap tombol inline = callback, SELALU sampai ke bot walau Group Privacy ON / bot
# bukan admin di grup. Tap tombol bawah = teks biasa, di grup bisa gak sampai ke
# bot - itu yang bikin SILAHKAN gak keluar-keluar. Di chat pribadi tetap keyboard bawah.
MENU_INLINE = InlineKeyboardMarkup([
    [InlineKeyboardButton('📝 REGISTRASI', callback_data='menu_registrasi')],
    [InlineKeyboardButton('💳 PEMBAYARAN', callback_data='bayar'), InlineKeyboardButton('💰 CEK PEMBAYARAN', callback_data='cekbayar')],
    [InlineKeyboardButton('📜 RIWAYAT LIST', callback_data='menu_riwayat')],
])

def pilih_menu(msg):
    try:
        if msg and msg.chat and msg.chat.type in ('group', 'supergroup'):
            return MENU_INLINE
    except Exception:
        pass
    return KEYBOARD

def kena_cooldown(user_id):
    sekarang = time.time()
    terakhir = LAST_SUKSES.get(user_id, 0)
    if sekarang - terakhir < COOLDOWN_SUKSES:
        return True
    LAST_SUKSES[user_id] = sekarang
    return False

async def cek_admin(context, chat, user_id):
    if chat.type in ('group', 'supergroup'):
        try:
            m = await context.bot.get_chat_member(chat.id, user_id)
            return m.status in ('administrator', 'creator')
        except Exception:
            return True
    # Chat pribadi: hanya ADMIN_ID yang dianggap admin (sebelumnya semua orang lolos).
    return user_id == ADMIN_ID

async def kirim_ke_admin(context, teks):
    try:
        await context.bot.send_message(ADMIN_ID, teks)
    except Exception:
        pass

MENU_KUNCI = {}  # chat_id -> kunci (biar tap cepat tidak balapan: klik ke-2 nunggu klik ke-1 beres)

def kunci_menu(chat_id):
    if chat_id is None:
        return None
    if chat_id not in MENU_KUNCI:
        MENU_KUNCI[chat_id] = asyncio.Lock()
    return MENU_KUNCI[chat_id]

MENU_TERAKHIR = {}  # chat_id -> pesan menu terakhir bot (biar klik menu gantian di pesan yang sama)
MENU_TEKS_TERAKHIR = {}  # chat_id -> teks menu terakhir (biar klik menu yang sama tidak error 'not modified')
QRIS_TERAKHIR = {}  # chat_id -> pesan foto QRIS terakhir bot (biar foto QRIS gantian, tidak numpuk)
MENUNGGU_REGISTRASI = {}  # (chat_id, user_id) -> provider pilihan (REGISTRASI), list berikutnya dipaksa provider itu
CONTOH_REGISTRASI = {'ISAT': '0857******* 6479', 'TRI': '0895******* 6479', 'XL': '0817******* 6479', 'AXIS': '0838******* 6479'}

async def kirim_bayar(msg, hapus=True):
    # Anggota klik tombol PEMBAYARAN -> bot kirim barcode QRIS, di bawah barcode tertulis DANA 089673476666.
    # hapus=False dipakai rantai otomatis habis kirim list, biar pesan list yang diterima TIDAK ikut terhapus.
    caption = tebal('PEMBAYARAN') + NL + NL + 'Scan QRIS di atas' + NL + 'DANA ' + NOMOR_DANA + NL + NL + 'Habis bayar, kirim FOTO bukti ke grub BIOMETRIK DSE'
    chat_id = getattr(msg.chat, 'id', None)
    kunci = kunci_menu(chat_id)
    if kunci is not None:
        async with kunci:
            await _kirim_bayar_jalan(msg, caption, chat_id, hapus)
    else:
        await _kirim_bayar_jalan(msg, caption, chat_id, hapus)

async def _kirim_bayar_jalan(msg, caption, chat_id, hapus=True):
    # PEMBAYARAN gantian: pesan menu lama dihapus dulu, baru kirim foto QRIS.
    # Sebelumnya menu dibiarin, jadi menu + foto QRIS numpuk.
    menu_lama = MENU_TERAKHIR.get(chat_id) if chat_id is not None else None
    if menu_lama is not None:
        try:
            await menu_lama.delete()
        except Exception:
            pass
        if chat_id is not None:
            MENU_TERAKHIR.pop(chat_id, None)
            MENU_TEKS_TERAKHIR.pop(chat_id, None)
    # Foto QRIS BERGANTIAN: foto QRIS lama dihapus dulu, baru kirim foto baru.
    lama_qris = QRIS_TERAKHIR.get(chat_id) if chat_id is not None else None
    if lama_qris is not None:
        try:
            await lama_qris.delete()
        except Exception:
            pass
    try:
        with open(FILE_QRIS, 'rb') as f:
            # v58: send_photo mandiri, BUKAN reply_photo. kirim_bayar dipanggil dari
            # callback dengan msg = pesan menu yang baru saja dihapus kirim_menu ->
            # reply_photo ke pesan yang sudah dihapus = BadRequest, handler mati.
            foto = await msg.chat.send_photo(photo=f, caption=caption)
        if chat_id is not None:
            QRIS_TERAKHIR[chat_id] = foto
    except Exception:
        await msg.chat.send_message(caption + NL + NL + 'QRIS belum terpasang, transfer ke DANA di atas')
    if hapus:
        await hapus_pesan_user(msg)

async def pasang_menu_garis_tiga(app):
    try:
        await app.bot.set_my_commands([
            BotCommand('menu', 'Lihat menu bot list DSE'),
            BotCommand('versi', 'Lihat versi bot'),
            BotCommand('ceklist', 'Lihat list yang masuk (admin)'),
            BotCommand('sukses', 'Kirim pesan pengerjaan sukses (manual, admin)'),
            BotCommand('bayar', 'Barcode pembayaran / DANA'),
            BotCommand('rekap', 'Rekap pembayaran list (admin)'),
            BotCommand('cekbayar', 'Rekap pembayaran kamu'),
            BotCommand('riwayat', 'Riwayat list kamu / semua (admin)'),
            BotCommand('format', 'Lihat format list'),
            BotCommand('help', 'Bantuan'),
        ])
        await app.bot.set_chat_menu_button(menu_button=MenuButtonCommands())
    except Exception:
        pass

async def kirim_mengetik(msg, teks, per_huruf=1, jeda=0.05, reply_markup=None):
    # EFEK TEKS KETIKAN v56: respon INSTAN, tanpa lambat di grup.
    # Teks PENDEK (menu, SILAHKAN, dll, <= 250 karakter) langsung kirim 1 pesan,
    # tanpa edit sama sekali - edit beruntun di grup kena rate-limit Telegram
    # (retry_after) dan itu yang bikin bot kerasa lambat.
    # Teks PANJANG: max 6x edit, jeda tetap 0.1 detik.
    # Keyboard otomatis: SUKSES hanya muncul di chat pribadi admin.
    if reply_markup is KEYBOARD:
        reply_markup = pilih_keyboard(msg)
    edit_markup = reply_markup if isinstance(reply_markup, InlineKeyboardMarkup) else None
    try:
        await msg.chat.send_action('typing')
    except Exception:
        pass
    total = len(teks)
    # v58: send_message MANDIRI, bukan reply_text. msg bisa jadi pesan menu yang
    # baru saja dihapus _kirim_menu_jalan (pesan yang ditap = menu lama) -> reply
    # ke pesan yang sudah dihapus = BadRequest 'Pesan yang akan dibalas tidak
    # ditemukan' -> handler mati -> di grup gak keluar apa-apa (log Railway).
    if total == 0:
        return await msg.chat.send_message(teks, reply_markup=reply_markup)
    if total <= 250:
        return await msg.chat.send_message(teks, reply_markup=reply_markup)
    langkah = max(1, -(-total // 6))
    kirim = await msg.chat.send_message(teks[:langkah], reply_markup=reply_markup)
    i = langkah
    while i < total:
        await asyncio.sleep(0.1)
        i = min(total, i + langkah)
        try:
            await kirim.edit_text(teks[:i], reply_markup=edit_markup)
        except Exception as e:
            tunggu = getattr(e, 'retry_after', None)
            if tunggu:
                await asyncio.sleep(float(tunggu) + 0.1)
                try:
                    await kirim.edit_text(teks[:i], reply_markup=edit_markup)
                    continue
                except Exception:
                    pass
            try:
                await kirim.edit_text(teks, reply_markup=edit_markup)
            except Exception:
                try:
                    await kirim.delete()
                except Exception:
                    pass
                # PENTING: kirim baru harus jadi pesan yang dikembalikan, bukan pesan lama yang sudah dihapus.
                kirim = await msg.chat.send_message(teks, reply_markup=reply_markup)
            break
    return kirim

async def kirim_menu(msg, teks, per_huruf=1, jeda=0.05, reply_markup=None):
    # SEMUA MENU HAPUS + KIRIM BARU v41: tiap klik menu (MENU / PEMBAYARAN / CEK / RIWAYAT),
    # pesan menu sebelumnya DIHAPUS, baru kirim pesan menu baru. Bukan edit di tempat lagi.
    # Pesan konfirmasi list / DITOLAK / SUKSES BUKAN menu, tetap kirim baru tanpa hapus menu.
    chat_id = getattr(msg.chat, 'id', None)
    kunci = kunci_menu(chat_id)
    if kunci is not None:
        async with kunci:
            return await _kirim_menu_jalan(msg, teks, per_huruf, jeda, reply_markup, chat_id)
    return await _kirim_menu_jalan(msg, teks, per_huruf, jeda, reply_markup, chat_id)

async def _kirim_menu_jalan(msg, teks, per_huruf, jeda, reply_markup, chat_id):
    # SEMUA MENU: foto QRIS lama dihapus dulu, baru tampil menu baru.
    foto_qris = QRIS_TERAKHIR.get(chat_id) if chat_id is not None else None
    if foto_qris is not None:
        try:
            await foto_qris.delete()
        except Exception:
            pass
        if chat_id is not None:
            QRIS_TERAKHIR.pop(chat_id, None)
    # SEMUA MENU hapus menu sebelumnya: pesan menu lama DIHAPUS, bukan di-edit lagi.
    lama = MENU_TERAKHIR.get(chat_id) if chat_id is not None else None
    if lama is not None:
        try:
            await lama.delete()
        except Exception:
            pass
        if chat_id is not None:
            MENU_TERAKHIR.pop(chat_id, None)
            MENU_TEKS_TERAKHIR.pop(chat_id, None)
    kirim = await kirim_mengetik(msg, teks, per_huruf, jeda, reply_markup)
    await hapus_pesan_user(msg)
    if chat_id is not None:
        MENU_TERAKHIR[chat_id] = kirim
        MENU_TEKS_TERAKHIR[chat_id] = teks
    return kirim

def cek_provider(nomor):
    awalan = nomor[:4]
    for nama, daftar in PROVIDER.items():
        if awalan in daftar:
            return nama
    return None

def jam_wib():
    return (datetime.now(timezone.utc) + timedelta(hours=7)).strftime('%Y-%m-%d %H:%M:%S')

def sudah_ada(nomor, iccid4):
    try:
        with open(FILE_LIST, 'r', encoding='utf-8') as f:
            for r in csv.reader(f):
                if len(r) >= 5 and r[3] == nomor and r[4] == iccid4:
                    return True
    except Exception:
        pass
    return False

def validasi_batch(baris_list, cek_ada, provider_paksa=None):
    ok, salah, tsel, duplikat, diperbaiki, diperbaiki_ok = [], [], [], [], [], []
    karakter_dihapus = set()
    dilihat = set()
    for baris in baris_list:
        asli = baris.strip()
        if not asli:
            continue
        disusun, dihapus = perbaiki_list(asli)
        for c in dihapus.split():
            karakter_dihapus.add(c)
        if disusun is None:
            salah.append(asli + ' - ' + alasan_salah(asli))
            continue
        if disusun != asli:
            teks_betulkan = asli + ' -> ' + disusun + (' (hapus: ' + dihapus + ')' if dihapus else '')
            diperbaiki.append(teks_betulkan)
        nomor, iccid4 = disusun.split()
        provider = cek_provider(nomor)
        if not provider:
            awalan = nomor[:4]
            salah.append(disusun + ' - nomor tidak dikenal (' + awalan + ')')
            continue
        if provider == 'TSEL':
            tsel.append(disusun + ' - TSEL tidak dilayani')
            continue
        if provider_paksa and provider != provider_paksa:
            salah.append(disusun + ' - bukan ' + provider_paksa + ' (' + provider + ')')
            continue
        if (nomor, iccid4) in dilihat or cek_ada(nomor, iccid4):
            duplikat.append(disusun + ' - sudah ada')
            continue
        dilihat.add((nomor, iccid4))
        ok.append((nomor, iccid4, provider))
        if disusun != asli:
            diperbaiki_ok.append(teks_betulkan)
    return ok, salah, tsel, duplikat, diperbaiki, diperbaiki_ok, karakter_dihapus

def simpan_list(user_id, username, nomor, iccid4, provider):
    baru = not os.path.exists(FILE_LIST)
    with open(FILE_LIST, 'a', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        if baru:
            w.writerow(['waktu', 'user_id', 'username', 'nomor', 'iccid_4', 'provider', 'status', 'status_bayar', 'bukti'])
        w.writerow([jam_wib(), user_id, username, nomor, iccid4, provider, 'MENUNGGU PROSES', 'BELUM BAYAR', '-'])

def baca_rows():
    # Baca lists.csv, baris lama (7 kolom) ikut kebaca: status_bayar default BELUM BAYAR.
    try:
        with open(FILE_LIST, 'r', encoding='utf-8') as f:
            rows = list(csv.reader(f))
    except Exception:
        return []
    out = []
    for r in rows[1:]:
        if len(r) < 6:
            continue
        while len(r) < 9:
            r.append('BELUM BAYAR' if len(r) == 7 else '-')
        pass  # baris lama berlabel SF dibiarkan, dihitung pakai HARGA_LAMA
        out.append(r)
    return out

def rupiah(n):
    return 'Rp' + format(n, ',').replace(',', '.')

def hitung_rekap(rows, uid=None):
    # Per anggota: PCS per provider, total tagihan (promo kalau total >= 50 PCS), PCS lunas / belum bayar.
    grup = {}
    for r in rows:
        if uid is not None and str(r[1]) != str(uid):
            continue
        g = grup.setdefault(str(r[1]), {'username': r[2], 'per_provider': {}, 'total': 0, 'lunas': 0, 'belum': 0})
        g['username'] = r[2]
        g['per_provider'][r[5]] = g['per_provider'].get(r[5], 0) + 1
        g['total'] += 1
        if r[7] == 'LUNAS':
            g['lunas'] += 1
        else:
            g['belum'] += 1
    for g in grup.values():
        bruto = sum(j * HARGA.get(p, HARGA_LAMA.get(p, 0)) for p, j in g['per_provider'].items())
        potongan = POTONGAN_PROMO_PER_PCS * g['total'] if g['total'] >= BATAS_PROMO_PCS else 0
        g['bruto'] = bruto
        g['potongan'] = potongan
        g['tagihan'] = bruto - potongan
        g['status'] = 'LUNAS ✅' if g['belum'] == 0 else ('SEBAGIAN LUNAS ⏳' if g['lunas'] > 0 else 'BELUM BAYAR ❌')
    return grup

def blok_rekap(uid, g):
    b = ['👤 ' + g['username'] + ' - ' + g['status']]
    for p, j in g['per_provider'].items():
        b.append('  ' + p + ' ' + str(j) + ' PCS x ' + rupiah(HARGA.get(p, HARGA_LAMA.get(p, 0))) + ' = ' + rupiah(j * HARGA.get(p, HARGA_LAMA.get(p, 0))))
    if g['potongan']:
        b.append('  PROMO 50 PCS: -' + rupiah(g['potongan']))
    b.append('  TOTAL: ' + str(g['total']) + ' PCS | TAGIHAN: ' + rupiah(g['tagihan']) + ' | LUNAS: ' + str(g['lunas']) + ' PCS | BELUM: ' + str(g['belum']) + ' PCS')
    return b

def tandai_lunas(uid):
    rows = baca_rows()
    kena = 0
    for r in rows:
        if str(r[1]) == str(uid) and r[7] != 'LUNAS':
            r[7] = 'LUNAS'
            kena += 1
    if kena:
        with open(FILE_LIST, 'w', newline='', encoding='utf-8') as f:
            w = csv.writer(f)
            w.writerow(['waktu', 'user_id', 'username', 'nomor', 'iccid_4', 'provider', 'status', 'status_bayar', 'bukti'])
            w.writerows(rows)
    return kena

def sudah_disapa(user_id):
    try:
        with open(FILE_SAPA, 'r') as f:
            return str(user_id) in json.load(f)
    except Exception:
        return False

def tandai_disapa(user_id):
    try:
        data = []
        if os.path.exists(FILE_SAPA):
            with open(FILE_SAPA, 'r') as f:
                data = json.load(f)
        if str(user_id) not in data:
            data.append(str(user_id))
        with open(FILE_SAPA, 'w') as f:
            json.dump(data, f)
    except Exception:
        pass

async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE, msg=None):
    msg = msg or update.message
    tandai_disapa(msg.from_user.id)
    await kirim_menu(msg, SAPAAAN, reply_markup=pilih_menu(msg))

async def menu_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE, msg=None):
    msg = msg or update.message
    await kirim_menu(msg, SAPAAAN, reply_markup=pilih_menu(msg))

async def versi_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text('BOT LIST DSE v59 ✅ - Teks menu / pin di grup KEBAL auto-hapus: pesan berisi kata menu (MENU, HARGA, JAM KERJA, CARA LIST) tidak diproses & tidak dihapus, jadi pin tidak hilang lagi. FIX CRASH GRUP: menu/QRIS dikirim sebagai pesan mandiri, bukan balasan ke pesan yang sudah dihapus. Menu grup pakai tombol INLINE (di dalam pesan) biar tap selalu sampai walau Group Privacy ON / bot bukan admin. Respon INSTAN: teks pendek langsung kirim, teks panjang max 6x edit. Habis restart, update lama dibuang biar langsung respon. Menu bot teratur KIRI-KANAN (2 kolom). Alur: provider diklik -> SILAHKAN KIRIM LIST ANDA, habis kirim list -> langsung CEK PEMBAYARAN, lalu langsung PEMBAYARAN. Kode menu yang diklik auto terhapus, list & chat biasa tidak dihapus, bukti transfer tidak dihapus (diedit LUNAS/DITOLAK). REGISTRASI di grup: ketik /menu lalu tap REGISTRASI di dalam pesan, pilih ISAT/TRI/XL/AXIS lalu kirim list. Tanpa sapaan di atas LIST DITERIMA. Tombol LIST DITERIMA: CEK PEMBAYARAN | PEMBAYARAN. Pesan yang semua ditolak auto dihapus. TRI dilayani 0895-0899, harga sama kayak ISAT 4500. Harga ISAT/TRI 4500, XL/AXIS 5000, SMARTFREN 4500. Promo 50 PCS potong 500/PCS')

async def ceklist_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if msg.from_user.id != ADMIN_ID:
        await msg.reply_text('Perintah ini khusus admin 🙏')
        return
    try:
        with open(FILE_LIST, 'r', encoding='utf-8') as f:
            rows = list(csv.reader(f))
    except Exception:
        rows = []
    if len(rows) <= 1:
        await msg.reply_text('Belum ada list yang masuk 🙏')
        return
    data = rows[1:]
    teks = [tebal('LIST MASUK') + ' - TOTAL ' + str(len(data)) + ' PCS']
    for r in data[-20:]:
        if len(r) >= 6:
            teks.append(r[0] + ' | ' + r[2] + ' | ' + r[3] + ' ' + r[4] + ' (' + r[5] + ')')
    teks.append('Lihat lagi: /ceklist')
    await kirim_mengetik(msg, NL.join(teks), reply_markup=KEYBOARD)

async def sukses_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not await cek_admin(context, msg.chat, msg.from_user.id):
        await msg.reply_text('Perintah ini khusus admin 🙏')
        await hapus_pesan_user(msg)
        return
    if kena_cooldown(msg.from_user.id):
        await msg.reply_text('Sudah dikirim, tunggu bentar ⏳')
        await hapus_pesan_user(msg)
        return
    await kirim_mengetik(msg, PESAN_SUKSES, reply_markup=KEYBOARD)
    await hapus_pesan_user(msg)

async def hapus_pesan_diklik(q):
    # v51: menu lama yang sudah diklik DIHAPUS OTOMATIS setelah menu baru terkirim.
    # Dipanggil di semua callback tombol inline (LIST DITERIMA, REGISTRASI, PEMBAYARAN,
    # SUKSES). Bukti transfer (lunas_callback) TIDAK dihapus, cuma diedit captionnya
    # biar tetap jadi bukti.
    try:
        await q.message.delete()
    except Exception:
        pass

async def hapus_pesan_user(msg):
    # v52: hapus "kode menu yang diklik" - pesan anggota berisi tombol menu
    # (REGISTRASI / MENU / PEMBAYARAN / CEK PEMBAYARAN / RIWAYAT / SUKSES) atau
    # perintah menu (/menu /registrasi /start /bayar /cekbayar /riwayat /sukses),
    # setelah balasan terkirim. Dipanggil dari kirim_menu & kirim_bayar (ngecover
    # semua tombol menu + perintah menu) dan jalur SUKSES. List & chat biasa
    # TIDAK lewat sini, jadi tidak terhapus.
    try:
        await msg.delete()
    except Exception:
        pass

async def sukses_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not await cek_admin(context, q.message.chat, q.from_user.id):
        await q.answer('Tombol ini khusus admin 🙏', show_alert=True)
        return
    if kena_cooldown(q.from_user.id):
        await q.answer('Udah dikirim, tunggu bentar ⏳')
        return
    await q.answer('Pesan sukses dikirim ✅')
    await kirim_mengetik(q.message, PESAN_SUKSES, reply_markup=KEYBOARD)
    await hapus_pesan_diklik(q)

async def bayar_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await kirim_bayar(update.message)

async def bayar_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer('Barcode pembayaran dikirim 💳')
    await kirim_bayar(q.message)
    await hapus_pesan_diklik(q)

async def cekbayar_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer('Cek pembayaran 💰')
    await cekbayar_cmd(update, context, msg=q.message, user=q.from_user)
    await hapus_pesan_diklik(q)

async def menu_inline_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # Tap tombol menu INLINE di grup (REGISTRASI / RIWAYAT). PEMBAYARAN & CEK
    # PEMBAYARAN sudah ditangani bayar_callback / cekbayar_callback.
    q = update.callback_query
    data = q.data or ''
    if data == 'menu_registrasi':
        await q.answer('Registrasi 📝')
        await registrasi_cmd(update, context, msg=q.message)
    elif data == 'menu_riwayat':
        await q.answer('Riwayat 📜')
        await riwayat_cmd(update, context, msg=q.message, user=q.from_user)
    elif data == 'menu_menu':
        await q.answer('Menu 📋')
        await menu_cmd(update, context, msg=q.message)
    await hapus_pesan_diklik(q)

async def registrasi_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE, msg=None):
    msg = msg or update.message
    teks = [tebal('REGISTRASI'), 'Pilih provider:']
    tombol = InlineKeyboardMarkup([
        [InlineKeyboardButton('ISAT', callback_data='reg_ISAT'), InlineKeyboardButton('TRI', callback_data='reg_TRI')],
        [InlineKeyboardButton('XL', callback_data='reg_XL'), InlineKeyboardButton('AXIS', callback_data='reg_AXIS')],
    ])
    await kirim_menu(msg, NL.join(teks), reply_markup=tombol)

async def registrasi_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    data = q.data or ''
    if data == 'reg_batal':
        MENUNGGU_REGISTRASI.pop((q.message.chat.id, q.from_user.id), None)
        await q.answer('Registrasi dibatalkan')
        await kirim_menu(q.message, 'Registrasi dibatalkan. Ketik /registrasi untuk mulai lagi.')
        await hapus_pesan_diklik(q)
        return
    provider = data.split('_', 1)[1] if '_' in data else ''
    if provider not in ('ISAT', 'TRI', 'XL', 'AXIS'):
        await q.answer('Provider tidak dikenal')
        return
    MENUNGGU_REGISTRASI[(q.message.chat.id, q.from_user.id)] = provider
    await q.answer('Provider ' + provider + ' dipilih ✅')
    # v53: provider diklik -> langsung SILAHKAN KIRIM LIST ANDA. Habis kirim list,
    # bot langsung arahkan ke CEK PEMBAYARAN, lalu langsung ke PEMBAYARAN (otomatis
    # di terima_list, bukan tombol di sini).
    teks = [
        tebal('SILAHKAN KIRIM LIST ANDA'),
        '',
        tebal('REGISTRASI ' + provider),
        'Kirim list format:',
        'NOMOR SPASI 4 ICCID TERAKHIR',
        'Contoh: ' + CONTOH_REGISTRASI[provider],
    ]
    tombol = InlineKeyboardMarkup([
        [InlineKeyboardButton('❌ BATAL', callback_data='reg_batal')],
    ])
    await kirim_menu(q.message, NL.join(teks), reply_markup=tombol)
    await hapus_pesan_diklik(q)

async def cekbayar_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE, msg=None, user=None):
    msg = msg or update.message
    user = user or msg.from_user
    grup = hitung_rekap(baca_rows(), uid=user.id)
    if not grup:
        await kirim_menu(msg, tebal('BELUM ADA LIST') + ' 🙏', reply_markup=KEYBOARD)
        return
    g = list(grup.values())[0]
    teks = [tebal('REKAP PEMBAYARAN KAMU')]
    teks += blok_rekap(user.id, g)
    if g['belum']:
        teks.append('Bayar via 💳 PEMBAYARAN')
    await kirim_menu(msg, NL.join(teks), reply_markup=KEYBOARD)

async def rekap_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if msg.from_user.id != ADMIN_ID:
        await msg.reply_text('Perintah ini khusus admin 🙏')
        return
    rows = baca_rows()
    if not rows:
        await msg.reply_text('Belum ada list yang masuk 🙏')
        return
    grup = hitung_rekap(rows)
    target = None
    if context.args:
        cari = context.args[0].lstrip('@').lower()
        for uid, g in grup.items():
            if g['username'].lstrip('@').lower() == cari or str(uid) == cari:
                target = (uid, g)
                break
        if not target:
            await msg.reply_text('Username tidak ketemu di rekap 🙏')
            return
        teks = [tebal('REKAP PEMBAYARAN') + ' - ' + target[1]['username']]
        teks += blok_rekap(target[0], target[1])
        await kirim_mengetik(msg, NL.join(teks), reply_markup=KEYBOARD)
        return
    teks = [tebal('REKAP PEMBAYARAN LIST') + ' - TOTAL ' + str(len(rows)) + ' PCS']
    total_tagihan = total_lunas_pcs = total_belum_pcs = 0
    for uid, g in grup.items():
        teks += blok_rekap(uid, g)
        total_tagihan += g['tagihan']
        total_lunas_pcs += g['lunas']
        total_belum_pcs += g['belum']
    teks.append(DIV)
    teks.append('TOTAL TAGIHAN SEMUA: ' + rupiah(total_tagihan))
    teks.append('LUNAS: ' + str(total_lunas_pcs) + ' PCS | BELUM BAYAR: ' + str(total_belum_pcs) + ' PCS')
    teks.append('Rekap 1 anggota: /rekap @username')
    await kirim_mengetik(msg, NL.join(teks), reply_markup=KEYBOARD)

def paket_riwayat(rows, uid=None):
    # Kelompokkan baris lists.csv per paket: 1 pesan = 1 paket (user + menit yang sama).
    paket = {}
    for r in rows:
        if uid is not None and str(r[1]) != str(uid):
            continue
        kunci = (str(r[1]), r[2], r[0][:16])
        if kunci not in paket:
            paket[kunci] = {'username': r[2], 'waktu': r[0][:16], 'per_provider': {}, 'total': 0, 'lunas': 0, 'belum': 0}
        p = paket[kunci]
        p['per_provider'][r[5]] = p['per_provider'].get(r[5], 0) + 1
        p['total'] += 1
        if r[7] == 'LUNAS':
            p['lunas'] += 1
        else:
            p['belum'] += 1
    return sorted(paket.values(), key=lambda p: p['waktu'], reverse=True)

def baris_paket(p, tampil_user=False):
    ringkas = ', '.join(f'{prov} {j}' for prov, j in p['per_provider'].items())
    status = 'LUNAS ✅' if p['belum'] == 0 else ('SEBAGIAN LUNAS ⏳' if p['lunas'] > 0 else 'BELUM BAYAR ❌')
    awalan = '📦 ' + p['waktu']
    if tampil_user:
        awalan += ' | ' + p['username']
    return awalan + ' - ' + str(p['total']) + ' PCS (' + ringkas + ') - ' + status

def teks_riwayat_grup(paket_list, tampil_user=False):
    # Atur paket per tanggal: HARI INI dulu, lalu KEMARIN, lalu tanggal sebelumnya masing-masing jadi kelompok.
    hari_ini = jam_wib()[:10]
    kemarin = (datetime.now(timezone.utc) + timedelta(hours=7) - timedelta(days=1)).strftime('%Y-%m-%d')
    grup = {}
    for p in paket_list:
        grup.setdefault(p['waktu'][:10], []).append(p)
    out = []
    for tgl in sorted(grup, reverse=True):
        total = sum(p['total'] for p in grup[tgl])
        if tgl == hari_ini:
            out.append('📅 HARI INI - ' + tgl + ' | ' + str(total) + ' PCS')
        elif tgl == kemarin:
            out.append('📅 KEMARIN - ' + tgl + ' | ' + str(total) + ' PCS')
        else:
            out.append('📅 ' + tgl + ' | ' + str(total) + ' PCS')
        for p in grup[tgl]:
            out.append(baris_paket(p, tampil_user=tampil_user))
    return out

async def riwayat_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE, msg=None, user=None):
    msg = msg or update.message
    user = user or msg.from_user
    rows = baca_rows()
    if not rows:
        await kirim_menu(msg, tebal('BELUM ADA RIWAYAT') + ' 🙏', reply_markup=KEYBOARD)
        return
    if user.id == ADMIN_ID and context.args:
        cari = context.args[0].lstrip('@').lower()
        uid_target = None
        nama_target = None
        for r in rows:
            if r[2].lstrip('@').lower() == cari or str(r[1]) == cari:
                uid_target = r[1]
                nama_target = r[2]
                break
        if uid_target is None:
            await msg.reply_text('Username tidak ketemu di riwayat 🙏')
            await hapus_pesan_user(msg)
            return
        milik = paket_riwayat(rows, uid=uid_target)
        teks = [tebal('RIWAYAT LIST') + ' - ' + nama_target + ' - ' + str(len(milik)) + ' PAKET']
        teks += teks_riwayat_grup(milik[:10])
        teks.append('Rekap bayar: /rekap @username')
        await kirim_menu(msg, NL.join(teks), reply_markup=KEYBOARD)
        return
    if user.id == ADMIN_ID:
        semua = paket_riwayat(rows)
        teks = [tebal('RIWAYAT LIST SEMUA') + ' - ' + str(len(semua)) + ' PAKET']
        teks += teks_riwayat_grup(semua[:20], tampil_user=True)
        teks.append('Riwayat 1 anggota: /riwayat @username')
        await kirim_menu(msg, NL.join(teks), reply_markup=KEYBOARD)
        return
    milik = paket_riwayat(rows, uid=user.id)
    if not milik:
        await kirim_menu(msg, tebal('BELUM ADA RIWAYAT') + ' 🙏', reply_markup=KEYBOARD)
        return
    teks = [tebal('RIWAYAT LIST KAMU') + ' - ' + str(len(milik)) + ' PAKET']
    teks += teks_riwayat_grup(milik[:10])
    teks.append('Rekap bayar: /cekbayar')
    await kirim_menu(msg, NL.join(teks), reply_markup=KEYBOARD)

async def terima_bukti(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # DETEKSI PEMBAYARAN: anggota kirim FOTO -> bot anggap bukti transfer, teruskan ke admin + tombol konfirmasi.
    msg = update.message
    if not msg.photo:
        return
    user = msg.from_user
    username = ('@' + user.username) if user.username else (user.first_name or '-')
    grup = hitung_rekap(baca_rows(), uid=user.id)
    if not grup or list(grup.values())[0]['belum'] == 0:
        await msg.reply_text('Belum ada list belum bayar, bukti tidak diproses 🙏' + NL + 'Kirim list dulu, baru kirim FOTO bukti.')
        return
    g = list(grup.values())[0]
    await kirim_mengetik(msg, tebal('BUKTI DITERIMA') + NL + 'Lunasi: ' + str(g['belum']) + ' PCS | Tagihan: ' + rupiah(g['tagihan']) + NL + 'Menunggu konfirmasi admin 🙏', reply_markup=KEYBOARD)
    tombol = InlineKeyboardMarkup([[InlineKeyboardButton('✅ PEMBAYARAN DITERIMA - LUNAS', callback_data='lunas_' + str(user.id))], [InlineKeyboardButton('❌ BUKTI TIDAK VALID', callback_data='tolakbukti_' + str(user.id))]])
    try:
        await context.bot.send_photo(ADMIN_ID, photo=msg.photo[-1].file_id, caption='📸 BUKTI dari ' + username + NL + 'BELUM BAYAR: ' + str(g['belum']) + ' PCS | Tagihan: ' + rupiah(g['tagihan']) + NL + 'LUNAS = diterima | TIDAK VALID = salah / tidak jelas', reply_markup=tombol)
    except Exception:
        pass

async def lunas_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not await cek_admin(context, q.message.chat, q.from_user.id):
        await q.answer('Tombol ini khusus admin 🙏', show_alert=True)
        return
    aksi, uid = q.data.split('_', 1)
    grup = hitung_rekap(baca_rows(), uid=uid)
    if not grup:
        await q.answer('Anggota tidak ketemu 🙏', show_alert=True)
        return
    g = list(grup.values())[0]
    if aksi == 'lunas':
        kena = tandai_lunas(uid)
        await q.answer('Ditandai LUNAS ✅')
        try:
            await q.message.edit_caption(caption=q.message.caption + NL + NL + '✅ LUNAS - ' + str(kena) + ' PCS')
        except Exception:
            pass
        try:
            await context.bot.send_message(int(uid), tebal('PEMBAYARAN DITERIMA ✅') + NL + str(g['total']) + ' PCS | Tagihan: ' + rupiah(g['tagihan']) + ' - LUNAS 🙏')
        except Exception:
            pass
    else:
        await q.answer('Bukti ditolak ❌')
        try:
            await q.message.edit_caption(caption=q.message.caption + NL + NL + '❌ BUKTI DITOLAK - kirim ulang')
        except Exception:
            pass
        try:
            await context.bot.send_message(int(uid), tebal('BUKTI TIDAK VALID ❌') + NL + 'Mungkin tidak jelas / salah' + NL + 'Kirim ulang FOTO bukti yang jelas 🙏')
        except Exception:
            pass

async def terima_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    teks = (msg.text or '').strip()
    if not teks:
        return
    user = msg.from_user
    username = ('@' + user.username) if user.username else (user.first_name or '-')
    if teks == TOMBOL_BAYAR:
        await kirim_bayar(msg)
        return
    if teks == TOMBOL_CEK_BAYAR:
        await cekbayar_cmd(update, context)
        return
    if teks == TOMBOL_RIWAYAT:
        await riwayat_cmd(update, context)
        return
    if teks in (TOMBOL_MENU, 'MENU'):
        await menu_cmd(update, context)
        return
    if teks in (TOMBOL_REGISTRASI, 'REGISTRASI'):
        await registrasi_cmd(update, context)
        return
    if teks == TOMBOL_TEKS or teks.startswith('✅'):
        if not await cek_admin(context, msg.chat, user.id):
            await msg.reply_text('Tombol ini khusus admin 🙏')
            await hapus_pesan_user(msg)
            return
        if kena_cooldown(user.id):
            await msg.reply_text('Sudah dikirim, tunggu bentar ⏳')
            await hapus_pesan_user(msg)
            return
        await kirim_mengetik(msg, PESAN_SUKSES, reply_markup=KEYBOARD)
        await hapus_pesan_user(msg)
        return
    # v49: sapaan BOT LIST DSE TIDAK dikirim lagi di sini, biar di atas LIST DITERIMA
    # langsung bersih. Sapaan/menu tetap bisa dibuka lewat /start & /menu.
    # v59: TEKS MENU / PIN DI GRUP KEBAL AUTO-HAPUS. Teks menu berisi angka (harga
    # 4500, contoh 0857******* 6479, jam 08:00) - dulu kebaca sebagai list yang
    # ditolak semua -> auto-hapus -> pesan pin langsung hilang. List asli tidak
    # pernah berisi kata-kata menu ini, jadi aman dikecualikan. NFKD bikin huruf
    # fancy (𝒞𝒜ℛ𝒜, ℋ𝒜ℛ𝒢𝒜, 𝟰𝟱𝟬𝟬) kebaca jadi ASCII biasa dulu baru dicek.
    # Ditaruh SESUDAH cek tombol, biar tap tombol bawah (PEMBAYARAN dll) tetap jalan.
    teks_menu = unicodedata.normalize('NFKD', teks).upper()
    if any(k in teks_menu for k in ('MENU', 'HARGA', 'JAM KERJA', 'CARA LIST', 'SILAHKAN KIRIM LIST', 'DAFTAR FORMAT', 'CEK HARGA', 'PEMBAYARAN', 'RIWAYAT LIST', 'BIOMETRIK')):
        return
    try:
        await msg.chat.send_action('typing')
        await asyncio.sleep(0.2)
    except Exception:
        pass
    provider_pilih = MENUNGGU_REGISTRASI.get((msg.chat.id, user.id))
    ok, salah, tsel, duplikat, diperbaiki, diperbaiki_ok, karakter_dihapus = validasi_batch(teks.splitlines(), sudah_ada, provider_paksa=provider_pilih)
    if provider_pilih:
        MENUNGGU_REGISTRASI.pop((msg.chat.id, user.id), None)
    if not ok and not salah and not tsel and not duplikat:
        return
    if not ok:
        # HAPUS OTOMATIS NOMOR DITOLAK v44: pesan anggota yang isinya SEMUA ditolak
        # langsung dihapus, biar nomor yang ditolak gak numpuk di chat. Balasan DITOLAK
        # tetap dikirim (isinya nomor + alasan), jadi gak ada yang hilang.
        # Kalau ada yang diterima, pesan TIDAK dihapus biar yang diterima tetap kelihatan.
        # Cuma hapus kalau pesannya mengandung angka (chat biasa kayak 'halo' gak dihapus).
        if any(c.isdigit() for c in teks):
            try:
                await msg.delete()
            except Exception:
                pass
        balasan = [tebal('DITOLAK SEMUA - 0 TERSIMPAN')]
        if diperbaiki:
            balasan.append('Diperbaiki tapi tertolak: ' + str(len(diperbaiki)) + ' baris')
        if karakter_dihapus:
            balasan.append('Karakter terhapus: ' + ' '.join(sorted(karakter_dihapus)))
        if duplikat:
            balasan.append('Duplikat: ' + str(len(duplikat)) + ' baris')
            for alasan in duplikat[:10]:
                balasan.append('- ' + alasan)
        if tsel:
            balasan.append('TSEL: ' + str(len(tsel)) + ' baris')
            for alasan in tsel[:10]:
                balasan.append('- ' + alasan)
        if salah:
            balasan.append('Tidak bisa disusun: ' + str(len(salah)) + ' baris')
            for alasan in salah[:10]:
                balasan.append('- ' + alasan)
            if len(salah) > 10:
                balasan.append('... +' + str(len(salah) - 10) + ' baris lagi')
        balasan.append('Format: NOMOR SPASI 4 ICCID TERAKHIR')
        balasan.append('Contoh: 0857******* 6479')
        await kirim_mengetik(msg, NL.join(balasan), reply_markup=None)
        if user.id != ADMIN_ID:
            notif = ['📥 DITOLAK SEMUA dari ' + username + (' (REGISTRASI ' + provider_pilih + ')' if provider_pilih else '')]
            if diperbaiki:
                notif.append('Diperbaiki tapi tertolak: ' + str(len(diperbaiki)) + ' baris')
            if karakter_dihapus:
                notif.append('Karakter terhapus: ' + ' '.join(sorted(karakter_dihapus)))
            if duplikat:
                notif.append('Duplikat: ' + str(len(duplikat)) + ' baris')
                for alasan in duplikat[:10]:
                    notif.append('- ' + alasan)
            if salah:
                notif.append('Tidak bisa disusun: ' + str(len(salah)) + ' baris')
                for alasan in salah[:10]:
                    notif.append('- ' + alasan)
            if tsel:
                notif.append('TSEL: ' + str(len(tsel)) + ' baris')
                for alasan in tsel[:10]:
                    notif.append('- ' + alasan)
            await kirim_ke_admin(context, NL.join(notif))
        return
    for nomor, iccid4, provider in ok:
        simpan_list(user.id, username, nomor, iccid4, provider)
    # LIST DITERIMA v48: baris 1 LIST DITERIMA ✅, lalu baris kosong, lalu 2 baris
    # pembayaran. Tanpa daftar nomor / hitungan PCS / Dihapus.
    # Detail lengkap (nomor, PCS, yang ditolak + alasan) tetap dikirim ke ADMIN di notif bawah.
    balasan = [
        tebal('LIST DITERIMA') + ' ✅',
        '',
        tebal('SILAHKAN LAKUKAN CEK PEMBAYARAN'),
        tebal('ORDERAN AKAN DIPROSES SETELAH PEMBAYARAN'),
    ]
    dihapus = duplikat + tsel + salah
    await kirim_mengetik(msg, NL.join(balasan), reply_markup=TOMBOL_LIST_DITERIMA)
    # v53: habis kirim list -> langsung CEK PEMBAYARAN (rekap) -> langsung PEMBAYARAN (QRIS),
    # tanpa nunggu anggota klik tombol. CEK dikirim via kirim_mengetik (tidak dicatat
    # MENU_TERAKHIR) biar tidak ikut terhapus pas QRIS dikirim. hapus=False biar pesan
    # list yang diterima TIDAK ikut terhapus.
    grup = hitung_rekap(baca_rows(), uid=user.id)
    if grup:
        g = list(grup.values())[0]
        teks_cek = [tebal('CEK PEMBAYARAN')]
        teks_cek += blok_rekap(user.id, g)
        if g['belum']:
            teks_cek.append('Lanjut ke 💳 PEMBAYARAN di bawah.')
        else:
            teks_cek.append('Sudah lunas ✅, lanjut ke 💳 PEMBAYARAN untuk list baru.')
        await kirim_mengetik(msg, NL.join(teks_cek), reply_markup=KEYBOARD)
    await kirim_bayar(msg, hapus=False)
    if user.id != ADMIN_ID:
        notif = ['📥 LIST BARU dari ' + username + ' - ' + str(len(ok)) + ' PCS' + (' (REGISTRASI ' + provider_pilih + ')' if provider_pilih else '')]
        for nomor, iccid4, p in ok:
            notif.append(nomor + ' ' + iccid4 + ' (' + p + ')')
        if diperbaiki_ok:
            notif.append('Diperbaiki: ' + str(len(diperbaiki_ok)) + ' baris')
        if karakter_dihapus:
            notif.append('Karakter terhapus: ' + ' '.join(sorted(karakter_dihapus)))
        if dihapus:
            bagian = []
            if duplikat:
                bagian.append('Duplikat ' + str(len(duplikat)))
            if tsel:
                bagian.append('TSEL ' + str(len(tsel)))
            if salah:
                bagian.append('Tidak bisa disusun ' + str(len(salah)))
            notif.append('Dihapus: ' + ' | '.join(bagian))
            for alasan in (duplikat + tsel + salah)[:10]:
                notif.append('- ' + alasan)
        await kirim_ke_admin(context, NL.join(notif))

async def bot_masuk_grup(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg or not msg.new_chat_members:
        return
    me = await context.bot.get_me()
    for m in msg.new_chat_members:
        if m.id == me.id:
            await kirim_menu(msg, SAPAAAN, reply_markup=pilih_menu(msg))
            return

def main():
    if not TOKEN:
        raise SystemExit('TOKEN_LIST kosong di Railway Variables - isi pake token bot baru dari @BotFather')
    app = Application.builder().token(TOKEN).post_init(pasang_menu_garis_tiga).build()
    app.add_handler(CommandHandler('start', start_cmd))
    app.add_handler(CommandHandler('menu', menu_cmd))
    app.add_handler(CommandHandler('versi', versi_cmd))
    app.add_handler(CommandHandler('ceklist', ceklist_cmd))
    app.add_handler(CommandHandler('format', start_cmd))
    app.add_handler(CommandHandler('help', start_cmd))
    app.add_handler(CommandHandler('sukses', sukses_cmd))
    app.add_handler(CommandHandler('bayar', bayar_cmd))
    app.add_handler(CommandHandler('rekap', rekap_cmd))
    app.add_handler(CommandHandler('cekbayar', cekbayar_cmd))
    app.add_handler(CommandHandler('registrasi', registrasi_cmd))
    app.add_handler(CommandHandler('riwayat', riwayat_cmd))
    app.add_handler(CallbackQueryHandler(sukses_callback, pattern='^sukses_bayar$'))
    app.add_handler(CallbackQueryHandler(bayar_callback, pattern='^bayar$'))
    app.add_handler(CallbackQueryHandler(cekbayar_callback, pattern='^cekbayar$'))
    app.add_handler(CallbackQueryHandler(registrasi_callback, pattern='^reg_'))
    app.add_handler(CallbackQueryHandler(menu_inline_callback, pattern='^menu_'))
    app.add_handler(CallbackQueryHandler(lunas_callback, pattern='^(lunas|tolakbukti)_'))
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, bot_masuk_grup))
    app.add_handler(MessageHandler(filters.PHOTO, terima_bukti))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, terima_list))
    # drop_pending_updates=True: habis restart, tap/klik lama yang numpuk waktu bot mati
    # DIBUANG, bot langsung respon tap baru. Tanpa ini bot ngunyah dulu semua tap lama
    # satu-satu (pakai efek ketikan pula) -> kerasa lambat & balasan telat.
    app.run_polling(drop_pending_updates=True)

if __name__ == '__main__':
    main()