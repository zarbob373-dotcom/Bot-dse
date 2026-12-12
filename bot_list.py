# BOT LIST DSE v26 - BOT TIDAK MENULIS LAGI NOMOR YANG SALAH, LANGSUNG DIPERBAIKI + TEKS KETIKAN + /versi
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
# Provider: ISAT - XL - AXIS - SF (TSEL tidak dilayani)
import os, re, csv, json, asyncio, time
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
    'XL': {'0817', '0818', '0819', '0859', '0877', '0878'},
    'AXIS': {'0831', '0832', '0833', '0838'},
    'TSEL': {'0811', '0812', '0813', '0821', '0822', '0823', '0851', '0852', '0853'},
    'SF': {'0881', '0882', '0887', '0888', '0889'},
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

SAPAAAN = tebal('TERIMA KASIH TELAH MENGHUBUNGI BOT LIST DSE') + NL + NL + tebal('SILAHKAN MASUKKAN LIST ANDA SESUAI FORMAT') + NL + NL + 'FORMAT:' + NL + 'NOMOR SPASI 4 ICCID TERAKHIR' + NL + 'Contoh: 0857******* 6479' + NL + NL + 'Karakter selain angka dan spasi (# / - , + dll) langsung DIHAPUS bot' + NL + 'Nomor yang salah tidak ditulis lagi, langsung DIPERBAIKI bot lalu di-list ulang dengan format benar' + NL + NL + 'Provider: ISAT - XL - AXIS - SF' + NL + '(TSEL tidak dilayani)'

PESAN_SUKSES = tebal_miring('MOHON DIPERIKSA KEMBALI') + NL + tebal_miring('PENGERJAAN SUKSES') + ' ✅' + NL + tebal_miring('SEGERA LAKUKAN PEMBAYARAN') + NL + tebal_miring('KIRIM BUKTI TRANSFER KE GRUB BIOMETRIK DSE') + NL + NL + tebal_miring('TERIMA KASIH') + ' 🙏'

KEYBOARD = ReplyKeyboardMarkup([[KeyboardButton(TOMBOL_TEKS)]], resize_keyboard=True, one_time_keyboard=False)
TOMBOL_SUKSES = InlineKeyboardMarkup([[InlineKeyboardButton(TOMBOL_TEKS + ' - KIRIM', callback_data='sukses_bayar')]])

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
    return True

async def kirim_ke_admin(context, teks):
    try:
        await context.bot.send_message(ADMIN_ID, teks)
    except Exception:
        pass

async def pasang_menu_garis_tiga(app):
    try:
        await app.bot.set_my_commands([
            BotCommand('menu', 'Lihat menu bot list DSE'),
            BotCommand('versi', 'Lihat versi bot'),
            BotCommand('ceklist', 'Lihat list yang masuk (admin)'),
            BotCommand('sukses', 'Kirim pesan pengerjaan sukses (manual, admin)'),
            BotCommand('format', 'Lihat format list'),
            BotCommand('help', 'Bantuan'),
        ])
        await app.bot.set_chat_menu_button(menu_button=MenuButtonCommands())
    except Exception:
        pass

