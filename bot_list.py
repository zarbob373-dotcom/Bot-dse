# BOT LIST DSE - v62 TOP UP SALDO
# Alur: REGISTRASI -> Pilih Provider -> Berapa PCS -> Cek Pembayaran -> TOP UP SALDO -> Kirim List
# Deploy: Procfile -> worker: python bot_list_v62.py
# Token via env BOT_TOKEN
import os, re, json, logging
from telegram import Update, ReplyKeyboardMarkup, KeyboardButton, BotCommand
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, ConversationHandler, filters

VERSION = "BOT LIST DSE v72"
logging.basicConfig(level=logging.INFO)

HARGA = {"ISAT": 4500, "TRI": 4500, "XL/AXIS": 5000, "SMARTFREN": 4500}
DANA = "089673476666"
ADMIN_ID = int(os.getenv("ADMIN_ID", "8024668838"))
QRIS_FILE = "qris_dse.jpg"
SALDO_FILE = "saldo.json"
ORDERS_FILE = "orders.json"
PENDING_FILE = "sukses_pending.json"

MENU, PROVIDER, PCS, CEK, TOPUP, KIRIM, TAMBAH = range(7)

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
    return rk([["📝 REGISTRASI"], ["💰 CEK HARGA", "🎁 PROMO"], ["🕐 JAM KERJA", "💳 SALDO SAYA"]])

def provider_kb():
    return rk([["🟡 ISAT", "🟢 TRI"], ["🔵 XL / AXIS", "🟣 SMARTFREN"], ["⬅️ KEMBALI"]])

def back_kb():
    return rk([["⬅️ KEMBALI"]])

def cek_kb():
    return rk([["🧾 CEK PEMBAYARAN"], ["⬅️ KEMBALI"]])

def topup_kb():
    return rk([["💰 TOP UP SALDO"], ["⬅️ KEMBALI"]])

def kirim_kb():
    return rk([["✅ KIRIM LIST"], ["⬅️ KEMBALI"]])

def bukti_kb():
    return rk([["📸 KIRIM BUKTI TOP UP", "🔄 CEK SALDO LAGI"], ["⬅️ KEMBALI"]])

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
        set_pending(ADMIN_ID, {"step": "sukses_kembali", "uid": uid, "provider": provider,
                               "jumlah_sukses": jumlah_sukses, "sukses_nominal": sukses_nominal,
                               "gagal_pcs": gagal_pcs, "gagal_nominal": gagal_nominal, "total": total})
        await update.message.reply_text(
            f"HITUNGAN SUKSES:\nMember: {uid} | Provider: {provider}\n"
            f"PCS sukses: {jumlah_sukses} x {rupiah(h)} = {rupiah(sukses_nominal)}\n"
            f"PCS gagal: {gagal_pcs} x {rupiah(h)} = {rupiah(gagal_nominal)}\n\n"
            f"⚠️ KEMBALIKAN nominal gagal {rupiah(gagal_nominal)} ke member dulu (transfer), "
            f"lalu klik tombol di bawah. Setelah itu saldo terpotong otomatis.",
            reply_markup=rk([[f"✅ SUDAH DIKEMBALIKAN {rupiah(gagal_nominal)}"], ["❌ BATAL"]]))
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
            f"HARAP LAKUKAN PENGECEKAN ULANG\n\nTERIMA KASIH 🙏")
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
    if step == "sukses_kembali":
        if text == "❌ BATAL":
            pop_pending(ADMIN_ID)
            await update.message.reply_text("Dibatalkan. Saldo member tidak berubah, nominal gagal belum dikembalikan.")
            return
        if text.startswith("✅ SUDAH DIKEMBALIKAN"):
            pop_pending(ADMIN_ID)
            await potong_sukses(update, ctx, p["uid"], p["provider"], p["jumlah_sukses"],
                                p["sukses_nominal"], p["gagal_pcs"], p["gagal_nominal"], p["total"])
            return
        await update.message.reply_text(
            "Kembalikan dulu nominal gagal ke member, lalu klik tombol di bawah, atau ❌ BATAL untuk batal.",
            reply_markup=rk([[f"✅ SUDAH DIKEMBALIKAN {rupiah(p['gagal_nominal'])}"], ["❌ BATAL"]]))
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
    if t == "💳 SALDO SAYA":
        await update.message.reply_text(f"SALDO ANDA: {rupiah(get_saldo(update.effective_user.id))}\n\nTop up ke DANA {DANA} atau scan QRIS, lalu kirim bukti ke admin.", reply_markup=back_kb())
        return MENU
    await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb())
    return MENU

