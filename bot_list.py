# BOT LIST DSE v14 - Auto-betulkan format yang salah + efek ketikan perhuruf + SUKSES manual
# Yang otomatis dibetulkan: lupa spasi, pakai strip/koma, nomor +62, spasi berantakan
#Contoh: 0857123456786479 -> 085712345678 6479 | 0857-1234-5678 6479 -> 085712345678 6479
#SUKSES = MANUAL (admin klik tombol), sisanya OTOMATIS
# Provider: ISAT - XL - AXIS - SF (TSEL tidak dilayani)
impor os, re, csv, json, asyncio, waktu
dari datetime impor datetime, zona waktu, delta waktu
dari telegram impor Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, KeyboardButton, BotCommand, MenuButtonCommands
from telegram.ext import Application, CommandHandler, MessageHandler, CallbackQueryHandler, ContextTypes, filters

TOKEN = os.getenv('TOKEN_LIST') atau os.getenv('TOKEN') atau ''
NL = chr(10)
DIV = '━━━━━━━━━━━━━━━━'
FILE_LIST = 'lists.csv'
FILE_SAPA = 'disapa.json'
LAST_SUKSES = {}
COOLDOWN_SUKSES = 5

#Format daftar: NOMOR SPASI 4 ICCID TERAKHIR - nomor boleh disensor pake *kayak 0857******* 6479
POLA_LIST = re.compile(r'^08[0-9*]{7,11}\s+\d{4}$')
TOMBOL_TEKS = '✅ PENGERJAAN SUKSES'

def betulkan_format(baris):
    # Betulkan format list yang salah secara OTOMATIS.
    # Kembaliin (nomor, iccid4, catatan) kalau berhasil dibetulkan,
    # ('HILANG_ICCID', None, pesan) kalau nomornya tidak ada ICCID-nya,
    # Tidak ada kalau tidak bisa diperbaiki.
    s = baris.strip()
    jika s.startswith('+62'):
        s = '0' + s[3:]
    elif s.startswith('62') and len(s.replace(' ', '')) > 11:
        s = '0' + s[2:]
    untuk ganti di [',', ';', ':']:
        s = s.replace(ganti, ' ')
    untuk buang di ['-', '.', '(', ')', "'", '"']:
        s = s.replace(buang, '')
    s = ' '.join(s.split())
    jika POLA_LIST.cocok:
        nomor, iccid4 = s.split()
        kembalikan (nomor, iccid4, None)
    token = s.replace(' ', '')
    jika re.match(r'^08[0-9*]{7,11}$', token):
        return('HILANG_ICCID', Tidak ada, 'ICCID kurang')
    jika re.match(r'^08[0-9*]{7,13}[0-9]{4}$', token) dan 14 <= ​​len(token) <= 17:
        nomor, iccid4 = token[:-4], token[-4:]
        return (nomor, iccid4, 'Dibetulkan: ' + baris + ' -> ' + nomor + ' ' + iccid4)
    return None

PROVIDER = {
    'ISAT': {'0814', '0815', '0816', '0855', '0856', '0857', '0858'},
    'XL': {'0817', '0818', '0819', '0859', '0877', '0878'},
    'SUMBU': {'0831', '0832', '0833', '0838'},
    'TSEL': {'0811', '0812', '0813', '0821', '0822', '0823', '0851', '0852', '0853'},
    'SF': {'0881', '0882', '0887', '0888', '0889'},
}

def tebal(s):
    out = []
    untuk c dalam s:
        jika 'A' <= c <= 'Z':
            out.append(chr(0x1D5A0 + ord(c) - 65))
        jika 'a' <= c <= 'z':
            out.append(chr(0x1D5CA + ord(c) - 97))
        jika '0' <= c <= '9':
            out.append(chr(0x1D7CE + ord(c) - 48))
        else:
            out.append(c)
    return ''.join(out)

def tebal_miring(s):
    out = []
    untuk c dalam s:
        jika 'A' <= c <= 'Z':
            out.append(chr(0x1D63C + ord(c) - 65))
        jika 'a' <= c <= 'z':
            out.append(chr(0x1D656 + ord(c) - 97))
        jika '0' <= c <= '9':
            out.append(chr(0x1D7CE + ord(c) - 48))
        else:
            out.append(c)
    return ''.join(out)

SAPAAAN = tebal('TERIMA KASIH TELAH MENGHUBUNGI BOT LIST DSE') + NL + NL + tebal('SILAHKAN MASUKKAN LIST ANDA SESUAI FORMAT') + NL + NL + 'FORMAT:' + NL + 'NOMOR SPASI 4 ICCID TERAKHIR' + NL + 'Contoh: 0857******* 6479' + NL + NL + 'Penyedia: ISAT - XL - AXIS - SF' + NL + '(TSEL tidak dilayani)'

PESAN_SUKSES = tebal_miring('MOHON DIPERIKSA KEMBALI') + NL + tebal_miring('PENGERJAAN SUKSES') + ' ✅' + NL + tebal_miring('SEGERA LAKUKAN PEMBAYARAN') + NL + tebal_miring('KIRIM BUKTI TRANSFER KE GRUB BIOMETRIK DSE') + NL + NL + tebal_miring('TERIMA KASIH') + ' 🙏'

