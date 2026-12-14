# BOT LIST DSE - v62 TOP UP SALDO
# Alur: REGISTRASI -> Pilih Provider -> Berapa PCS -> Cek Pembayaran -> TOP UP SALDO -> Kirim List
# Deploy: Procfile -> worker: python bot_list_v62.py
# Token via env BOT_TOKEN
import os, re, json, logging
from telegram import Update, ReplyKeyboardMarkup, KeyboardButton, BotCommand
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, ConversationHandler, filters, PicklePersistence, CallbackQueryHandler

VERSION = "BOT LIST DSE v79"
logging.basicConfig(level=logging.INFO)

HARGA = {"ISAT": 4500, "TRI": 4500, "XL/AXIS": 5000, "SMARTFREN": 4500}
DANA = "089673476666"
ADMIN_ID = int(os.getenv("ADMIN_ID", "8024668838"))
QRIS_FILE = "qris_dse.jpg"
SALDO_FILE = "saldo.json"
ORDERS_FILE = "orders.json"
PENDING_FILE = "sukses_pending.json"

MENU, PROVIDER, PCS, CEK, TOPUP, KIRIM, TAMBAH, NOMINAL, ULANG = range(9)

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
            data = json.load(f)
    except Exception:
        return {}
    # Migrasi format lama (1 order) ke format baru (list order)
    for k, v in list(data.items()):
        if isinstance(v, dict):
            data[k] = [v]
    return data

def save_order(uid, order):
    data = load_orders()
    data.setdefault(str(uid), []).append(order)
    with open(ORDERS_FILE, "w") as f:
        json.dump(data, f)

def get_orders(uid):
    return load_orders().get(str(uid), [])

def find_order(uid, provider):
    for o in get_orders(uid):
        if o.get("provider") == provider:
            return o
    return None

def pop_order(uid, provider=None):
    data = load_orders()
    lst = data.get(str(uid), [])
    if not lst:
        return None
    if provider is None:
        order = lst.pop(0)
    else:
        order = None
        for i, o in enumerate(lst):
            if o.get("provider") == provider:
                order = lst.pop(i)
                break
    if lst:
        data[str(uid)] = lst
    else:
        data.pop(str(uid), None)
    with open(ORDERS_FILE, "w") as f:
        json.dump(data, f)
    return order

RIWAYAT_FILE = "riwayat_list.json"