async def provider_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if t == "⬅️ KEMBALI":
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
        reply_markup=rk([["✅ YA, TAMBAH PROVIDER", "❌ TIDAK, LANJUT"], ["⬅️ KEMBALI"]]))
    return TAMBAH

async def tambah_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if t == "⬅️ KEMBALI":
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
    await update.message.reply_text("Mau tambah provider lain?", reply_markup=rk([["✅ YA, TAMBAH PROVIDER", "❌ TIDAK, LANJUT"], ["⬅️ KEMBALI"]]))
    return TAMBAH

async def cek_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if t == "⬅️ KEMBALI":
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
    if t == "⬅️ KEMBALI":
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb())
        return MENU
    if t == "📸 KIRIM BUKTI TOP UP":
        await update.message.reply_text("SILAHKAN KIRIM FOTO BUKTI TRANSFER TOP UP DI SINI.\nAdmin akan cek dan menambah saldo Anda.",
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
    await update.message.reply_text("Silahkan tekan tombol di bawah:", reply_markup=bukti_kb())
    return TOPUP

async def bukti_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    kurang = ctx.user_data.get("total", 0) - get_saldo(u.id)
    try:
        await ctx.bot.send_photo(ADMIN_ID, update.message.photo[-1].file_id,
            caption=f"BUKTI TOP UP\nDari: {u.full_name} (@{u.username}) | ID: {u.id}\n"
                    f"Order:\n{rincian_items(ctx)}\n"
                    f"Kurang: {rupiah(max(kurang, 0))}\n\n"
                    f"Konfirmasi dengan:\n/tambah {u.id} <nominal>")
    except Exception as e:
        logging.warning("forward bukti: %s", e)
    await update.message.reply_text("Bukti top up diteruskan ke admin.\nTunggu konfirmasi, lalu tekan CEK SALDO LAGI.",
        reply_markup=bukti_kb())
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
        bagian.append(f"=== {it['provider']} ({it['pcs']} PCS) ===\n" + "\n".join(it["list"]))
    try:
        await ctx.bot.send_message(ADMIN_ID,
            f"ORDER BARU (SALDO)\nDari: {u.full_name} (@{u.username}) | ID: {u.id}\n"
            f"Total: {rupiah(ctx.user_data['total'])} (terpotong saat /sukses)\n\n" + "\n\n".join(bagian))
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
            BotCommand("gagal", "Order batal/gagal, hapus saldo sisa (admin)"),
            BotCommand("kosongkan", "Kosongkan saldo member (admin)"),
            BotCommand("orderan", "Lihat semua order + isi list (admin)"),
            BotCommand("id", "Cek ID Telegram kamu"),
            BotCommand("saldo", "Cek saldo"),
        ])
    app = Application.builder().token(os.environ["BOT_TOKEN"]).post_init(post_init).build()
    conv = ConversationHandler(
        entry_points=[CommandHandler("start", start)],
        states={
            MENU: [MessageHandler(filters.TEXT & ~filters.COMMAND, menu_msg)],
            PROVIDER: [MessageHandler(filters.TEXT & ~filters.COMMAND, provider_msg)],
            PCS: [MessageHandler(filters.TEXT & ~filters.COMMAND, pcs_msg)],
            CEK: [MessageHandler(filters.TEXT & ~filters.COMMAND, cek_msg)],
            TOPUP: [MessageHandler(filters.TEXT & ~filters.COMMAND, topup_msg),
                    MessageHandler(filters.PHOTO, bukti_photo)],
            KIRIM: [MessageHandler(filters.TEXT & ~filters.COMMAND, list_msg)],
            TAMBAH: [MessageHandler(filters.TEXT & ~filters.COMMAND, tambah_msg)],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
        allow_reentry=True)
    app.add_handler(conv)
    app.add_handler(CommandHandler("versi", versi))
    app.add_handler(CommandHandler("sukses", sukses))
    app.add_handler(CommandHandler("kosongkan", kosongkan))
    app.add_handler(CommandHandler("id", id_cmd))
    app.add_handler(CommandHandler("orderan", orderan))
    app.add_handler(CommandHandler("gagal", gagal))
    app.add_handler(CommandHandler("batal", batal_sukses), group=-1)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & PendingSuksesFilter(), jawab_sukses), group=-1)
    app.add_handler(CommandHandler("tambah", tambah))
    app.add_handler(CommandHandler("saldo", saldo_cmd))
    app.run_polling()

if __name__ == "__main__":
    main()