async def kirim_mengetik(msg, teks, per_huruf=1, jeda=0.05, reply_markup=None):
    # EFEK TEKS KETIKAN v24: huruf muncul satu-satu kayak orang ngetik.
    # Awal CEPAT, makin ke belakang makin LAMBAT (jeda membesar seiring progres).
    # Edit dibatasi max 40x biar Telegram tidak kena flood, teks panjang tetap kebaca ngetik.
    edit_markup = reply_markup if isinstance(reply_markup, InlineKeyboardMarkup) else None
    try:
        await msg.chat.send_action('typing')
    except Exception:
        pass
    total = len(teks)
    if total == 0:
        return await msg.reply_text(teks, reply_markup=reply_markup)
    langkah = max(1, -(-total // 40))
    kirim = await msg.reply_text(teks[:langkah], reply_markup=reply_markup)
    i = langkah
    while i < total:
        progres = i / total
        jeda_nik = 0.05 + progres * 0.25
        await asyncio.sleep(jeda_nik)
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
                await msg.reply_text(teks, reply_markup=reply_markup)
            break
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

def validasi_batch(baris_list, cek_ada):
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
            salah.append(disusun + ' - nomor tidak dikenal')
            continue
        if provider == 'TSEL':
            tsel.append(disusun + ' - TSEL tidak dilayani')
            continue
        if (nomor, iccid4) in dilihat or cek_ada(nomor, iccid4):
            duplikat.append(disusun + ' - sudah ada, dihapus bot')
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
            w.writerow(['waktu', 'user_id', 'username', 'nomor', 'iccid_4', 'provider', 'status'])
        w.writerow([jam_wib(), user_id, username, nomor, iccid4, provider, 'MENUNGGU PROSES'])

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

async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    tandai_disapa(update.message.from_user.id)
    await kirim_mengetik(update.message, SAPAAAN, reply_markup=KEYBOARD)

async def menu_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await kirim_mengetik(update.message, SAPAAAN, reply_markup=KEYBOARD)

async def versi_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text('BOT LIST DSE v26 ✅ - bot tidak menulis lagi nomor yang salah, langsung diperbaiki, yang salah langsung terhapus, bot ngelist ulang nomor format benar, teks ketikan huruf per huruf, bot langsung hapus karakter salah (# / - , + dll)')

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
    teks.append('Ketik /ceklist kapan aja buat liat lagi')
    await kirim_mengetik(msg, NL.join(teks), reply_markup=KEYBOARD)

async def sukses_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not await cek_admin(context, msg.chat, msg.from_user.id):
        await msg.reply_text('Perintah ini khusus admin 🙏')
        return
    if kena_cooldown(msg.from_user.id):
        await msg.reply_text('Pesan sukses udah dikirim, tunggu bentar ⏳')
        return
    await kirim_mengetik(msg, PESAN_SUKSES, reply_markup=KEYBOARD)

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

async def terima_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    teks = (msg.text or '').strip()
    if not teks:
        return
    user = msg.from_user
    username = ('@' + user.username) if user.username else (user.first_name or '-')
    if teks == TOMBOL_TEKS or teks.startswith('✅'):
        if not await cek_admin(context, msg.chat, user.id):
            await msg.reply_text('Tombol ini khusus admin 🙏')
            return
        if kena_cooldown(user.id):
            await msg.reply_text('Pesan sukses udah dikirim, tunggu bentar ⏳')
            return
        await kirim_mengetik(msg, PESAN_SUKSES, reply_markup=KEYBOARD)
        return
    if not sudah_disapa(user.id):
        tandai_disapa(user.id)
        await kirim_mengetik(msg, SAPAAAN, reply_markup=KEYBOARD)
    try:
        await msg.chat.send_action('typing')
        await asyncio.sleep(1)
    except Exception:
        pass
    ok, salah, tsel, duplikat, diperbaiki, diperbaiki_ok, karakter_dihapus = validasi_batch(teks.splitlines(), sudah_ada)
    if not ok and not salah and not tsel and not duplikat:
        return
    if not ok:
        balasan = [tebal('DITOLAK SEMUA - TIDAK ADA YANG DISIMPAN')]
        if karakter_dihapus:
            balasan.append('Karakter yang dihapus bot: ' + ' '.join(sorted(karakter_dihapus)))
        if diperbaiki:
            balasan.append('Sudah diperbaiki bot tapi ikut tertolak: ' + str(len(diperbaiki)) + ' baris')
        if duplikat:
            balasan.append('SUDAH ADA: ' + str(len(duplikat)) + ' baris')
        if tsel:
            balasan.append('TSEL TIDAK DILAYANI: ' + str(len(tsel)) + ' baris')
        if salah:
            balasan.append('TIDAK BISA DISUSUN BOT: ' + str(len(salah)) + ' baris')
        balasan.append('Tidak ada yang benar, belum ada yang disimpan.')
        balasan.append('Perbaiki yang tidak bisa disusun, lalu kirim ulang.')
        balasan.append('Format: NOMOR SPASI 4 ICCID TERAKHIR')
        balasan.append('Contoh: 0857******* 6479')
        await kirim_mengetik(msg, NL.join(balasan), reply_markup=None)
        if user.id != ADMIN_ID:
            notif = ['📥 PAKET DITOLAK SEMUA dari ' + username + ' - tidak ada yang disimpan']
            if karakter_dihapus:
                notif.append('Karakter yang dihapus bot: ' + ' '.join(sorted(karakter_dihapus)))
            if diperbaiki:
                notif.append('Sudah dihapus karakternya: ' + str(len(diperbaiki)) + ' baris')
            if duplikat:
                notif.append('Duplikat: ' + str(len(duplikat)) + ' baris')
            if salah:
                notif.append('Tidak bisa disusun: ' + str(len(salah)) + ' baris')
            if tsel:
                notif.append('TSEL ditolak: ' + str(len(tsel)) + ' baris')
            notif.append('Nomor yang salah tidak ditulis lagi, langsung diperbaiki/dihapus bot')
            await kirim_ke_admin(context, NL.join(notif))
        return
    for nomor, iccid4, provider in ok:
        simpan_list(user.id, username, nomor, iccid4, provider)
    hitung = {}
    for _, _, p in ok:
        hitung[p] = hitung.get(p, 0) + 1
    ringkas = ', '.join(f'{p} {j} PCS' for p, j in hitung.items())
    balasan = []
    if diperbaiki_ok:
        balasan.append(tebal('FORMAT SALAH - SUDAH DIPERBAIKI BOT'))
        balasan.append('Langsung diperbaiki bot, nomor yang salah tidak ditulis lagi')
        if karakter_dihapus:
            balasan.append('Karakter yang dihapus bot: ' + ' '.join(sorted(karakter_dihapus)))
    balasan.append(tebal('LIST DITERIMA') + f' - {len(ok)} PCS ({ringkas})')
    balasan.append(tebal('LIST SUDAH DISUSUN BOT') + f' - {len(ok)} PCS:')
    for nomor, iccid4, _ in ok[:150]:
        balasan.append(nomor + ' ' + iccid4)
    if len(ok) > 150:
        balasan.append(f'... +{len(ok) - 150} PCS lagi, cek /ceklist')
    balasan.append(tebal('HARAP BERSABAR'))
    balasan.append(tebal('ORDERAN ANDA DIPROSES'))
    dihapus = duplikat + tsel + salah
    if dihapus:
        balasan.append('YANG SALAH LANGSUNG DIHAPUS BOT (' + str(len(dihapus)) + ' baris):')
        if duplikat:
            balasan.append('Duplikat: ' + str(len(duplikat)) + ' baris')
        if tsel:
            balasan.append('TSEL: ' + str(len(tsel)) + ' baris')
        if salah:
            balasan.append('Tidak bisa disusun: ' + str(len(salah)) + ' baris')
    await kirim_mengetik(msg, NL.join(balasan), reply_markup=TOMBOL_SUKSES)
    if user.id != ADMIN_ID:
        notif = ['📥 LIST BARU dari ' + username + ' - ' + str(len(ok)) + ' PCS DISIMPAN']
        notif.append('LIST SUDAH DISUSUN BOT:')
        for nomor, iccid4, p in ok:
            notif.append(nomor + ' ' + iccid4 + ' (' + p + ')')
        if diperbaiki_ok:
            notif.append('FORMAT SALAH - diperbaiki bot: ' + str(len(diperbaiki_ok)) + ' baris')
            if karakter_dihapus:
                notif.append('Karakter yang dihapus bot: ' + ' '.join(sorted(karakter_dihapus)))
        if dihapus:
            notif.append('DIHAPUS BOT: ' + str(len(dihapus)) + ' baris')
            if duplikat:
                notif.append('Duplikat: ' + str(len(duplikat)) + ' baris')
            if tsel:
                notif.append('TSEL: ' + str(len(tsel)) + ' baris')
            if salah:
                notif.append('Tidak bisa disusun: ' + str(len(salah)) + ' baris')
            notif.append('Nomor yang dihapus tidak ditulis lagi')
        await kirim_ke_admin(context, NL.join(notif))

async def bot_masuk_grup(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg or not msg.new_chat_members:
        return
    me = await context.bot.get_me()
    for m in msg.new_chat_members:
        if m.id == me.id:
            await kirim_mengetik(msg, SAPAAAN, reply_markup=KEYBOARD)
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
    app.add_handler(CallbackQueryHandler(sukses_callback, pattern='^sukses_bayar$'))
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, bot_masuk_grup))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, terima_list))
    app.run_polling()

if __name__ == '__main__':
    main()