def load_riwayat():
    try:
        with open(RIWAYAT_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

def tambah_riwayat(uid, provider, lst):
    data = load_riwayat()
    data.setdefault(str(uid), []).append({"provider": provider, "list": lst})
    with open(RIWAYAT_FILE, "w") as f:
        json.dump(data, f)

def cek_list_pernah_dilist(uid, lines):
    # Cocok kalau SALAH SATU nomor ATAU SALAH SATU ICCID sama dengan list lama.
    nums = {re.sub(r"\D", "", l.split()[0]) for l in lines if l.split()}
    icc = {re.sub(r"\D", "", l.split()[1]) for l in lines if len(l.split()) > 1}
    for e in load_riwayat().get(str(uid), []):
        old_nums = {re.sub(r"\D", "", l.split()[0]) for l in e["list"] if l.split()}
        old_icc = {re.sub(r"\D", "", l.split()[1]) for l in e["list"] if len(l.split()) > 1}
        if (nums & old_nums) or (icc & old_icc):
            return e["provider"]
    return None

def rincian_items(ctx):
    items = ctx.user_data.get("items", [])
    baris = []
    for it in items:
        baris.append(f"{it['provider']} {it['pcs']} PCS = {rupiah(it['total'])}")
    return "\n".join(baris)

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

# ---------- KEYBOARDS (tombol di bawah kolom ketik) ----------
def rk(rows):
    return ReplyKeyboardMarkup([[KeyboardButton(b) for b in r] for r in rows], resize_keyboard=True)

def menu_kb():
    return rk([["📝 REGISTRASI", "💰 CEK HARGA"],
               ["🎁 PROMO", "🕐 JAM KERJA"],
               ["💳 SALDO SAYA", "📋 CARA LIST"],
               ["🆘 BANTUAN", "🔁 KIRIM ULANG"],
               ["🏠 MENU"]])

def provider_kb():
    return rk([["🟡 ISAT", "🟢 TRI"], ["🔵 XL / AXIS", "🟣 SMARTFREN"], ["⬅️ KEMBALI", "🏠 MENU"]])

def back_kb():
    return rk([["⬅️ KEMBALI", "🏠 MENU"]])

def cek_kb():
    return rk([["🧾 CEK PEMBAYARAN"], ["⬅️ KEMBALI", "🏠 MENU"]])

def topup_kb():
    return rk([["💰 TOP UP SALDO"], ["⬅️ KEMBALI", "🏠 MENU"]])

def kirim_kb():
    return rk([["✅ KIRIM LIST"], ["⬅️ KEMBALI", "🏠 MENU"]])

def bukti_kb():
    return rk([["📸 KIRIM BUKTI TOP UP", "🔄 CEK SALDO LAGI"], ["⬅️ KEMBALI", "🏠 MENU"]])

PROV_BTN = {"🟡 ISAT": "ISAT", "🟢 TRI": "TRI", "🔵 XL / AXIS": "XL/AXIS", "🟣 SMARTFREN": "SMARTFREN"}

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
    p = raw.upper().strip()
    p = re.sub(r"[^A-Z0-9/ ]", " ", p)  # buang emoji & simbol tombol
    p = re.sub(r"\s+", " ", p).strip()
    p = p.replace("XL-AXIS", "XL/AXIS").replace("XL AXIS", "XL/AXIS").replace("INDOSAT", "ISAT")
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

async def proses_sukses(update, ctx, uid, provider, jumlah_sukses):
    # 1. Hitung sukses & gagal dari total order.
    # 2. Kalau ada yang gagal, admin harus kembalikan nominal gagal ke member dulu,
    #    lalu klik SUDAH DIKEMBALIKAN -> baru bot potong saldo otomatis.
    o = find_order(uid, provider)
    total_pcs = o.get("pcs") if o else jumlah_sukses
    sukses_nominal, h = total_harga(provider, jumlah_sukses)
    gagal_pcs = max(0, total_pcs - jumlah_sukses)
    gagal_nominal, _ = total_harga(provider, gagal_pcs)
    total, _ = total_harga(provider, total_pcs)
    if gagal_nominal > 0:
        set_pending(ADMIN_ID, {"step": "sukses_nominal", "uid": uid, "provider": provider,
                               "jumlah_sukses": jumlah_sukses, "sukses_nominal": sukses_nominal,
                               "gagal_pcs": gagal_pcs, "gagal_nominal": gagal_nominal, "total": total})
        await update.message.reply_text(
            f"HITUNGAN SUKSES:\nMember: {uid} | Provider: {provider}\n"
            f"PCS sukses: {jumlah_sukses} x {rupiah(h)} = {rupiah(sukses_nominal)}\n"
            f"PCS gagal: {gagal_pcs} x {rupiah(h)} = {rupiah(gagal_nominal)}\n\n"
            f"Berapa NOMINAL GAGAL yang kamu kembalikan ke member?\n"
            f"Ketik angkanya saja. Seharusnya: {gagal_nominal}\nKetik /batal untuk batal.")
        return
    # Tidak ada yang gagal -> langsung potong saldo.
    await potong_sukses(update, ctx, uid, provider, jumlah_sukses, sukses_nominal, 0, 0, total)

async def potong_sukses(update, ctx, uid, provider, jumlah_sukses, sukses_nominal, gagal_pcs, gagal_nominal, total):
    # Potong saldo otomatis (total order) setelah admin mengembalikan nominal gagal.
    saldo = get_saldo(uid)
    potong = min(saldo, total)
    if potong > 0:
        add_saldo(uid, -potong)
    sisa = get_saldo(uid)
    pop_order(uid, provider)
    try:
        await ctx.bot.send_message(uid,
            f"PENGERJAAN SUKSES ✅\n"
            f"Provider: {provider} | PCS sukses: {jumlah_sukses}\n"
            f"Nominal sukses: {rupiah(sukses_nominal)}\n"
            f"Nominal gagal dikembalikan: {rupiah(gagal_nominal)}\n"
            f"Saldo terpotong: {rupiah(potong)}\n"
            f"Sisa saldo: {rupiah(sisa)}\n\n"
            f"⚠️ SILAHKAN PERIKSA STATUS KARTU SATU PER SATU.\n"
            f"Kartu yang NON AKTIF, kirim ulang list-nya dengan tombol KIRIM ULANG di bawah.\n\nTERIMA KASIH 🙏",
            reply_markup=rk([["🔁 KIRIM ULANG"], ["⬅️ KEMBALI", "🏠 MENU"]]))
    except Exception as e:
        logging.warning("notify sukses: %s", e)
    await update.message.reply_text(
        f"SUKSES TERKIRIM ke {uid}\n"
        f"Provider: {provider} | {jumlah_sukses} PCS sukses = {rupiah(sukses_nominal)}\n"
        f"Gagal: {gagal_pcs} PCS = {rupiah(gagal_nominal)} (sudah dikembalikan ke member)\n"
        f"Saldo terpotong: {rupiah(potong)} | Sisa saldo: {rupiah(sisa)}")

async def sukses(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # /sukses -> bot tanya ke admin berapa PCS yang sukses,
    # lalu potong saldo sesuai PCS itu dan infokan ke member.
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Hanya admin yang bisa pakai /sukses.")
        return
    uid, provider, jumlah = parse_sukses_target(update, ctx)
    if uid and provider and jumlah:
        await proses_sukses(update, ctx, uid, provider, jumlah)
        return
    if not uid:
        set_pending(ADMIN_ID, {"step": "id"})
        await update.message.reply_text("ID member yang pengerjaannya sukses?\nKetik ID-nya saja. Contoh: 8024668838\nKetik /batal untuk batal.")
        return
    orders = get_orders(uid)
    if not provider and len(orders) == 1:
        provider = orders[0].get("provider")
    if not provider:
        set_pending(ADMIN_ID, {"step": "provider", "uid": uid})
        await update.message.reply_text(f"Provider member {uid} apa?\nKetik: ISAT / TRI / XL / AXIS / SMARTFREN")
        return
    set_pending(ADMIN_ID, {"step": "pcs", "uid": uid, "provider": provider})
    await update.message.reply_text(
        f"Berapa PCS yang SUKSES untuk member {uid} ({provider})?\n"
        f"Ketik angkanya saja. Contoh: 12\nKetik /batal untuk batal.")

def gagal_kb(nominal):
    return rk([[f"💸 POTONG {rupiah(nominal)}"], ["❌ BATAL"]])

async def tanya_nominal_gagal(update, ctx, uid, provider, gagal_pcs):
    # Bot suruh admin klik nominal pengembalian sisa yang batal.
    nominal, h = total_harga(provider, gagal_pcs)
    set_pending(ADMIN_ID, {"step": "gagal_nominal", "uid": uid, "provider": provider,
                           "gagal_pcs": gagal_pcs, "nominal": nominal})
    await update.message.reply_text(
        f"ORDER BATAL / GAGAL:\nMember: {uid} | Provider: {provider}\n"
        f"PCS batal: {gagal_pcs} x {rupiah(h)} = {rupiah(nominal)}\n\n"
        f"Klik nominal di bawah untuk menghapus saldo member sebesar nominal itu "
        f"(dikembalikan ke admin), atau ❌ BATAL untuk batal.",
        reply_markup=gagal_kb(nominal))

async def gagal(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # /gagal -> bot tanya berapa PCS yang batal, admin klik nominalnya,
    # bot hapus saldo sesuai nominal itu dan infokan ke member.
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Hanya admin yang bisa pakai /gagal.")
        return
    uid, provider, jumlah = parse_sukses_target(update, ctx)
    if uid and provider and jumlah:
        await tanya_nominal_gagal(update, ctx, uid, provider, jumlah)
        return
    if not uid:
        set_pending(ADMIN_ID, {"step": "gagal_id"})
        await update.message.reply_text("Order siapa yang BATAL / GAGAL?\nKetik ID member-nya saja. Contoh: 8024668838\nKetik /batal untuk batal.")
        return
    order = load_orders().get(str(uid)) or {}
    if not provider:
        provider = order.get("provider")
    if not provider:
        set_pending(ADMIN_ID, {"step": "gagal_provider", "uid": uid})
        await update.message.reply_text(f"Provider member {uid} apa?\nKetik: ISAT / TRI / XL / AXIS / SMARTFREN")
        return
    set_pending(ADMIN_ID, {"step": "gagal_pcs", "uid": uid, "provider": provider})
    await update.message.reply_text(
        f"Berapa PCS yang BATAL / GAGAL untuk member {uid} ({provider})?\n"
        f"Ketik angkanya saja. Contoh: 2\nKetik /batal untuk batal.")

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

class PendingSuksesFilter(filters.MessageFilter):
    def filter(self, message):
        return message.from_user and message.from_user.id == ADMIN_ID and str(ADMIN_ID) in load_pending()

async def jawab_sukses(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # Admin menjawab pertanyaan bot saat /sukses (ID / provider / jumlah PCS).
    p = load_pending().get(str(ADMIN_ID))
    if not p:
        return
    text = update.message.text.strip()
    step = p.get("step")
    if step == "gagal_id":
        try:
            uid = int(re.sub(r"\D", "", text))
            if uid <= 0:
                raise ValueError
        except Exception:
            await update.message.reply_text("ID harus angka. Ketik ID member-nya saja. Contoh: 8024668838")
            return
        orders = get_orders(uid)
        provider = orders[0].get("provider") if len(orders) == 1 else None
        if provider:
            set_pending(ADMIN_ID, {"step": "gagal_pcs", "uid": uid, "provider": provider})
            await update.message.reply_text(
                f"Berapa PCS yang BATAL / GAGAL untuk member {uid} ({provider})?\nKetik angkanya saja. Contoh: 2")
        else:
            set_pending(ADMIN_ID, {"step": "gagal_provider", "uid": uid})
            await update.message.reply_text(f"Provider member {uid} apa?\nKetik: ISAT / TRI / XL / AXIS / SMARTFREN")
        return
    if step == "gagal_provider":
        provider = normal_provider(text)
        if not provider:
            await update.message.reply_text("Provider tidak dikenal / ditolak. Ketik salah satu: ISAT / TRI / XL / AXIS / SMARTFREN")
            return
        set_pending(ADMIN_ID, {"step": "gagal_pcs", "uid": p["uid"], "provider": provider})
        await update.message.reply_text(
            f"Berapa PCS yang BATAL / GAGAL untuk member {p['uid']} ({provider})?\nKetik angkanya saja. Contoh: 2")
        return
    if step == "gagal_pcs":
        try:
            jumlah = int(re.sub(r"\D", "", text))
            if jumlah <= 0:
                raise ValueError
        except Exception:
            await update.message.reply_text("Ketik angka PCS-nya saja. Contoh: 2")
            return
        await tanya_nominal_gagal(update, ctx, p["uid"], p["provider"], jumlah)
        return
    if step == "gagal_nominal":
        if text == "❌ BATAL":
            pop_pending(ADMIN_ID)
            await update.message.reply_text("Dibatalkan. Saldo member tidak berubah.")
            return
        if text.startswith("💸 POTONG"):
            uid, provider, gagal_pcs, nominal = p["uid"], p["provider"], p["gagal_pcs"], p["nominal"]
            pop_pending(ADMIN_ID)
            saldo = get_saldo(uid)
            potong = min(saldo, nominal)
            if potong > 0:
                add_saldo(uid, -potong)
            sisa = get_saldo(uid)
            # Kalau semua PCS batal, order selesai -> hapus order tertunda.
            # Kalau sebagian, order tetap tersimpan untuk /sukses sisanya.
            o = find_order(uid, provider)
            if o and gagal_pcs >= o.get("pcs", 0):
                pop_order(uid, provider)
            try:
                await ctx.bot.send_message(uid,
                    f"PENGERJAAN BATAL / GAGAL ⚠️\n"
                    f"Provider: {provider} | PCS batal: {gagal_pcs}\n"
                    f"Saldo terpotong: {rupiah(potong)} (dikembalikan ke admin)\n"
                    f"Sisa saldo: {rupiah(sisa)}\n\nHubungi admin untuk info lebih lanjut.")
            except Exception as e:
                logging.warning("notify gagal: %s", e)
            await update.message.reply_text(
                f"BATAL DIPROSES untuk {uid}\n"
                f"Provider: {provider} | {gagal_pcs} PCS batal\n"
                f"Saldo dihapus: {rupiah(potong)} | Sisa saldo member: {rupiah(sisa)}")
            return
        await update.message.reply_text("Klik tombol nominal di bawah, atau ❌ BATAL untuk batal.",
            reply_markup=gagal_kb(p["nominal"]))
        return
    if step == "sukses_nominal":
        if text == "❌ BATAL":
            pop_pending(ADMIN_ID)
            await update.message.reply_text("Dibatalkan. Saldo member tidak berubah.")
            return
        digits = re.sub(r"\D", "", text)
        if not digits or int(digits) != p["gagal_nominal"]:
            await update.message.reply_text(
                f"Nominal gagal harus {rupiah(p['gagal_nominal'])} ({p['gagal_pcs']} PCS x {rupiah(total_harga(p['provider'], 1)[1])}). "
                "Ketik ulang nominalnya.")
            return
        pop_pending(ADMIN_ID)
        await potong_sukses(update, ctx, p["uid"], p["provider"], p["jumlah_sukses"],
                            p["sukses_nominal"], p["gagal_pcs"], p["gagal_nominal"], p["total"])
        return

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
        orders = get_orders(uid)
        provider = orders[0].get("provider") if len(orders) == 1 else None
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
        await proses_sukses(update, ctx, p["uid"], p["provider"], jumlah)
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

async def id_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    await update.message.reply_text(f"ID Telegram kamu: {u.id}\nNama: {u.full_name}\nUsername: @{u.username}")

async def orderan(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # Admin: /orderan -> semua order tertunda + isi listnya.
    # /orderan <id_user> -> order 1 member saja.
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Hanya admin yang bisa pakai /orderan.")
        return
    orders = load_orders()
    if ctx.args:
        try:
            uid = str(int(re.sub(r"\D", "", ctx.args[0])))
        except Exception:
            await update.message.reply_text("Format: /orderan <id_user>")
            return
        orders = {uid: orders[uid]} if uid in orders else {}
    if not orders:
        await update.message.reply_text("Tidak ada order tertunda.")
        return
    for uid, lst in orders.items():
        for o in lst:
            daftar = "\n".join(o.get("list", [])) or "(isi list tidak tersimpan - order lama)"
            await update.message.reply_text(
                f"ORDER - {o.get('name', '')} | ID: {uid}\n"
                f"Provider: {o.get('provider')} | PCS: {o.get('pcs')} | Total: {rupiah(o.get('total', 0))}\n\n"
                f"LIST:\n{daftar}\n\n"
                f"Proses dengan: /sukses {uid}  atau  /gagal {uid}")

async def menu_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if re.search(r"08\d{8,11}\s+\d{4}", t):
        await update.message.reply_text(
            "Itu kelihatan seperti LIST. Selesaikan order dulu ya:\n"
            "REGISTRASI -> pilih provider + PCS -> top up -> KIRIM LIST -> baru kirim list-nya.",
            reply_markup=menu_kb())
        return MENU
    if t == "⬅️ KEMBALI" or t == "/start":
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb())
        return MENU
    if t == "📝 REGISTRASI":
        await update.message.reply_text("SILAHKAN PILIH PROVIDER:", reply_markup=provider_kb())
        return PROVIDER
    if t == "💰 CEK HARGA":
        await update.message.reply_text("HARGA:\nSMARTFREN - 4.500\nINDOSAT - 4.500\nTRI - 4.500\nXL / AXIS - 5.000", reply_markup=back_kb())
        return MENU
    if t == "🎁 PROMO":
        await update.message.reply_text("PROMO:\nPER 50 PCS POTONGAN 500 RUPIAH / PCS", reply_markup=back_kb())
        return MENU
    if t == "🕐 JAM KERJA":
        await update.message.reply_text("JAM KERJA:\n08:00 - 00:00 WIB", reply_markup=back_kb())
        return MENU
    if t == "📋 CARA LIST":
        await update.message.reply_text(
            "CARA LIST:\nNOMOR SPASI 4 ICCID TERAKHIR\nSatu nomor per baris.\n\nContoh:\n0857******* 6479\n0895******* 1234\n\n"
            "Urutan: REGISTRASI -> pilih provider + PCS -> top up -> KIRIM LIST -> kirim list.",
            reply_markup=back_kb())
        return MENU
    if t == "🆘 BANTUAN":
        await update.message.reply_text(
            "BANTUAN:\nAda kendala order / saldo / list? Tulis kendala kamu di grup BIOMETRIK DSE, admin akan bantu.\n\n"
            "Atau ketik /start untuk ulang dari menu utama.",
            reply_markup=back_kb())
        return MENU
    if t == "🔁 KIRIM ULANG":
        return await ulang_start(update, ctx)
    if t == "💳 SALDO SAYA":
        await update.message.reply_text(f"SALDO ANDA: {rupiah(get_saldo(update.effective_user.id))}\n\nTop up ke DANA {DANA} atau scan QRIS, lalu kirim bukti ke admin.", reply_markup=back_kb())
        return MENU
    await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb())
    return MENU

async def provider_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if t in ("⬅️ KEMBALI", "🏠 MENU"):
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb())
        return MENU
    if t not in PROV_BTN:
        await update.message.reply_text("SILAHKAN PILIH PROVIDER:", reply_markup=provider_kb())
        return PROVIDER
    ctx.user_data["provider"] = PROV_BTN[t]
    await update.message.reply_text(
        f"PROVIDER: {ctx.user_data['provider']}\n\nBERAPA PCS YANG MAU DIDAFTARKAN?\nKetik angka saja, contoh: 10",
        reply_markup=back_kb())
    return PCS

async def pcs_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    txt = update.message.text.strip()
    if txt == "⬅️ KEMBALI":
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb())
        return MENU
    if not txt.isdigit() or int(txt) <= 0:
        await update.message.reply_text("Ketik angka PCS saja, contoh: 10")
        return PCS
    pcs = int(txt)
    ctx.user_data["pcs"] = pcs
    provider = ctx.user_data["provider"]
    total, h = total_harga(provider, pcs)
    ctx.user_data["total"] = total
    promo = "\nPROMO AKTIF: POTONGAN 500 / PCS" if pcs >= 50 else ""
    items = ctx.user_data.setdefault("items", [])
    items.append({"provider": provider, "pcs": pcs, "total": total})
    ctx.user_data["total"] = sum(i["total"] for i in items)
    await update.message.reply_text(
        f"Ditambahkan: {provider} {pcs} PCS = {rupiah(total)}{promo}\n\nMau tambah provider lain?",
        reply_markup=rk([["✅ YA, TAMBAH PROVIDER", "❌ TIDAK, LANJUT"], ["⬅️ KEMBALI", "🏠 MENU"]]))
    return TAMBAH

async def tambah_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if t in ("⬅️ KEMBALI", "🏠 MENU"):
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb())
        return MENU
    if t == "✅ YA, TAMBAH PROVIDER":
        await update.message.reply_text("SILAHKAN PILIH PROVIDER KE-2:", reply_markup=provider_kb())
        return PROVIDER
    if t == "❌ TIDAK, LANJUT":
        total = ctx.user_data.get("total", 0)
        await update.message.reply_text(
            f"RINCIAN ORDER:\n{rincian_items(ctx)}\nTOTAL: {rupiah(total)}\nSALDO ANDA: {rupiah(get_saldo(update.effective_user.id))}\n\nSilahkan cek pembayaran:",
            reply_markup=cek_kb())
        return CEK
    await update.message.reply_text("Mau tambah provider lain?", reply_markup=rk([["✅ YA, TAMBAH PROVIDER", "❌ TIDAK, LANJUT"], ["⬅️ KEMBALI", "🏠 MENU"]]))
    return TAMBAH

