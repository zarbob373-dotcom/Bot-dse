# BOT LIST DSE - v62 TOP UP SALDO
# Alur: REGISTRASI -> Pilih Provider -> Berapa PCS -> Cek Pembayaran -> TOP UP SALDO -> Kirim List
# Deploy: Procfile -> worker: python bot_list_v62.py
# Token via env BOT_TOKEN
import os, re, json, logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, MessageHandler, ContextTypes, ConversationHandler, filters

VERSION = "BOT LIST DSE v66"
logging.basicConfig(level=logging.INFO)

HARGA = {"ISAT": 4500, "TRI": 4500, "XL/AXIS": 5000, "SMARTFREN": 4500}
DANA = "089673476666"
ADMIN_ID = int(os.getenv("ADMIN_ID", "8024668838"))
QRIS_FILE = "qris_dse.jpg"
SALDO_FILE = "saldo.json"
ORDERS_FILE = "orders.json"
PENDING_FILE = "sukses_pending.json"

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

def load_orders():
    try:
        with open(ORDERS_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

def save_order(uid, order):
    data = load_orders()
    data[str(uid)] = order
    with open(ORDERS_FILE, "w") as f:
        json.dump(data, f)

def pop_order(uid):
    data = load_orders()
    order = data.pop(str(uid), None)
    with open(ORDERS_FILE, "w") as f:
        json.dump(data, f)
    return order

def load_pending():
    try:
        with open(PENDING_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

def save_pending(data):
    with open(PENDING_FILE, "w") as f:
        json.dump(data, f)

def set_pending(admin_id, data):
    d = load_pending()
    d[str(admin_id)] = data
    save_pending(d)

def pop_pending(admin_id):
    d = load_pending()
    p = d.pop(str(admin_id), None)
    save_pending(d)
    return p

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

def normal_provider(raw):
    if not raw:
        return None
    p = raw.upper().strip().replace("XL-AXIS", "XL/AXIS").replace("INDOSAT", "ISAT")
    if p in ("ISAT", "TRI", "XL", "AXIS", "XL/AXIS", "SMARTFREN"):
        return "XL/AXIS" if p in ("XL", "AXIS") else p
    return None

def parse_sukses_target(update, ctx):
    uid, provider, jumlah = None, None, None
    if ctx.args:
        try:
            uid = int(re.sub(r"\D", "", ctx.args[0]))
            if len(ctx.args) >= 2:
                jumlah = int(re.sub(r"\D", "", ctx.args[1]))
            if len(ctx.args) >= 3:
                provider = normal_provider(ctx.args[2])
        except Exception:
            uid = None
    elif update.message.reply_to_message and update.message.reply_to_message.text:
        t = update.message.reply_to_message.text
        m_id = re.search(r"ID:\s*(\d+)", t)
        m_prov = re.search(r"Provider:\s*([^\n]+)", t)
        m_pcs = re.search(r"PCS:\s*(\d+)", t)
        if m_id:
            uid = int(m_id.group(1))
        if m_prov:
            provider = normal_provider(m_prov.group(1))
        if m_pcs:
            jumlah = int(m_pcs.group(1))
    return uid, provider, jumlah

async def kirim_sukses(update, ctx, uid, provider, jumlah):
    # Potong saldo sesuai PCS sukses dari admin, lalu infokan ke member.
    total, h = total_harga(provider, jumlah)
    saldo = get_saldo(uid)
    potong = min(saldo, total)
    if potong > 0:
        add_saldo(uid, -potong)
    sisa = get_saldo(uid)
    pop_order(uid)
    try:
        await ctx.bot.send_message(uid,
            f"PENGERJAAN SUKSES ✅\n"
            f"Provider: {provider} | PCS sukses: {jumlah}\n"
            f"Saldo terpotong: {rupiah(potong)}\n"
            f"Sisa saldo: {rupiah(sisa)}\n\n"
            f"HARAP LAKUKAN PENGECEKAN ULANG\n\nTERIMA KASIH 🙏")
    except Exception as e:
        logging.warning("notify sukses: %s", e)
    lap = (f"SUKSES TERKIRIM ke {uid}\n"
           f"Provider: {provider} | {jumlah} PCS x {rupiah(h)} = {rupiah(total)}\n"
           f"Saldo terpotong: {rupiah(potong)} | Sisa saldo: {rupiah(sisa)}")
    if total - potong > 0:
        lap += f"\n⚠️ SALDO KURANG {rupiah(total - potong)} — minta member top up."
    await update.message.reply_text(lap)

async def sukses(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # /sukses -> bot tanya ke admin berapa PCS yang sukses,
    # lalu potong saldo sesuai PCS itu dan infokan ke member.
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Hanya admin yang bisa pakai /sukses.")
        return
    uid, provider, jumlah = parse_sukses_target(update, ctx)
    if uid and provider and jumlah:
        await kirim_sukses(update, ctx, uid, provider, jumlah)
        return
    if not uid:
        set_pending(ADMIN_ID, {"step": "id"})
        await update.message.reply_text("ID member yang pengerjaannya sukses?\nKetik ID-nya saja. Contoh: 8024668838\nKetik /batal untuk batal.")
        return
    order = load_orders().get(str(uid)) or {}
    if not provider:
        provider = order.get("provider")
    if not provider:
        set_pending(ADMIN_ID, {"step": "provider", "uid": uid})
        await update.message.reply_text(f"Provider member {uid} apa?\nKetik: ISAT / TRI / XL / AXIS / SMARTFREN")
        return
    set_pending(ADMIN_ID, {"step": "pcs", "uid": uid, "provider": provider})
    await update.message.reply_text(
        f"Berapa PCS yang SUKSES untuk member {uid} ({provider})?\n"
        f"Ketik angkanya saja. Contoh: 12\nKetik /batal untuk batal.")

async def kosongkan(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # Admin: /kosongkan <id_user> -> bot minta konfirmasi, lalu saldo member jadi Rp0.
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Hanya admin yang bisa pakai /kosongkan.")
        return
    uid = None
    if ctx.args:
        try:
            uid = int(re.sub(r"\D", "", ctx.args[0]))
        except Exception:
            uid = None
    elif update.message.reply_to_message and update.message.reply_to_message.text:
        m_id = re.search(r"ID:\s*(\d+)", update.message.reply_to_message.text)
        if m_id:
            uid = int(m_id.group(1))
    if not uid:
        set_pending(ADMIN_ID, {"step": "kosongkan_id"})
        await update.message.reply_text("Saldo member mana yang mau dikosongkan?\nKetik ID-nya saja. Contoh: 8024668838\nKetik /batal untuk batal.")
        return
    saldo = get_saldo(uid)
    set_pending(ADMIN_ID, {"step": "kosongkan_confirm", "uid": uid, "saldo": saldo})
    await update.message.reply_text(
        f"Yakin kosongkan saldo member {uid}?\nSaldo sekarang: {rupiah(saldo)} -> jadi Rp0\n\nKetik YA untuk lanjut, atau /batal untuk batal.")

async def batal_sukses(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user.id != ADMIN_ID:
        return
    if pop_pending(ADMIN_ID):
        await update.message.reply_text("Dibatalkan. /sukses tidak jadi diproses.")
    else:
        await update.message.reply_text("Tidak ada /sukses yang sedang berjalan.")

class PendingSuksesFilter(MessageFilter):
    def filter(self, message):
        return message.from_user and message.from_user.id == ADMIN_ID and str(ADMIN_ID) in load_pending()

async def jawab_sukses(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # Admin menjawab pertanyaan bot saat /sukses (ID / provider / jumlah PCS).
    p = load_pending().get(str(ADMIN_ID))
    if not p:
        return
    text = update.message.text.strip()
    step = p.get("step")
    if step == "kosongkan_id":
        try:
            uid = int(re.sub(r"\D", "", text))
            if uid <= 0:
                raise ValueError
        except Exception:
            await update.message.reply_text("ID harus angka. Ketik ID member-nya saja. Contoh: 8024668838")
            return
        saldo = get_saldo(uid)
        set_pending(ADMIN_ID, {"step": "kosongkan_confirm", "uid": uid, "saldo": saldo})
        await update.message.reply_text(
            f"Yakin kosongkan saldo member {uid}?\nSaldo sekarang: {rupiah(saldo)} -> jadi Rp0\n\nKetik YA untuk lanjut, atau /batal untuk batal.")
        return
    if step == "kosongkan_confirm":
        if text.upper() in ("YA", "Y", "YES", "OK"):
            uid = p["uid"]
            saldo = get_saldo(uid)
            pop_pending(ADMIN_ID)
            if saldo > 0:
                add_saldo(uid, -saldo)
            try:
                await ctx.bot.send_message(uid,
                    f"SALDO DIKOSONGKAN ⚠️\nSaldo Anda sekarang: Rp0\n\nHubungi admin untuk info lebih lanjut.")
            except Exception as e:
                logging.warning("notify kosongkan: %s", e)
            await update.message.reply_text(
                f"Saldo member {uid} sudah dikosongkan.\nSebelumnya: {rupiah(saldo)} -> sekarang: Rp0")
        elif text.upper() in ("TIDAK", "TIDAK JADI", "BATAL", "NGGAK", "NGGAK JADI"):
            pop_pending(ADMIN_ID)
            await update.message.reply_text("Dibatalkan. Saldo member tidak berubah.")
        else:
            await update.message.reply_text("Ketik YA untuk kosongkan saldo, atau /batal untuk batal.")
        return
    if step == "id":
        try:
            uid = int(re.sub(r"\D", "", text))
            if uid <= 0:
                raise ValueError
        except Exception:
            await update.message.reply_text("ID harus angka. Ketik ID member-nya saja. Contoh: 8024668838")
            return
        order = load_orders().get(str(uid)) or {}
        provider = order.get("provider")
        if provider:
            set_pending(ADMIN_ID, {"step": "pcs", "uid": uid, "provider": provider})
            await update.message.reply_text(
                f"Berapa PCS yang SUKSES untuk member {uid} ({provider})?\nKetik angkanya saja. Contoh: 12")
        else:
            set_pending(ADMIN_ID, {"step": "provider", "uid": uid})
            await update.message.reply_text(f"Provider member {uid} apa?\nKetik: ISAT / TRI / XL / AXIS / SMARTFREN")
        return
    if step == "provider":
        provider = normal_provider(text)
        if not provider:
            await update.message.reply_text("Provider tidak dikenal / ditolak. Ketik salah satu: ISAT / TRI / XL / AXIS / SMARTFREN")
            return
        set_pending(ADMIN_ID, {"step": "pcs", "uid": p["uid"], "provider": provider})
        await update.message.reply_text(
            f"Berapa PCS yang SUKSES untuk member {p['uid']} ({provider})?\nKetik angkanya saja. Contoh: 12")
        return
    if step == "pcs":
        try:
            jumlah = int(re.sub(r"\D", "", text))
            if jumlah <= 0:
                raise ValueError
        except Exception:
            await update.message.reply_text("Ketik angka PCS-nya saja. Contoh: 12")
            return
        pop_pending(ADMIN_ID)
        await kirim_sukses(update, ctx, p["uid"], p["provider"], jumlah)
        return

async def tambah(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # Admin: /tambah <id_user> <nominal> — tambah saldo member setelah bukti top up dicek
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Hanya admin.")
        return
    try:
        uid = int(re.sub(r"\D", "", ctx.args[0]))
        # Terima semua format nominal: 54000, 54.000, 54,000, Rp54.000
        nominal = int(re.sub(r"\D", "", "".join(ctx.args[1:])))
        if nominal <= 0:
            raise ValueError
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
                f"SALDO ANDA: {rupiah(saldo)}\n\n✅ SALDO CUKUP, silahkan kirim list (saldo terpotong saat /sukses):")
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ KIRIM LIST", callback_data="potong")],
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
        # Saldo TIDAK dipotong di sini — baru terpotong saat admin /sukses,
        # sesuai jumlah list yang benar-benar dikerjakan per PCS.
        ctx.user_data["terpotong"] = True
        await q.edit_message_text(
            f"SALDO CUKUP: {rupiah(get_saldo(uid))}\nPerkiraan total: {rupiah(total)}\nSaldo akan terpotong saat pengerjaan sukses.\n\nSILAHKAN KIRIM LIST ANDA\n\nFORMAT:\nNOMOR SPASI 4 ICCID TERAKHIR\nContoh:\n0857******* 6479\n\nSatu nomor per baris.")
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
    save_order(u.id, {"provider": provider, "pcs": pcs, "total": ctx.user_data["total"], "name": u.full_name})
    try:
        await ctx.bot.send_message(ADMIN_ID,
            f"ORDER BARU (SALDO)\nDari: {u.full_name} (@{u.username}) | ID: {u.id}\nProvider: {provider}\nPCS: {pcs}\nTotal: {rupiah(ctx.user_data['total'])} (terpotong saat /sukses)\n\nLIST:\n" + "\n".join(ok))
    except Exception as e:
        logging.warning("admin notify: %s", e)
    await update.message.reply_text("LIST DITERIMA ✅\n\nORDER MENUNGGU PENGERJAAN\nSALDO AKAN TERPOTONG SAAT PENGERJAAN SUKSES\nTERIMA KASIH 🙏")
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
    app.add_handler(CommandHandler("kosongkan", kosongkan))
    app.add_handler(CommandHandler("batal", batal_sukses), group=-1)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & PendingSuksesFilter(), jawab_sukses), group=-1)
    app.add_handler(CommandHandler("tambah", tambah))
    app.add_handler(CommandHandler("saldo", saldo_cmd))
    app.run_polling()

if __name__ == "__main__":
    main()
