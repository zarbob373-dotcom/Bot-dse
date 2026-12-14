# BOT LIST DSE - v62 TOP UP SALDO
# Alur: REGISTRASI -> Pilih Provider -> Berapa PCS -> Cek Pembayaran -> TOP UP SALDO -> Kirim List
# Deploy: Procfile -> worker: python bot_list_v62.py
# Token via env BOT_TOKEN
import os, re, json, logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, ContextTypes, ConversationHandler, filters

VERSION = "BOT LIST DSE v62"
logging.basicConfig(level=logging.INFO)

HARGA = {"ISAT": 4500, "TRI": 4500, "XL/AXIS": 5000, "SMARTFREN": 4500}
DANA = "089673476666"
ADMIN_ID = int(os.getenv("ADMIN_ID", "8024668838"))
QRIS_FILE = "qris_dse.jpg"
SALDO_FILE = "saldo.json"

MENU, PROVIDER, PCS, CEK, TOPUP, KIRIM = range(6)

def rupiah(n):
    return f"Rp{n:,}".replace(",", ".")

def total_harga(provider, pcs):
    h = HARGA[provider]
    if pcs >= 50:
        h -= 500
    return h * pcs, h

# ---------- SALDO ----------
def load_saldo():
    try:
        with open(SALDO_FILE) as f:
            return {str(k): int(v) for k, v in json.load(f).items()}
    except Exception:
        return {}

def save_saldo(data):
    with open(SALDO_FILE, "w") as f:
        json.dump(data, f)

def get_saldo(uid):
    return load_saldo().get(str(uid), 0)

def add_saldo(uid, nominal):
    data = load_saldo()
    data[str(uid)] = data.get(str(uid), 0) + nominal
    save_saldo(data)
    return data[str(uid)]

# ---------- KEYBOARDS ----------
def menu_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📝 REGISTRASI", callback_data="registrasi")],
        [InlineKeyboardButton("💰 CEK HARGA", callback_data="harga"),
         InlineKeyboardButton("🎁 PROMO", callback_data="promo")],
        [InlineKeyboardButton("🕐 JAM KERJA", callback_data="jam"),
         InlineKeyboardButton("💳 SALDO SAYA", callback_data="saldo")],
    ])

def provider_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🟡 ISAT", callback_data="prov_ISAT"),
         InlineKeyboardButton("🟢 TRI", callback_data="prov_TRI")],
        [InlineKeyboardButton("🔵 XL / AXIS", callback_data="prov_XL/AXIS"),
         InlineKeyboardButton("🟣 SMARTFREN", callback_data="prov_SMARTFREN")],
        [InlineKeyboardButton("⬅️ KEMBALI", callback_data="menu")],
    ])

def back_kb():
    return InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ KEMBALI", callback_data="menu")]])

# ---------- BASIC ----------
async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data.clear()
    await update.message.reply_text(
        "SELAMAT DATANG DI BOT LIST DSE\n\nSilahkan pilih menu di bawah:",
        reply_markup=menu_kb())
    return MENU