async def cek_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if t in ("⬅️ KEMBALI", "🏠 MENU"):
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb())
        return MENU
    if t != "🧾 CEK PEMBAYARAN":
        await update.message.reply_text("Silahkan tekan tombol di bawah:", reply_markup=cek_kb())
        return CEK
    total = ctx.user_data.get("total", 0)
    saldo = get_saldo(update.effective_user.id)
    await update.message.reply_text(
        f"CEK PEMBAYARAN:\n{rincian_items(ctx)}\nTOTAL: {rupiah(total)}\nSALDO ANDA: {rupiah(saldo)}\n\nLanjutkan ke top up saldo:",
        reply_markup=topup_kb())
    return TOPUP

# ---------- TOP UP SALDO ----------
async def topup_screen(msg, uid, ctx):
    total = ctx.user_data.get("total", 0)
    saldo = get_saldo(uid)
    kurang = total - saldo
    if saldo >= total:
        text = (f"TOP UP SALDO:\n{rincian_items(ctx)}\nTOTAL: {rupiah(total)}\n"
                f"SALDO ANDA: {rupiah(saldo)}\n\n✅ SALDO CUKUP, silahkan kirim list (saldo terpotong saat /sukses):")
        kb = kirim_kb()
    else:
        text = (f"TOP UP SALDO:\n{rincian_items(ctx)}\nTOTAL: {rupiah(total)}\n"
                f"SALDO ANDA: {rupiah(saldo)}\nKURANG: {rupiah(kurang)}\n\n"
                f"Top up ke DANA {DANA} atau scan QRIS di bawah.\nLalu kirim bukti transfer di sini.")
        kb = bukti_kb()
    await msg.reply_text(text, reply_markup=kb)