KEYBOARD = ReplyKeyboardMarkup([[KeyboardButton(TOMBOL_TEKS)]], resize_keyboard=True, one_time_keyboard=False)
TOMBOL_SUKSES = InlineKeyboardMarkup([[InlineKeyboardButton(TOMBOL_TEKS + ' - KIRIM', callback_data='sukses_bayar')]])

def kena_cooldown(user_id):
    sekarang = waktu.waktu()
    terakhir = LAST_SUKSES.get(user_id, 0)
    jika sekarang - terakhir < COOLDOWN_SUKSES:
        return True
    LAST_SUKSES[user_id] = sekarang
    return False

async def cek_admin(konteks, obrolan, user_id):
    Jika chat.type ada di ('group', 'supergroup'):
        coba:
            m = await context.bot.get_chat_member(chat.id, user_id)
            kembalikan m.status dalam ('administrator', 'creator')
        kecuali Pengecualian:
            return True
    return True

async def pasang_menu_garis_tiga(app):
    coba:
        await app.bot.set_my_commands([
            BotCommand('menu', 'Lihat menu bot daftar DSE'),
            BotCommand('sukses', 'Kirim pesan pengerjaan sukses (manual, admin)'),
            BotCommand('format', 'Lihat daftar format'),
            BotCommand('help', 'Bantuan'),
        ])
        await app.bot.set_chat_menu_button(menu_button=MenuButtonCommands())
    kecuali Pengecualian:
        lewati

async def kirim_mengetik(pesan, teks, per_huruf=10, jeda=0.6, reply_markup=Tidak ada):
    #Efek ketikan berjalan LAMBAT perhuruf: 10 huruf sekali edit + jeda 0,6 detik.
    # Pas edit, tombol keyboard permanen ikut TIDAK dikirim (kalau ikut, Telegram nolak
    #edit-nya dan teks langsung jebret full). Tombol inline BOLEH ikut di-edit.
    edit_markup = reply_markup jika isinstance(reply_markup, InlineKeyboardMarkup) else None
    coba:
        await msg.chat.send_action('typing')
    kecuali Pengecualian:
        lewati
    kirim = await msg.reply_text(teks[:per_huruf], reply_markup=reply_markup)
    untuk saya dalam jangkauan(per_huruf, len(teks), per_huruf):
        await asyncio.sleep(jeda)
        coba:
            tunggu kirim.edit_text(teks[:i + per_huruf], reply_markup=edit_markup)
        kecuali Pengecualian sebagai e:
            tunggu = getattr(e, 'retry_after', Tidak Ada)
            jika tunggu:
                menunggu asyncio.sleep(float(tunggu) + 0.1)
                coba:
                    tunggu kirim.edit_text(teks[:i + per_huruf], reply_markup=edit_markup)
                    lanjutkan
                kecuali Pengecualian:
                    lewati
            coba:
                await kirim.edit_text(teks, reply_markup=edit_markup)
            kecuali Pengecualian:
                coba:
                    await kirim.delete()
                kecuali Pengecualian:
                    lewati
                await msg.reply_text(teks, reply_markup=reply_markup)
            break
    return kirim

def cek_provider(nomor):
    awalan = nomor[:4]
    untuk nama, daftar di PROVIDER.items():
        jika awalan di daftar:
            return nama
    return None

def jam_wib():
    kembalikan (datetime.now(timezone.utc) + timedelta(hours=7)).strftime('%Y-%m-%d %H:%M:%S')

def simpan_list(user_id, username, nomor, iccid4, provider):
    baru = tidak ada os.path.(FILE_LIST)
    dengan membuka (DAFTAR_FILE, 'a', baris baru='', encoding='utf-8') sebagai f:
        w = csv.writer(f)
        jika baru:
            w.writerow(['waktu', 'user_id', 'username', 'nomor', 'iccid_4', 'provider', 'status'])
        w.writerow([jam_wib(), user_id, nama pengguna, nomor, iccid4, penyedia, 'MENUNGGU PROSES'])

def sudah_disapa(user_id):
    coba:
        dengan membuka (FILE_SAPA, 'r') sebagai f:
            kembalikan str(user_id) dalam json.load(f)
    kecuali Pengecualian:
        return False

def tandai_disapa(user_id):
    coba:
        data = []
        jika os.path.exists(FILE_SAPA):
            dengan membuka (FILE_SAPA, 'r') sebagai f:
                data = json.load(f)
        jika str(user_id) tidak ada dalam data:
            data.append(str(user_id))
        dengan membuka (FILE_SAPA, 'w') sebagai f:
            json.dump(data, f)
    kecuali Pengecualian:
        lewati

async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    tandai_disapa(update.message.from_user.id)
    tunggu kirim_mengetik(update.message, SAPAAAN, reply_markup=KEYBOARD)

async def menu_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    tunggu kirim_mengetik(update.message, SAPAAAN, reply_markup=KEYBOARD)