async def versi(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(VERSION)
    return ConversationHandler.END

async def sukses(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Hanya admin yang bisa pakai /sukses.")
        return
    text = "PENGERJAAN SUKSES ✅\nHARAP LAKUKAN PENGECEKAN ULANG\n\nTERIMA KASIH 🙏"
    if update.message.reply_to_message:
        await update.message.reply_to_message.reply_text(text)
    else:
        await update.message.reply_text(text)

async def tambah(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # Admin: /tambah <id_user> <nominal> — tambah saldo member setelah bukti top up dicek
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Hanya admin.")
        return
    try:
        uid, nominal = int(ctx.args[0]), int(ctx.args[1])
    except Exception:
        await update.message.reply_text("Format: /tambah <id_user> <nominal>\nContoh: /tambah 123456789 50000")
        return
    baru = add_saldo(uid, nominal)
    await update.message.reply_text(f"Saldo user {uid} ditambah {rupiah(nominal)}.\nSaldo sekarang: {rupiah(baru)}")
    try:
        await ctx.bot.send_message(uid, f"TOP UP BERHASIL ✅\nSaldo bertambah {rupiah(nominal)}.\nSaldo sekarang: {rupiah(baru)}\n\nSilahkan lanjutkan order di bot.")
    except Exception as e:
        logging.warning("notify topup: %s", e)

async def saldo_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if ctx.args and update.effective_user.id == ADMIN_ID:
        try:
            uid = int(ctx.args[0])
        except Exception:
            await update.message.reply_text("Format: /saldo <id_user>")
            return
    else:
        uid = update.effective_user.id
    await update.message.reply_text(f"Saldo: {rupiah(get_saldo(uid))}")

async def menu_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    if q.data == "menu":
        await q.edit_message_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb())
        return MENU
    if q.data == "registrasi":
        await q.edit_message_text("SILAHKAN PILIH PROVIDER:", reply_markup=provider_kb())
        return PROVIDER
    if q.data == "harga":
        await q.edit_message_text("HARGA:\nSMARTFREN - 4.500\nINDOSAT - 4.500\nTRI - 4.500\nXL / AXIS - 5.000", reply_markup=back_kb())
        return MENU
    if q.data == "promo":
        await q.edit_message_text("PROMO:\nPER 50 PCS POTONGAN 500 RUPIAH / PCS", reply_markup=back_kb())
        return MENU
    if q.data == "jam":
        await q.edit_message_text("JAM KERJA:\n08:00 - 00:00 WIB", reply_markup=back_kb())
        return MENU
    if q.data == "saldo":
        await q.edit_message_text(f"SALDO ANDA: {rupiah(get_saldo(q.from_user.id))}\n\nTop up ke DANA {DANA} atau scan QRIS, lalu kirim bukti ke admin.", reply_markup=back_kb())
        return MENU

async def provider_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    if q.data == "menu":
        await q.edit_message_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb())
        return MENU
    ctx.user_data["provider"] = q.data.replace("prov_", "")
    await q.edit_message_text(
        f"PROVIDER: {ctx.user_data['provider']}\n\nBERAPA PCS YANG MAU DIDAFTARKAN?\nKetik angka saja, contoh: 10",
        reply_markup=back_kb())
    return PCS

async def pcs_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    txt = update.message.text.strip()
    if not txt.isdigit() or int(txt) <= 0:
        await update.message.reply_text("Ketik angka PCS saja, contoh: 10")
        return PCS
    pcs = int(txt)
    ctx.user_data["pcs"] = pcs
    provider = ctx.user_data["provider"]
    total, h = total_harga(provider, pcs)
    ctx.user_data["total"] = total
    promo = "\nPROMO AKTIF: POTONGAN 500 / PCS" if pcs >= 50 else ""
    await update.message.reply_text(
        f"RINCIAN ORDER:\nPROVIDER: {provider}\nPCS: {pcs}\nHARGA / PCS: {rupiah(h)}{promo}\nTOTAL: {rupiah(total)}\nSALDO ANDA: {rupiah(get_saldo(update.effective_user.id))}\n\nSilahkan cek pembayaran:",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🧾 CEK PEMBAYARAN", callback_data="cek")],
            [InlineKeyboardButton("⬅️ KEMBALI", callback_data="menu")],
        ]))
    return CEK

async def cek_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    if q.data == "menu":
        await q.edit_message_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb())
        return MENU
    provider, pcs, total = ctx.user_data["provider"], ctx.user_data["pcs"], ctx.user_data["total"]
    saldo = get_saldo(q.from_user.id)
    await q.edit_message_text(
        f"CEK PEMBAYARAN:\nPROVIDER: {provider}\nPCS: {pcs}\nTOTAL: {rupiah(total)}\nSALDO ANDA: {rupiah(saldo)}\n\nLanjutkan ke top up saldo:",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("💰 TOP UP SALDO", callback_data="topup")],
            [InlineKeyboardButton("⬅️ KEMBALI", callback_data="menu")],
        ]))
    return TOPUP