async def topup_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    uid = update.effective_user.id
    if t in ("⬅️ KEMBALI", "🏠 MENU"):
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb())
        return MENU
    if t == "📸 KIRIM BUKTI TOP UP":
        await update.message.reply_text("SILAHKAN KIRIM FOTO BUKTI TRANSFER TOP UP DI SINI.\nHanya terima transfer ke DANA {DANA} / QRIS DSE. Bukti transfer ke rekening / barcode lain akan DITOLAK.\nAdmin akan cek dan menambah saldo Anda.",
            reply_markup=back_kb())
        return TOPUP
    if t == "✅ KIRIM LIST":
        total = ctx.user_data.get("total", 0)
        if get_saldo(uid) < total:
            await topup_screen(update.message, uid, ctx)
            return TOPUP
        # Saldo TIDAK dipotong di sini — baru terpotong saat admin /sukses,
        # sesuai jumlah list yang benar-benar dikerjakan per PCS.
        ctx.user_data["terpotong"] = True
        ctx.user_data["list_index"] = 0
        first = ctx.user_data["items"][0]
        await update.message.reply_text(
            f"SALDO CUKUP: {rupiah(get_saldo(uid))}\nPerkiraan total: {rupiah(total)}\nSaldo akan terpotong saat pengerjaan sukses.\n\nSILAHKAN KIRIM LIST {first['provider']} ({first['pcs']} nomor)\n\nFORMAT:\nNOMOR SPASI 4 ICCID TERAKHIR\nContoh:\n0857******* 6479\n\nSatu nomor per baris.",
            reply_markup=back_kb())
        return KIRIM
    if t in ("🔄 CEK SALDO LAGI", "💰 TOP UP SALDO"):
        # Tampilkan QRIS + layar top up
        try:
            with open(QRIS_FILE, "rb") as f:
                await update.message.reply_photo(photo=f, caption=f"Scan QRIS ini atau transfer ke DANA {DANA} untuk top up saldo.")
        except FileNotFoundError:
            pass
        await topup_screen(update.message, uid, ctx)
        return TOPUP
    # Member langsung paste list tanpa pencet KIRIM LIST -> terima langsung kalau saldo cukup.
    items = ctx.user_data.get("items")
    if items and get_saldo(uid) >= ctx.user_data.get("total", 0):
        ok, bad = valid_list(t, items[0]["provider"])
        if ok and not bad:
            ctx.user_data["terpotong"] = True
            ctx.user_data["list_index"] = 0
            return await list_msg(update, ctx)
        if ok:
            await update.message.reply_text("Ada nomor yang formatnya salah. Perbaiki dulu, lalu kirim ulang list-nya.")
            return TOPUP
    await update.message.reply_text("Silahkan tekan tombol di bawah:", reply_markup=bukti_kb())
    return TOPUP

