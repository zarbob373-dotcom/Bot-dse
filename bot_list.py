# BOT LIST DSE v22 - SIMPAN YANG BENAR, HAPUS YANG SALAH + /versi
# CARA PASANG: download file ini, di GitHub HAPUS bot_list.py lama, upload file ini,
# lalu RENAME jadi bot_list.py (klik file-nya, ikon pensil, ganti nama). JANGAN COPY-PASTE.
# ATURAN BARU v22: bot TIDAK lagi menolak 1 paket gara-gara ada yang salah.
# - Yang bisa dibetulkan (nempel, strip/koma, +62, GARIS MIRING, #, spasi berantakan) -> dibetulkan lalu DISIMPAN
# - Yang tidak bisa dibetulkan / duplikat / TSEL -> DIHAPUS bot, dilaporin ke pengirim + admin
# - Kalau SEMUA baris salah (tidak ada yang bisa disimpan) baru DITOLAK SEMUA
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

# Format list: NOMOR SPASI 4 ICCID TERAKHIR - nomor boleh disensor pake * kayak 0857******* 6479
POLA_LIST = re.compile(r'^08[0-9*]{7,11}\s+\d{4}$')
TOMBOL_TEKS = '✅ PENGERJAAN SUKSES'

def perbaiki_list(baris):
    # Bot menyusun list yang salah jadi format benar. Balik baris yang sudah benar,
    # atau None kalau tidak bisa disusun (ICCID kurang, nomor tidak jelas).
    # Garis miring / strip / koma / +62 / # / spasi berantakan semuanya dibuang dulu,
    # lalu 4 digit terakhir diambil jadi ICCID, sisanya jadi nomor.
    s = baris.strip()
    if POLA_LIST.match(s):
        return s
    token = re.sub(r'[^0-9*]', '', s)
    if token.startswith('62'):
        token = '0' + token[2:]
    if not 13 <= len(token) <= 17:
        return None
    nomor, iccid = token[:-4], token[-4:]
    if not iccid.isdigit():
        return None
    if not re.fullmatch(r'08[0-9*]{7,11}', nomor):
        return None
    return nomor + ' ' + iccid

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

SAPAAAN = tebal('TERIMA KASIH TELAH MENGHUBUNGI BOT LIST DSE') + NL + NL + tebal('SILAHKAN MASUKKAN LIST ANDA SESUAI FORMAT') + NL + NL + 'FORMAT:' + NL + 'NOMOR SPASI 4 ICCID TERAKHIR' + NL + 'Contoh: 0857******* 6479' + NL + NL + 'Kalau format salah, bot yang menyusun jadi benar' + NL + 'Yang salah dan tidak bisa disusun akan dihapus bot' + NL + NL + 'Provider: ISAT - XL - AXIS - SF' + NL + '(TSEL tidak dilayani)'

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