# ---------- TOP UP SALDO ----------
async def topup_screen(msg, uid, ctx, edit=True):
    provider, pcs, total = ctx.user_data["provider"], ctx.user_data["pcs"], ctx.user_data["total"]
    saldo = get_saldo(uid)
    kurang = total - saldo
    if saldo >= total:
        text = (f"TOP UP SALDO:\nPROVIDER: {provider}\nPCS: {pcs}\nTOTAL: {rupiah(total)}\n"
                f"SALDO ANDA: {rupiah(saldo)}\n\n✅ SALDO CUKUP, silahkan potong saldo:")
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ POTONG SALDO & KIRIM LIST", callback_data="potong")],
            [InlineKeyboardButton("⬅️ KEMBALI", callback_data="menu")],
        ])
    else:
        text = (f"TOP UP SALDO:\nPROVIDER: {provider}\nPCS: {pcs}\nTOTAL: {rupiah(total)}\n"
                f"SALDO ANDA: {rupiah(saldo)}\nKURANG: {rupiah(kurang)}\n\n"
                f"Top up ke DANA {DANA} atau scan QRIS di bawah.\nLalu kirim bukti transfer di sini.")
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("📸 KIRIM BUKTI TOP UP", callback_data="bukti")],
            [InlineKeyboardButton("🔄 CEK SALDO LAGI", callback_data="topup")],
            [InlineKeyboardButton("⬅️ KEMBALI", callback_data="menu")],
        ])
    if edit:
        await msg.edit_message_text(text, reply_markup=kb)
    else:
        await msg.reply_text(text, reply_markup=kb)

async def topup_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query; await q.answer()
    if q.data == "menu":
        await q.edit_message_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb())
        return MENU
    if q.data == "bukti":
        await q.edit_message_text("SILAHKAN KIRIM FOTO BUKTI TRANSFER TOP UP DI SINI.\nAdmin akan cek dan menambah saldo Anda.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ KEMBALI", callback_data="menu")]]))
        return TOPUP
    if q.data == "potong":
        provider, pcs, total = ctx.user_data["provider"], ctx.user_data["pcs"], ctx.user_data["total"]
        uid = q.from_user.id
        if get_saldo(uid) < total:
            await topup_screen(q, uid, ctx)
            return TOPUP
        add_saldo(uid, -total)
        ctx.user_data["terpotong"] = True
        await q.edit_message_text(
            f"SALDO TERPOTONG {rupiah(total)}\nSisa saldo: {rupiah(get_saldo(uid))}\n\nSILAHKAN KIRIM LIST ANDA\n\nFORMAT:\nNOMOR SPASI 4 ICCID TERAKHIR\nContoh:\n0857******* 6479\n\nSatu nomor per baris.")
        return KIRIM
    if q.data == "topup":
        # Tampilkan QRIS + layar top up
        try:
            with open(QRIS_FILE, "rb") as f:
                await q.message.reply_photo(photo=f, caption=f"Scan QRIS ini atau transfer ke DANA {DANA} untuk top up saldo.")
        except FileNotFoundError:
            pass
        await topup_screen(q, q.from_user.id, ctx)
        return TOPUP

async def bukti_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    kurang = ctx.user_data.get("total", 0) - get_saldo(u.id)
    try:
        await ctx.bot.send_photo(ADMIN_ID, update.message.photo[-1].file_id,
            caption=f"BUKTI TOP UP\nDari: {u.full_name} (@{u.username}) | ID: {u.id}\n"
                    f"Order: {ctx.user_data.get('provider')} {ctx.user_data.get('pcs')} PCS\n"
                    f"Kurang: {rupiah(max(kurang, 0))}\n\n"
                    f"Konfirmasi dengan:\n/tambah {u.id} <nominal>")
    except Exception as e:
        logging.warning("forward bukti: %s", e)
    await update.message.reply_text("Bukti top up diteruskan ke admin.\nTunggu konfirmasi, lalu tekan CEK SALDO LAGI.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔄 CEK SALDO LAGI", callback_data="topup")]]))
    return TOPUP