async def bukti_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    ctx.user_data["pending_bukti"] = update.message.photo[-1].file_id
    cap = (update.message.caption or "").strip()
    digits = re.sub(r"\D", "", cap)
    if digits and int(digits) >= 1000:
        # Nominal ikut di caption foto -> langsung cek
        return await proses_nominal_bukti(update, ctx, int(digits))
    await update.message.reply_text(
        f"Ketik NOMINAL yang kamu transfer (angka saja, contoh: {ctx.user_data.get('total', 0) - get_saldo(u.id)}).\n"
        f"Harus sama persis dengan yang harus dibayar: {rupiah(max(ctx.user_data.get('total', 0) - get_saldo(u.id), 0))}.",
        reply_markup=back_kb())
    return NOMINAL

async def nominal_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if t in ("⬅️ KEMBALI", "🏠 MENU"):
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb())
        return MENU
    digits = re.sub(r"\D", "", t)
    if not digits:
        await update.message.reply_text("Ketik nominal angka saja, contoh: 252000.")
        return NOMINAL
    return await proses_nominal_bukti(update, ctx, int(digits))

async def proses_nominal_bukti(update, ctx, nominal):
    u = update.effective_user
    kurang = ctx.user_data.get("total", 0) - get_saldo(u.id)
    if nominal != kurang:
        # Tolak otomatis: nominal tidak cocok dengan tagihan
        await update.message.reply_text(
            f"⛔ BUKTI DITOLAK OTOMATIS.\nNominal transfer {rupiah(nominal)} tidak cocok dengan yang harus dibayar: {rupiah(max(kurang, 0))}.\n"
            "Cek lagi bukti transfernya. Kalau salah kirim, transfer ulang ke rekening resmi, lalu kirim bukti yang benar.",
            reply_markup=bukti_kb())
        ctx.user_data.pop("pending_bukti", None)
        return TOPUP
    file_id = ctx.user_data.get("pending_bukti")
    if not file_id:
        await update.message.reply_text("Foto bukti tidak ditemukan. Kirim ulang foto bukti transfernya.", reply_markup=bukti_kb())
        return TOPUP
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ BENAR", callback_data=f"bukti_benar_{u.id}_{nominal}"),
        InlineKeyboardButton("❌ SALAH", callback_data=f"bukti_salah_{u.id}_{nominal}"),
    ]])
    try:
        await ctx.bot.send_photo(ADMIN_ID, file_id,
            caption=f"BUKTI TOP UP\nDari: {u.full_name} (@{u.username}) | ID: {u.id}\n"
                    f"Order:\n{rincian_items(ctx)}\n"
                    f"Nominal transfer: {rupiah(nominal)}\nKurang: {rupiah(max(kurang, 0))}\n\n"
                    f"CEK DULU SEBELUM PENCET BENAR:\n"
                    f"Penerima harus DANA {DANA} / QRIS DSE.\n"
                    f"Kalau transfer ke rekening / barcode lain, pencet SALAH.",
            reply_markup=kb)
    except Exception as e:
        logging.warning("forward bukti: %s", e)
    await update.message.reply_text("Bukti diteruskan ke admin untuk dicek. Tunggu konfirmasi, lalu tekan CEK SALDO LAGI.",
        reply_markup=bukti_kb())
    return TOPUP