async def kirim_mengetik(msg, teks, per_huruf=10, jeda=0.6, reply_markup=None):
    edit_markup = reply_markup if isinstance(reply_markup, InlineKeyboardMarkup) else None
    try:
        await msg.chat.send_action('typing')
    except Exception:
        pass
    kirim = await msg.reply_text(teks[:per_huruf], reply_markup=reply_markup)
    for i in range(per_huruf, len(teks), per_huruf):
        await asyncio.sleep(jeda)
        try:
            await kirim.edit_text(teks[:i + per_huruf], reply_markup=edit_markup)
        except Exception as e:
            tunggu = getattr(e, 'retry_after', None)
            if tunggu:
                await asyncio.sleep(float(tunggu) + 0.1)
                try:
                    await kirim.edit_text(teks[:i + per_huruf], reply_markup=edit_markup)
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
    # v22: bot menyusun dulu semua baris yang salah, lalu pisahkan yang benar dan yang salah.
    # Yang benar (termasuk yang sudah dibetulkan) -> DISIMPAN.
    # Yang salah (tidak bisa disusun / duplikat / TSEL) -> DIHAPUS, dilaporin.
    ok, salah, tsel, duplikat, diperbaiki, diperbaiki_ok = [], [], [], [], [], []
    dilihat = set()
    for baris in baris_list:
        asli = baris.strip()
        if not asli:
            continue
        disusun = perbaiki_list(asli)
        if disusun is None:
            salah.append(asli + ' - ' + alasan_salah(asli))
            continue
        if disusun != asli:
            diperbaiki.append(asli + ' -> ' + disusun)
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
            diperbaiki_ok.append(asli + ' -> ' + disusun)
    return ok, salah, tsel, duplikat, diperbaiki, diperbaiki_ok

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
    await update.message.reply_text('BOT LIST DSE v22 ✅ - simpan yang benar, hapus yang salah (bot perbaiki yang bisa dibetulkan: garis miring / strip / koma / +62 / nempel / #)')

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
    # v22: bot menyusun dulu semua baris, lalu SIMPAN yang benar, HAPUS yang salah.
    ok, salah, tsel, duplikat, diperbaiki, diperbaiki_ok = validasi_batch(teks.splitlines(), sudah_ada)
    if not ok and not salah and not tsel and not duplikat:
        return
    # Kalau SEMUA baris salah (tidak ada yang bisa disimpan) baru DITOLAK SEMUA.
    if not ok:
        balasan = [tebal('DITOLAK SEMUA - TIDAK ADA YANG DISIMPAN')]
        if diperbaiki:
            balasan.append('YANG SUDAH DISUSUN BOT (tapi ikut tertolak):')
            balasan.extend(diperbaiki[:10])
        if duplikat:
            balasan.append('SUDAH ADA:')
            balasan.extend(duplikat[:10])
        if tsel:
            balasan.append('TSEL TIDAK DILAYANI:')
            balasan.extend(tsel[:10])
        if salah:
            balasan.append('TIDAK BISA DISUSUN BOT:')
            balasan.extend(salah[:10])
        balasan.append('Tidak ada yang benar, belum ada yang disimpan.')
        balasan.append('Perbaiki yang tidak bisa disusun, lalu kirim ulang.')
        balasan.append('Format: NOMOR SPASI 4 ICCID TERAKHIR')
        balasan.append('Contoh: 0857******* 6479')
        await kirim_mengetik(msg, NL.join(balasan), reply_markup=None)
        if user.id != ADMIN_ID:
            notif = ['📥 PAKET DITOLAK SEMUA dari ' + username + ' - tidak ada yang disimpan']
            if diperbaiki:
                notif.append('Sudah disusun bot: ' + str(len(diperbaiki)) + ' baris')
            if duplikat:
                notif.append('Duplikat: ' + str(len(duplikat)) + ' baris')
            if salah:
                notif.append('Tidak bisa disusun: ' + str(len(salah)) + ' baris')
            if tsel:
                notif.append('TSEL ditolak: ' + str(len(tsel)) + ' baris')
            for s in (diperbaiki + duplikat + tsel + salah)[:10]:
                notif.append(s)
            await kirim_ke_admin(context, NL.join(notif))
        return
    # v22: ada yang benar -> SIMPAN yang benar, HAPUS yang salah, laporin semuanya.
    for nomor, iccid4, provider in ok:
        simpan_list(user.id, username, nomor, iccid4, provider)
    hitung = {}
    for _, _, p in ok:
        hitung[p] = hitung.get(p, 0) + 1
    ringkas = ', '.join(f'{p} {j} PCS' for p, j in hitung.items())
    balasan = [
        tebal('LIST DITERIMA') + f' - {len(ok)} PCS ({ringkas})',
        tebal('HARAP BERSABAR'),
        tebal('ORDERAN ANDA DIPROSES'),
    ]
    if diperbaiki_ok:
        balasan.append('DIBETULKAN / DISUSUN BOT:')
        balasan.extend(diperbaiki_ok[:10])
    dihapus = duplikat + tsel + salah
    if dihapus:
        balasan.append('DIHAPUS BOT (' + str(len(dihapus)) + ' baris salah):')
        if duplikat:
            balasan.append('Duplikat: ' + str(len(duplikat)) + ' baris')
        if tsel:
            balasan.append('TSEL: ' + str(len(tsel)) + ' baris')
        if salah:
            balasan.append('Tidak bisa disusun: ' + str(len(salah)) + ' baris')
        balasan.extend(dihapus[:10])
    await kirim_mengetik(msg, NL.join(balasan), reply_markup=TOMBOL_SUKSES)
    if user.id != ADMIN_ID:
        notif = ['📥 LIST BARU dari ' + username + ' - ' + str(len(ok)) + ' PCS DISIMPAN']
        for nomor, iccid4, p in ok:
            notif.append(nomor + ' ' + iccid4 + ' (' + p + ')')
        if diperbaiki_ok:
            notif.append('Disusun bot: ' + str(len(diperbaiki_ok)) + ' baris')
            for s in diperbaiki_ok[:10]:
                notif.append(s)
        if dihapus:
            notif.append('DIHAPUS BOT: ' + str(len(dihapus)) + ' baris')
            if duplikat:
                notif.append('Duplikat: ' + str(len(duplikat)) + ' baris')
            if tsel:
                notif.append('TSEL: ' + str(len(tsel)) + ' baris')
            if salah:
                notif.append('Tidak bisa disusun: ' + str(len(salah)) + ' baris')
            for s in dihapus[:10]:
                notif.append(s)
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