async def sukses_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    jika tidak, tunggu cek_admin(konteks, pesan obrolan, pesan dari_id_pengguna):
        menunggu msg.reply_text('Perintah ini khusus admin 🙏')
        kembali
    jika kena_cooldown(msg.from_user.id):
        menunggu msg.reply_text('Pesan sukses sudah dikirim, tunggu bentar ⏳')
        kembali
    tunggu kirim_mengetik(pesan, PESAN_SUKSES, reply_markup=KEYBOARD)

async def sukses_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    jika tidak menunggu cek_admin(konteks, q.message.chat, q.from_user.id):
        menunggu q.jawaban('Tombol ini khusus admin 🙏', show_alert=True)
        kembali
    jika kena_cooldown(q.from_user.id):
        menunggu q.jawaban('Udah dikirim, tunggu bentar ⏳')
        kembali
    menunggu q.answer('Pesan sukses dikirim ✅')
    tunggu kirim_mengetik(q.message, PESAN_SUKSES, reply_markup=KEYBOARD)

async def terima_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    teks = (msg.text atau '').strip()
    jika bukan teks:
        kembali
    user = msg.from_user
    nama pengguna = ('@' + user.username) jika user.username ada, jika tidak (user.first_name atau '-')
    jika teks == TOMBOL_TEKS atau teks.startswith('✅'):
        jika tidak, tunggu cek_admin(konteks, pesan obrolan, user.id):
            menunggu msg.reply_text('Tombol ini khusus admin 🙏')
            kembali
        jika kena_cooldown(user.id):
            menunggu msg.reply_text('Pesan sukses sudah dikirim, tunggu bentar ⏳')
            kembali
        tunggu kirim_mengetik(pesan, PESAN_SUKSES, reply_markup=KEYBOARD)
        kembali
    jika belum_disapa(user.id):
        tandai_disapa(user.id)
        tunggu kirim_mengetik(pesan, SAPAAAN, reply_markup=KEYBOARD)
    coba:
        await msg.chat.send_action('typing')
        await asyncio.sleep(1)
    kecuali Pengecualian:
        lewati
    oke, salah, tsel, dibetulkan = [], [], [], []
    untuk baris di teks.splitlines():
        baris = baris.strip()
        jika tidak baris:
            lanjutkan
        jika POLA_LIST.match(baris):
            nomor, iccid4 = baris.split()
            catatan = Tidak ada
        else:
            hasil = betulkan_format(baris)
            jika tidak hasil:
                salah.append(baris + ' - format salah')
                lanjutkan
            nomor, iccid4, catatan = hasil
            jika nomor == 'HILANG_ICCID':
                salah.append(baris + ' - ICCID kurang, tambah 4 digit terakhir')
                lanjutkan
        provider = cek_provider(nomor)
        jika bukan penyedia:
            salah.append(baris + ' - nomor tidak dikenal')
            lanjutkan
        jika penyedia == 'TSEL':
            tsel.append(baris + '- TSEL tidak dilayani')
            lanjutkan
        simpan_list(user.id, username, nomor, iccid4, provider)
        ok.append((nomor, iccid4, provider))
        jika catatan:
            dibetulkan.append(catatan)
    jika tidak oke dan tidak salah dan tidak tsel:
        kembali
    balasan = []
    tombol = Tidak ada
    jika oke:
        hitung = {}
        untuk _, _, p di ok:
            hitung[p] = hitung.dapatkan(p, 0) + 1
        ringkas = ', '.join(f'{p} {j} PCS' for p, j in hitung.items())
        balasan.append(tebal('LIST DITERIMA') + f' - {len(ok)} PCS ({ringkas})')
        balasan.append(tebal('HARAP BERSABAR'))
        balasan.append(tebal('ORDERAN ANDA DIPROSES'))
        tombol = TOMBOL_SUKSES
    jika dibetulkan:
        balasan.append('OTOMATIS DIBETULKAN:')
        balasan.extend(dibetulkan[:10])
    jika tsel:
        balasan.append('TSEL TIDAK DILAYANI:')
        balasan.extend(tsel[:10])
    jika salah:
        balasan.append('FORMAT SALAH:')
        balasan.extend(salah[:10])
        balasan.append('Format: NOMOR SPASI 4 ICCID TERAKHIR')
        balasan.append('Kontak: 0857******* 6479')
    tunggu kirim_mengetik(msg, NL.join(balasan), reply_markup=tombol)

async def bot_masuk_grup(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    jika tidak ada pesan atau tidak ada pesan.anggota_obrolan_baru:
        kembali
    saya = await context.bot.get_me()
    untuk setiap m dalam pesan_anggota_obrolan_baru:
        jika m.id == me.id:
            tunggu kirim_mengetik(pesan, SAPAAAN, reply_markup=KEYBOARD)
            kembali

def main():
    jika bukan TOKEN:
        raise SystemExit('TOKEN_LIST kosong di Railway Variables - isi pake token bot baru dari @Botfather')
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

jika __name__ == '__main__':
    main()