async def sukses_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # Admin klik tombol di pesan ORDER BARU -> langsung terhubung ke member itu,
    # tanpa ketik /sukses + ID lagi. Member langsung dikabari admin sedang proses.
    q = update.callback_query
    u = update.effective_user
    if u.id != ADMIN_ID:
        await q.answer("Hanya admin yang bisa pencet ini.", show_alert=True)
        return
    m = re.fullmatch(r"(sukses|gagal)_(\d+)_(.+)", q.data or "")
    if not m:
        await q.answer("Data tidak valid.")
        return
    aksi, uid, provider = m.group(1), int(m.group(2)), m.group(3)
    if not find_order(uid, provider):
        await q.answer("Order ini sudah diproses / tidak ditemukan.")
        return
    try:
        await q.edit_message_reply_markup(reply_markup=None)
    except Exception:
        pass
    if aksi == "sukses":
        set_pending(ADMIN_ID, {"step": "pcs", "uid": uid, "provider": provider})
        await q.answer("Terhubung ke member.")
        await ctx.bot.send_message(ADMIN_ID,
            f"Berapa PCS yang SUKSES untuk member {uid} ({provider})?\nKetik angkanya saja. Contoh: 12\nKetik /batal untuk batal.")
        try:
            await ctx.bot.send_message(uid,
                f"⏳ ADMIN SEDANG MEMPROSES order {provider} kamu. Mohon tunggu, hasil sukses akan diinfokan di sini.")
        except Exception:
            pass
    else:
        set_pending(ADMIN_ID, {"step": "gagal_pcs", "uid": uid, "provider": provider})
        await q.answer("Terhubung ke member.")
        await ctx.bot.send_message(ADMIN_ID,
            f"Berapa PCS yang BATAL / GAGAL untuk member {uid} ({provider})?\nKetik angkanya saja. Contoh: 2")
        try:
            await ctx.bot.send_message(uid,
                f"⏳ ADMIN SEDANG MEMPROSES order {provider} kamu. Mohon tunggu, hasil akan diinfokan di sini.")
        except Exception:
            pass