# ---------- KIRIM LIST ----------
def valid_list(text, provider):
    lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
    ok, bad = [], []
    pref = {"ISAT": ("0814","0815","0816","0855","0856","0857","0858"),
            "TRI": ("0895","0896","0897","0898","0899"),
            "XL/AXIS": ("0817","0818","0819","0859","0877","0878","0838","0831","0832","0833"),
            "SMARTFREN": ("0881","0882","0883","0884","0885","0886","0887","0888","0889")}
    for l in lines:
        m = re.fullmatch(r"(08\d{8,11})\s+(\d{4})", l)
        if not m or not any(m.group(1).startswith(p) for p in pref.get(provider, ())):
            bad.append(l); continue
        ok.append(l)
    return ok, bad

async def list_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    provider, pcs = ctx.user_data.get("provider"), ctx.user_data.get("pcs")
    if not provider or not ctx.user_data.get("terpotong"):
        await update.message.reply_text("Saldo belum terpotong. Silahkan mulai dari /start dulu.")
        return ConversationHandler.END
    ok, bad = valid_list(update.message.text, provider)
    if bad:
        await update.message.reply_text("LIST DITOLAK, FORMAT SALAH:\n" + "\n".join(bad) + "\n\nKirim ulang list yang benar.")
        return KIRIM
    if len(ok) != pcs:
        await update.message.reply_text(f"JUMLAH LIST ({len(ok)}) TIDAK SAMA DENGAN PCS ({pcs}). Kirim ulang {pcs} nomor.")
        return KIRIM
    u = update.effective_user
    try:
        await ctx.bot.send_message(ADMIN_ID,
            f"ORDER BARU (SALDO)\nDari: {u.full_name} (@{u.username}) | ID: {u.id}\nProvider: {provider}\nPCS: {pcs}\nTotal: {rupiah(ctx.user_data['total'])} (sudah terpotong)\n\nLIST:\n" + "\n".join(ok))
    except Exception as e:
        logging.warning("admin notify: %s", e)
    await update.message.reply_text("LIST DITERIMA ✅\n\nSALDO SUDAH TERPOTONG\nORDERAN AKAN DIPROSES\nTERIMA KASIH 🙏")
    return ConversationHandler.END

async def cancel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Dibatalkan. Ketik /start untuk mulai lagi.")
    return ConversationHandler.END

def main():
    async def post_init(app):
        await app.bot.set_my_commands([
            BotCommand("start", "Mulai bot"),
            BotCommand("versi", "Cek versi bot"),
            BotCommand("sukses", "Kirim pesan pengerjaan sukses (admin)"),
            BotCommand("saldo", "Cek saldo"),
        ])
    app = Application.builder().token(os.environ["BOT_TOKEN"]).post_init(post_init).build()
    conv = ConversationHandler(
        entry_points=[CommandHandler("start", start)],
        states={
            MENU: [CallbackQueryHandler(menu_cb)],
            PROVIDER: [CallbackQueryHandler(provider_cb)],
            PCS: [MessageHandler(filters.TEXT & ~filters.COMMAND, pcs_msg),
                  CallbackQueryHandler(menu_cb, pattern="^menu$")],
            CEK: [CallbackQueryHandler(cek_cb)],
            TOPUP: [CallbackQueryHandler(topup_cb),
                    MessageHandler(filters.PHOTO, bukti_photo)],
            KIRIM: [MessageHandler(filters.TEXT & ~filters.COMMAND, list_msg)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
        allow_reentry=True)
    app.add_handler(conv)
    app.add_handler(CommandHandler("versi", versi))
    app.add_handler(CommandHandler("sukses", sukses))
    app.add_handler(CommandHandler("tambah", tambah))
    app.add_handler(CommandHandler("saldo", saldo_cmd))
    app.run_polling()

if __name__ == "__main__":
    main()
