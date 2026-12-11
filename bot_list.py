# BOT LIST DSE v15 - JANGAN COPY-PASTE LEWAT BROWSER YANG AUTO-TRANSLATE - DOWNLOAD FILE INI
# Kalau kata 'if' berubah jadi 'jika' di file kamu, itu TANDA FILE RUSAK - download ulang, jangan copy-paste
# Versi file: v15
# Yang otomatis dibetulkan: lupa spasi, pakai strip/koma, nomor +62, spasi berantakan
# Contoh: 0857123456786479 -> 085712345678 6479 | 0857-1234-5678 6479 -> 085712345678 6479
# SUKSES = MANUAL (admin klik tombol), sisanya OTOMATIS
# Provider: ISAT - XL - AXIS - SF (TSEL tidak dilayani)
import os, re, csv, json, asyncio, time
from datetime import datetime, timezone, timedelta
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, KeyboardButton, BotCommand, MenuButtonCommands
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters

TOKEN = os.getenv('TOKEN_LIST') or os.getenv('TOKEN') or ''
NL = chr(10)
DIV = '━━━━━━━━━━━━━━━━'
FILE_LIST = 'lists.csv'
FILE_SAPA = 'disapa.json'
LAST_SUKSES = {}
COOLDOWN_SUKSES = 5

# Format list: NOMOR SPASI 4 ICCID TERAKHIR - nomor boleh disensor pake * kayak 0857******* 6479
POLA_LIST = re.compile(r'^08[0-9*]{7,11}\s+\d{4}$')
TOMBOL_TEKS = '✅ PENGERJAAN SUKSES'

def betulkan_format(baris):
    # Betulkan format list yang salah secara OTOMATIS.
    # Kembaliin (nomor, iccid4, catatan) kalau berhasil dibetulkan,
    # ('HILANG_ICCID', None, pesan) kalau nomornya tidak ada ICCID-nya,
    # None kalau tidak bisa dibetulkan.
    s = baris.strip()
    if s.startswith('+62'):
        s = '0' + s[3:]
    elif s.startswith('62') and len(s.replace(' ', '')) > 11:
        s = '0' + s[2:]
    for ganti in [',', ';', ':']:
        s = s.replace(ganti, ' ')
    for buang in ['-', '.', '(', ')', "'", '"']:
        s = s.replace(buang, '')
    s = ' '.join(s.split())
    if POLA_LIST.match(s):
        nomor, iccid4 = s.split()
        return (nomor, iccid4, None)
    token = s.replace(' ', '')
    if re.match(r'^08[0-9*]{7,11}$', token):
        return ('HILANG_ICCID', None, 'ICCID kurang')
    if re.match(r'^08[0-9*]{7,13}[0-9]{4}$', token) and 14 <= len(token) <= 17:
        nomor, iccid4 = token[:-4], token[-4:]
        return (nomor, iccid4, 'Dibetulkan: ' + baris + ' -> ' + nomor + ' ' + iccid4)
    return None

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

SAPAAAN = tebal('TERIMA KASIH TELAH MENGHUBUNGI BOT LIST DSE') + NL + NL + tebal('SILAHKAN MASUKKAN LIST ANDA SESUAI FORMAT') + NL + NL + 'FORMAT:' + NL + 'NOMOR SPASI 4 ICCID TERAKHIR' + NL + 'Contoh: 0857******* 6479' + NL + NL + 'Provider: ISAT - XL - AXIS - SF' + NL + '(TSEL tidak dilayani)'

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

async def pasang_menu_garis_tiga(app):
    try:
        await app.bot.set_my_commands([
            BotCommand('menu', 'Lihat menu bot list DSE'),
            BotCommand('sukses', 'Kirim pesan pengerjaan sukses (manual, admin)'),
            BotCommand('format', 'Lihat format list'),
            BotCommand('help', 'Bantuan'),
        ])
        await app.bot.set_chat_menu_button(menu_button=MenuButtonCommands())
    except Exception:
        pass

async def kirim_mengetik(msg, teks, per_huruf=10, jeda=0.6, reply_markup=None):
    # Efek ketikan berjalan LAMBAT perhuruf: 10 huruf sekali edit + jeda 0,6 detik.
    # Pas edit, tombol keyboard permanen TIDAK ikut dikirim (kalau ikut, Telegram nolak
    # edit-nya dan teks langsung jebret full). Tombol inline BOLEH ikut di-edit.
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
    ok, salah, tsel, dibetulkan = [], [], [], []
    for baris in teks.splitlines():
        baris = baris.strip()
        if not baris:
            continue
        if POLA_LIST.match(baris):
            nomor, iccid4 = baris.split()
            catatan = None
        else:
            hasil = betulkan_format(baris)
            if not hasil:
                salah.append(baris + ' - format salah')
                continue
            nomor, iccid4, catatan = hasil
            if nomor == 'HILANG_ICCID':
                salah.append(baris + ' - ICCID kurang, tambah 4 digit terakhir')
                continue
        provider = cek_provider(nomor)
        if not provider:
            salah.append(baris + ' - nomor tidak dikenal')
            continue
        if provider == 'TSEL':
            tsel.append(baris + ' - TSEL tidak dilayani')
            continue
        simpan_list(user.id, username, nomor, iccid4, provider)
        ok.append((nomor, iccid4, provider))
        if catatan:
            dibetulkan.append(catatan)
    if not ok and not salah and not tsel:
        return
    balasan = []
    tombol = None
    if ok:
        hitung = {}
        for _, _, p in ok:
            hitung[p] = hitung.get(p, 0) + 1
        ringkas = ', '.join(f'{p} {j} PCS' for p, j in hitung.items())
        balasan.append(tebal('LIST DITERIMA') + f' - {len(ok)} PCS ({ringkas})')
        balasan.append(tebal('HARAP BERSABAR'))
        balasan.append(tebal('ORDERAN ANDA DIPROSES'))
        tombol = TOMBOL_SUKSES
    if dibetulkan:
        balasan.append('OTOMATIS DIBETULKAN:')
        balasan.extend(dibetulkan[:10])
    if tsel:
        balasan.append('TSEL TIDAK DILAYANI:')
        balasan.extend(tsel[:10])
    if salah:
        balasan.append('FORMAT SALAH:')
        balasan.extend(salah[:10])
        balasan.append('Format: NOMOR SPASI 4 ICCID TERAKHIR')
        balasan.append('Contoh: 0857******* 6479')
    await kirim_mengetik(msg, NL.join(balasan), reply_markup=tombol)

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
    app.add_handler(CommandHandler('format', start_cmd))
    app.add_handler(CommandHandler('help', start_cmd))
    app.add_handler(CommandHandler('sukses', sukses_cmd))
    app.add_handler(CallbackQueryHandler(sukses_callback, pattern='^sukses_bayar$'))
    app.add_handler(MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, bot_masuk_grup))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, terima_list))
    app.run_polling()

if __name__ == '__main__':
    main()