async def bukti_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    u = update.effective_user
    if u.id != ADMIN_ID:
        await q.answer("Hanya admin yang bisa konfirmasi.", show_alert=True)
        return
    m = re.fullmatch(r"bukti_(benar|salah)_(\d+)_(\d+)", q.data or "")
    if not m:
        await q.answer("Data tidak valid.")
        return
    aksi, uid, nominal = m.group(1), int(m.group(2)), int(m.group(3))
    key = f"{uid}_{nominal}"
    done = ctx.bot_data.setdefault("bukti_done", set())
    if key in done:
        await q.answer("Sudah diproses.")
        return
    done.add(key)
    if aksi == "benar":
        data = load_saldo()
        data[str(uid)] = data.get(str(uid), 0) + nominal
        save_saldo(data)
        try:
            await q.edit_message_caption(
                caption=f"✅ BUKTI DITERIMA\nID: {uid}\nNominal: {rupiah(nominal)}\nSaldo sudah ditambah.")
        except Exception:
            pass
        try:
            await ctx.bot.send_message(uid,
                f"✅ BUKTI TRANSFER DITERIMA. Saldo ditambah {rupiah(nominal)}. Saldo sekarang: {rupiah(data[str(uid)])}.\n"
                "Silahkan tekan KIRIM LIST atau langsung kirim list-nya.")
        except Exception:
            pass
        await q.answer("Saldo ditambah.")
    else:
        try:
            await q.edit_message_caption(
                caption=f"❌ BUKTI DITOLAK\nID: {uid}\nNominal: {rupiah(nominal)}\nTransfer ke rekening / barcode lain tidak diterima.")
        except Exception:
            pass
        try:
            await ctx.bot.send_message(uid,
                f"❌ BUKTI TRANSFER DITOLAK.\nTransfer ke rekening / barcode lain TIDAK diterima.\n"
                f"Transfer ulang ke DANA {DANA} / QRIS DSE sesuai tagihan, lalu kirim bukti yang benar.")
        except Exception:
            pass
        await q.answer("Bukti ditolak.")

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
    if update.message.text.strip() == "⬅️ KEMBALI":
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb())
        return MENU
    items = ctx.user_data.get("items")
    if not items or not ctx.user_data.get("terpotong"):
        await update.message.reply_text("Saldo belum terpotong. Silahkan mulai dari /start dulu.")
        return ConversationHandler.END
    idx = ctx.user_data.get("list_index", 0)
    item = items[idx]
    provider, pcs = item["provider"], item["pcs"]
    ok, bad = valid_list(update.message.text, provider)
    if bad:
        await update.message.reply_text("LIST DITOLAK, FORMAT SALAH:\n" + "\n".join(bad) + "\n\nKirim ulang list yang benar.")
        return KIRIM
    if len(ok) != pcs:
        await update.message.reply_text(f"JUMLAH LIST ({len(ok)}) TIDAK SAMA DENGAN PCS ({pcs}). Kirim ulang {pcs} nomor.")
        return KIRIM
    item["list"] = ok
    idx += 1
    ctx.user_data["list_index"] = idx
    if idx < len(items):
        nxt = items[idx]
        await update.message.reply_text(
            f"LIST {provider} DITERIMA ✅ ({pcs} PCS)\n\nSekarang kirim list {nxt['provider']} ({nxt['pcs']} nomor).",
            reply_markup=back_kb())
        return KIRIM
    # Semua list terkirim: simpan 1 order per provider + teruskan gabungan ke admin
    u = update.effective_user
    bagian = []
    for it in items:
        save_order(u.id, {"provider": it["provider"], "pcs": it["pcs"], "total": it["total"],
                          "name": u.full_name, "list": it["list"]})
        tambah_riwayat(u.id, it["provider"], it["list"])
        bagian.append(f"=== {it['provider']} ({it['pcs']} PCS) ===\n" + "\n".join(it["list"]))
    kb_order = InlineKeyboardMarkup([[
        InlineKeyboardButton(f"✅ SUKSES {it['provider']}", callback_data=f"sukses_{u.id}_{it['provider']}"),
        InlineKeyboardButton(f"❌ GAGAL {it['provider']}", callback_data=f"gagal_{u.id}_{it['provider']}"),
    ] for it in items])
    try:
        await ctx.bot.send_message(ADMIN_ID,
            f"ORDER BARU (SALDO)\nDari: {u.full_name} (@{u.username}) | ID: {u.id}\n"
            f"Total: {rupiah(ctx.user_data['total'])} (terpotong saat /sukses)\n\n" + "\n\n".join(bagian),
            reply_markup=kb_order)
    except Exception as e:
        logging.warning("admin notify: %s", e)
    await update.message.reply_text("LIST DITERIMA ✅\n\nORDER MENUNGGU PENGERJAAN\nSALDO AKAN TERPOTONG SAAT PENGERJAAN SUKSES\nTERIMA KASIH 🙏")
    return ConversationHandler.END


async def ulang_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "KIRIM ULANG LIST (KARTU NON AKTIF)\n\nKirim list kartu yang NON AKTIF saja, format sama:\n"
        "NOMOR SPASI 4 ICCID TERAKHIR, satu nomor per baris.\n\n"
        "Bot cek: list harus cocok dengan list yang pernah kamu list (salah satu nomor / ICCID sama). "
        "Kalau tidak cocok, list DITOLAK.",
        reply_markup=back_kb())
    return ULANG

async def kirim_ulang_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if t in ("⬅️ KEMBALI", "🏠 MENU"):
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb())
        return MENU
    uid = update.effective_user.id
    lines = [l.strip() for l in t.splitlines() if l.strip()]
    ok = [l for l in lines if re.fullmatch(r"08\d{8,11}\s+\d{4}", l)]
    if not ok:
        await update.message.reply_text("Format salah. Kirim NOMOR SPASI 4 ICCID TERAKHIR, satu nomor per baris.",
            reply_markup=back_kb())
        return ULANG
    provider = cek_list_pernah_dilist(uid, ok)
    if not provider:
        await update.message.reply_text(
            "⛔ LIST DITOLAK.\nList ini tidak cocok dengan list yang pernah kamu list — "
            "tidak ada nomor / ICCID yang sama. Kirim list yang benar.",
            reply_markup=back_kb())
        return ULANG
    u = update.effective_user
    total, _ = total_harga(provider, len(ok))
    save_order(uid, {"provider": provider, "pcs": len(ok), "total": total, "name": u.full_name, "list": ok})
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton(f"✅ SUKSES {provider}", callback_data=f"sukses_{uid}_{provider}"),
        InlineKeyboardButton(f"❌ GAGAL {provider}", callback_data=f"gagal_{uid}_{provider}"),
    ]])
    try:
        await ctx.bot.send_message(ADMIN_ID,
            f"LIST KIRIM ULANG (KARTU NON AKTIF)\nDari: {u.full_name} (@{u.username}) | ID: {uid}\n"
            f"Provider: {provider} | {len(ok)} PCS\nList ini COCOK dengan list sebelumnya (nomor / ICCID sama).\n\n"
            + "\n".join(ok), reply_markup=kb)
    except Exception as e:
        logging.warning("admin notify ulang: %s", e)
    await update.message.reply_text("LIST KIRIM ULANG DITERIMA ✅\nDiteruskan ke admin untuk diproses.",
        reply_markup=menu_kb())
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
            BotCommand("gagal", "Order batal/gagal, hapus saldo sisa (admin)"),
            BotCommand("kosongkan", "Kosongkan saldo member (admin)"),
            BotCommand("orderan", "Lihat semua order + isi list (admin)"),
            BotCommand("id", "Cek ID Telegram kamu"),
            BotCommand("saldo", "Cek saldo"),
        ])
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise SystemExit("BOT_TOKEN belum dipasang di Railway Variables. Tambahkan BOT_TOKEN dari @BotFather lalu Redeploy.")
    app = Application.builder().token(token).persistence(
        PicklePersistence(filepath="bot_persistence.pkl")).post_init(post_init).build()
    conv = ConversationHandler(
        entry_points=[CommandHandler("start", start),
                      MessageHandler(filters.Regex("^🔁 KIRIM ULANG$"), ulang_start)],
        states={
            MENU: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), menu_msg)],
            PROVIDER: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), provider_msg)],
            PCS: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), pcs_msg)],
            CEK: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), cek_msg)],
            TOPUP: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), topup_msg),
                    MessageHandler(filters.PHOTO, bukti_photo)],
            NOMINAL: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), nominal_msg),
                      MessageHandler(filters.PHOTO, bukti_photo)],
            KIRIM: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), list_msg)],
            TAMBAH: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), tambah_msg)],
            ULANG: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), kirim_ulang_msg)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
        allow_reentry=True, persistent=True, name="main_conv")
    app.add_handler(conv)
    app.add_handler(CommandHandler("versi", versi))
    app.add_handler(CommandHandler("sukses", sukses))
    app.add_handler(CommandHandler("kosongkan", kosongkan))
    app.add_handler(CommandHandler("id", id_cmd))
    app.add_handler(CommandHandler("orderan", orderan))
    app.add_handler(CommandHandler("gagal", gagal))
    app.add_handler(CommandHandler("batal", batal_sukses), group=-1)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & PendingSuksesFilter(), jawab_sukses), group=-1)
    app.add_handler(CallbackQueryHandler(bukti_cb, pattern=r"^bukti_(benar|salah)_"))
    app.add_handler(CallbackQueryHandler(sukses_cb, pattern=r"^(sukses|gagal)_\\d+_"))
    app.add_handler(CommandHandler("tambah", tambah))
    app.add_handler(CommandHandler("saldo", saldo_cmd))
    app.run_polling()

if __name__ == "__main__":
    main()
