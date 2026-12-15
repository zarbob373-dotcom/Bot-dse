# BOT LIST DSE - v62 TOP UP SALDO
# Alur: REGISTRASI -> Pilih Provider -> Berapa PCS -> Cek Pembayaran -> TOP UP SALDO -> Kirim List
# Deploy: Procfile -> worker: python bot_list_v62.py
# Token via env BOT_TOKEN
import os, re, json, logging, time, asyncio, hashlib
from datetime import datetime, timezone, timedelta
from telegram import Update, ReplyKeyboardMarkup, KeyboardButton, BotCommand, BotCommandScopeChat
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, MessageHandler, ContextTypes, ConversationHandler, filters, PicklePersistence, CallbackQueryHandler

VERSION = "BOT LIST DSE v134"
def dp_persen():
    # v126: /setdp - persen DP dibaca dari file, default 40.
    try:
        return int(load_json_file(DP_FILE, {}).get("persen", 40))
    except Exception:
        return 40

def dp_minimal(nominal):
    # Minimal DP 40% dari kekurangan, dibulatkan ke atas.
    return (max(nominal, 0) * dp_persen() + 99) // 100
logging.basicConfig(level=logging.INFO)

HARGA_DEFAULT = {"ISAT": 4500, "TRI": 4500, "XL/AXIS": 5000, "SMARTFREN": 4500}
HARGA_FILE = "harga.json"
STATS_FILE = "stats.jsonl"
REMIND_FILE = "remind.json"
LANG_FILE = "lang.json"

def load_json_file(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default

def save_json_file(path, data):
    with open(path, "w") as f:
        json.dump(data, f)

# ---------- BUKTI PAKAI: sidik jari bukti transfer yang SUDAH diterima (tahan redeploy) ----------
# Satu foto struk = satu bukti. Hash file_unique_id foto dicatat permanen begitu admin pencet BENAR.
# Foto yang sama dikirim ulang (member sama / beda, habis redeploy) -> ditolak. Struk beda tapi
# nominal sama (topup sah kedua kalinya) -> hash beda -> tetap diterima.
BUKTI_PAKAI_FILE = "bukti_pakai.json"

def bukti_hash(fuid):
    if not fuid:
        return ""
    return hashlib.sha256(str(fuid).encode()).hexdigest()[:12]

def load_bukti_pakai():
    return load_json_file(BUKTI_PAKAI_FILE, [])

def bukti_sudah_dipakai(h):
    if not h:
        return False
    return any(r.get("hash") == h for r in load_bukti_pakai())

def catat_bukti_dipakai(uid, nominal, h, jenis):
    if not h:
        return
    data = load_bukti_pakai()
    if any(r.get("hash") == h for r in data):
        return
    data.append({"uid": uid, "nominal": nominal, "hash": h, "jenis": jenis, "ts": time.time()})
    save_json_file(BUKTI_PAKAI_FILE, data)

# ---------- DRAFT: order yang lagi jalan (terpisah dari order yang sudah terkirim ke admin) ----------
DRAFT_FILE = "draft.json"

def load_draft(uid):
    d = load_json_file(DRAFT_FILE, {}).get(str(uid))
    if d and d.get("ts") and time.time() - d["ts"] > 86400:
        # Draft lebih dari 24 jam: basi, hapus.
        clear_draft(uid)
        return None
    return d

def save_draft(uid, ctx):
    items = ctx.user_data.get("items", [])
    if not items:
        return
    d = load_json_file(DRAFT_FILE, {})
    d[str(uid)] = {"items": items,
                   "auto_lists": ctx.user_data.get("auto_lists"),
                   "total": ctx.user_data.get("total", 0),
                   "terpotong": ctx.user_data.get("terpotong", False),
                   "list_index": ctx.user_data.get("list_index", 0),
                   "ts": time.time()}
    save_json_file(DRAFT_FILE, d)

def clear_draft(uid):
    d = load_json_file(DRAFT_FILE, {})
    d.pop(str(uid), None)
    save_json_file(DRAFT_FILE, d)

def hapus_draft_duplikat(uid, provider, pcs):
    # Draft yang isinya sama persis dengan order terkirim yang LEBIH BARU = sisa duplikat, hapus.
    # Draft order baru yang lagi jalan (isinya beda / lebih baru) tidak disentuh.
    d = load_draft(uid)
    if not d or not d.get("items"):
        return
    for o in get_orders(uid):
        if (o.get("provider") == provider and o.get("pcs") == pcs
                and o.get("ts", 0) > d.get("ts", 0)):
            clear_draft(uid)
            return

def load_harga():
    d = dict(HARGA_DEFAULT)
    d.update(load_json_file(HARGA_FILE, {}))
    return d

def save_harga(d):
    save_json_file(HARGA_FILE, d)

def harga_text():
    h = load_harga()
    fmt = lambda x: f"{x:,}".replace(",", ".")
    return (f"HARGA:\nSMARTFREN - {fmt(h['SMARTFREN'])}\nINDOSAT - {fmt(h['ISAT'])}\n"
            f"TRI - {fmt(h['TRI'])}\nXL / AXIS - {fmt(h['XL/AXIS'])}")

def wib_now():
    return datetime.now(timezone(timedelta(hours=7)))

def get_lang(uid):
    return load_json_file(LANG_FILE, {}).get(str(uid), "id")

def set_lang(uid, lang):
    d = load_json_file(LANG_FILE, {})
    d[str(uid)] = lang
    save_json_file(LANG_FILE, d)

def L(uid, id_text, en_text):
    return en_text if get_lang(uid) == "en" else id_text

def is_tutup():
    m = load_json_file(TUTUP_FILE, {})
    if m.get("tutup"):
        return True
    if m.get("libur"):
        return True  # v126: /libur - bot libur seharian sampai admin /libur off
    return wib_now().hour < 8  # tutup 00:00-07:59 WIB, buka 08:00-00:00

def tutup_text(uid):
    m = load_json_file(TUTUP_FILE, {})
    if m.get("libur"):
        alasan = m.get("libur_alasan", "Bot libur.")
        return L(uid,
            f"🤖 BOT LIBUR.\n{alasan}\nSilahkan coba lagi nanti.",
            f"🤖 BOT IS ON HOLIDAY.\n{alasan}\nPlease try again later.")
    if m.get("tutup"):
        alasan = m.get("alasan", "Bot tutup sementara.")
        return L(uid,
            f"🤖 BOT TUTUP.\n{alasan}\nSilahkan coba lagi nanti.",
            f"🤖 BOT IS CLOSED.\n{alasan}\nPlease try again later.")
    return L(uid,
        "🤖 BOT TUTUP.\nJam kerja 08:00 - 00:00 WIB.\nOrder dibuka lagi jam 08:00. Silahkan kirim listnya nanti.",
        "🤖 BOT IS CLOSED.\nWorking hours 08:00 - 00:00 WIB.\nOrders reopen at 08:00. Please send your list later.")

def catat_event(uid, name, jenis, provider, pcs, nominal):
    try:
        with open(STATS_FILE, "a") as f:
            f.write(json.dumps({"ts": time.time(), "tanggal": wib_now().strftime("%Y-%m-%d"),
                                "uid": str(uid), "name": name or "", "jenis": jenis,
                                "provider": provider or "", "pcs": pcs, "nominal": nominal}) + "\n")
    except Exception:
        pass

def laporan_text(tanggal):
    order_n = order_pcs = order_nom = 0
    suk_pcs = suk_nom = gag_pcs = gag_nom = top_nom = 0
    try:
        with open(STATS_FILE) as f:
            for line in f:
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                if e.get("tanggal") != tanggal:
                    continue
                if e["jenis"] == "order":
                    order_n += 1; order_pcs += e["pcs"]; order_nom += e["nominal"]
                elif e["jenis"] == "sukses":
                    suk_pcs += e["pcs"]; suk_nom += e["nominal"]
                elif e["jenis"] == "gagal":
                    gag_pcs += e["pcs"]; gag_nom += e["nominal"]
                elif e["jenis"] == "topup":
                    top_nom += e["nominal"]
    except FileNotFoundError:
        pass
    return (f"📊 LAPORAN {tanggal}\n"
            f"Order masuk: {order_n} order ({order_pcs} PCS, {rupiah(order_nom)})\n"
            f"Sukses: {suk_pcs} PCS ({rupiah(suk_nom)})\n"
            f"Gagal / batal: {gag_pcs} PCS ({rupiah(gag_nom)})\n"
            f"Top up masuk: {rupiah(top_nom)}")

def leaderboard_text():
    today = wib_now()
    monday = (today - timedelta(days=today.weekday())).strftime("%Y-%m-%d")
    agg = {}
    try:
        with open(STATS_FILE) as f:
            for line in f:
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                if e.get("jenis") == "sukses" and e.get("tanggal", "") >= monday:
                    a = agg.setdefault(e["uid"], {"pcs": 0, "name": e.get("name", "")})
                    a["pcs"] += e["pcs"]
                    if e.get("name"):
                        a["name"] = e["name"]
    except FileNotFoundError:
        pass
    if not agg:
        return "🏆 LEADERBOARD MINGGU INI\nBelum ada PCS sukses minggu ini."
    medal = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣"]
    teks = "🏆 LEADERBOARD MINGGU INI (PCS SUKSES)\n"
    for i, (uid, a) in enumerate(sorted(agg.items(), key=lambda kv: -kv[1]["pcs"])[:5]):
        teks += f"\n{medal[i]} {a['name'] or ('ID ' + uid)} — {a['pcs']} PCS"
    return teks

def cek_list_duplikat(uid, lines):
    # Balikin [(baris, alasan)] untuk nomor yang berulang. Dipakai kirim_semua_list untuk MENOLAK.
    # KIRIM ULANG sengaja tidak lewat sini: jalur itu memang untuk retry nomor yang pernah dilist.
    hasil = []
    riwayat_sendiri = {}
    for e in load_riwayat().get(str(uid), []):
        for l in e.get("list", []):
            p = l.split()
            if p:
                riwayat_sendiri.setdefault(re.sub(r"\D", "", p[0]), l)
            if len(p) > 1:
                riwayat_sendiri.setdefault("iccid:" + re.sub(r"\D", "", p[1]), l)
    riwayat_lain = {}
    for k, entries in load_riwayat().items():
        if k == str(uid):
            continue
        for e in entries:
            for l in e.get("list", []):
                p = l.split()
                if p:
                    riwayat_lain.setdefault(re.sub(r"\D", "", p[0]), k)
    pending = {}
    for o in load_orders().get(str(uid), []):
        for l in o.get("list", []):
            p = l.split()
            if p:
                pending.setdefault(re.sub(r"\D", "", p[0]), o.get("provider", ""))
    ketemu = set()
    for l in lines:
        p = l.split()
        if not p:
            continue
        num = re.sub(r"\D", "", p[0])
        icc = "iccid:" + re.sub(r"\D", "", p[1]) if len(p) > 1 else None
        if num in pending:
            hasil.append((l, f"masih ada di order {pending[num]} yang belum diproses"))
        elif num in riwayat_sendiri or (icc and icc in riwayat_sendiri):
            hasil.append((l, "sudah pernah kamu kirim"))
        elif num in riwayat_lain:
            hasil.append((l, f"sudah pernah dilist member ID {riwayat_lain[num]}"))
        elif num in ketemu:
            hasil.append((l, "dobel di list ini"))
        ketemu.add(num)
    return hasil

def cek_nomor_dobel(uid, lines):
    milik_orang = {}
    for k, entries in load_riwayat().items():
        if k == str(uid):
            continue
        for e in entries:
            for l in e.get("list", []):
                parts = l.split()
                if parts:
                    milik_orang.setdefault(re.sub(r"\D", "", parts[0]), k)
    hasil, ketemu = [], set()
    for l in lines:
        parts = l.split()
        if not parts:
            continue
        num = re.sub(r"\D", "", parts[0])
        if num in milik_orang:
            hasil.append(f"{l} — pernah dilist member ID {milik_orang[num]}")
        elif num in ketemu:
            hasil.append(f"{l} — dobel di list ini")
        ketemu.add(num)
    return hasil
DANA = "089673476666"
ADMIN_ID = int(os.getenv("ADMIN_ID", "8024668838"))
GROUP_ID = int(os.getenv("GROUP_ID", "0"))
DP_FILE = "dp.json"
PROMO_FILE = "promo.json"
MODAL_FILE = "modal.json"
BONUS_FILE = "harga_member.json"
LIMIT_FILE = "limit.json"
BLOCKED_FILE = "blokir.json"
LOGADMIN_FILE = "logadmin.json"
CATATAN_FILE = "catatan.json"
GANGGUAN_FILE = "gangguan.json"
TEMPLATE_FILE = "template.json"
ADMINS_FILE = "admins.json"
TUTUP_FILE = "tutup.json"

def load_admins():
    return [str(x) for x in load_json_file(ADMINS_FILE, [])]

def save_admins(lst):
    save_json_file(ADMINS_FILE, [str(x) for x in lst])

def is_admin(uid):
    try:
        return int(uid) == ADMIN_ID or str(uid) in load_admins()
    except Exception:
        return False

def semua_admin():
    return [ADMIN_ID] + [int(x) for x in load_admins() if str(x).isdigit() and int(x) != ADMIN_ID]
QRIS_FILE = "qris_dse.jpg"
SALDO_FILE = "saldo.json"
TUNGGAKAN_FILE = "tunggakan.json"
ORDERS_FILE = "orders.json"
PENDING_FILE = "sukses_pending.json"

MENU, PROVIDER, PCS, CEK, TOPUP, KIRIM, TAMBAH, NOMINAL, ULANG, UBAHPCS, AUTOLIST, BAYARSISA = range(12)

def rupiah(n):
    return f"Rp{n:,}".replace(",", ".")

def load_promo():
    # v126: /setpromo - {min_pcs, potongan}, default 50 PCS potong 500.
    d = load_json_file(PROMO_FILE, {})
    return {"min_pcs": int(d.get("min_pcs", 50)), "potongan": int(d.get("potongan", 500))}

def promo_text():
    pr = load_promo()
    if pr["potongan"] <= 0:
        return "PROMO: tidak ada promo aktif."
    return f"PROMO: order {pr['min_pcs']} PCS ke atas, potongan {rupiah(pr['potongan'])} / PCS."

def load_modal():
    return load_json_file(MODAL_FILE, {})

def load_bonus():
    # v126: /setbonus - harga khusus per member: {uid: {provider: harga}}.
    return load_json_file(BONUS_FILE, {})

def harga_satuan(uid, provider):
    # v126: harga khusus member kalau diset, kalau tidak harga global.
    if uid is not None:
        b = load_bonus().get(str(uid), {})
        if provider in b:
            return int(b[provider])
    return int(load_harga()[provider])

def total_harga(provider, pcs, uid=None):
    h = harga_satuan(uid, provider)
    pr = load_promo()
    if pcs >= pr["min_pcs"] and pr["potongan"] > 0:
        h -= pr["potongan"]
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

def load_tunggakan():
    try:
        with open(TUNGGAKAN_FILE) as f:
            return {str(k): int(v) for k, v in json.load(f).items()}
    except Exception:
        return {}

def save_tunggakan(data):
    with open(TUNGGAKAN_FILE, "w") as f:
        json.dump(data, f)

def get_tunggakan(uid):
    return load_tunggakan().get(str(uid), 0)

def tambah_tunggakan(uid, nominal):
    data = load_tunggakan()
    data[str(uid)] = data.get(str(uid), 0) + nominal
    save_tunggakan(data)
    return data[str(uid)]

def bayar_tunggakan(uid, nominal):
    # Kembalikan (dibayar, sisa_tunggakan, kelebihan). Kelebihan masuk saldo.
    data = load_tunggakan()
    tunggakan = data.get(str(uid), 0)
    dibayar = min(nominal, tunggakan)
    sisa = tunggakan - dibayar
    kelebihan = nominal - dibayar
    if sisa > 0:
        data[str(uid)] = sisa
    else:
        data.pop(str(uid), None)
    save_tunggakan(data)
    if kelebihan > 0:
        add_saldo(uid, kelebihan)
    return dibayar, sisa, kelebihan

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
    if "ts" not in order:
        order["ts"] = time.time()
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
MEMBER_BARU_FILE = "member_baru_dinotif.json"
STATUS_NOMOR_FILE = "status_nomor.json"
RESEND_FILE = "resend.json"

def norm_nomor(line):
    parts = (line or "").split()
    return re.sub(r"\D", "", parts[0]) if parts else ""

def norm_iccid(line):
    parts = (line or "").split()
    return re.sub(r"\D", "", parts[1]) if len(parts) > 1 else ""

def load_status_nomor():
    try:
        with open(STATUS_NOMOR_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

def save_status_nomor(data):
    with open(STATUS_NOMOR_FILE, "w") as f:
        json.dump(data, f)

def get_percobaan(uid, line):
    # Percobaan = berapa kali nomor ini sudah GAGAL. Kunci per member+nomor.
    return load_status_nomor().get(f"{uid}:{norm_nomor(line)}", {}).get("percobaan", 0)

def catat_status_nomor(uid, provider, lines, status):
    # v107: status per nomor. "gagal" -> percobaan +1. "kirim_ulang" -> percobaan dipertahankan.
    # "menunggu" baru -> percobaan 0. "sukses" -> percobaan dipertahankan.
    data = load_status_nomor()
    for l in lines:
        key = f"{uid}:{norm_nomor(l)}"
        lama = data.get(key, {})
        percobaan = lama.get("percobaan", 0)
        if status == "gagal":
            percobaan += 1
        elif status == "menunggu" and key not in data:
            percobaan = 0
        data[key] = {"line": l, "uid": uid, "provider": provider, "status": status,
                     "percobaan": percobaan, "ts": time.time()}
    save_status_nomor(data)

def load_resend():
    try:
        with open(RESEND_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

def save_resend(data):
    with open(RESEND_FILE, "w") as f:
        json.dump(data, f)

def set_resend(uid, provider, gagal_lines, alasan="", sisa=None):
    # v119: alasan dipakai render ulang pesan tawaran, sisa = nomor gagal yang belum dikirim ulang.
    d = load_resend()
    d[str(uid)] = {"provider": provider, "gagal_lines": gagal_lines,
                   "alasan": alasan, "sisa": sisa or []}
    save_resend(d)

def clear_resend(uid):
    d = load_resend()
    d.pop(str(uid), None)
    save_resend(d)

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

# ---------- v134: SISTEM DESAIN ----------
# Satu gaya untuk semua layar: banner + garis pembatas + emoji per alasan + badge provider.
# Telegram tidak punya warna teks, jadi "warna" dibawakan emoji & struktur yang konsisten.
BAR = "━━━━━━━━━━━━━━━━━━━━━━"

def banner(emoji, judul):
    return f"{emoji} {judul}\n{BAR}"

def badge_provider(provider):
    return f"{PROV_WARNA.get(provider, '')} {provider}".strip()

ALASAN_EMOJI = {
    "KARTU NON AKTIF": "💳", "NIK SUDAH TERDAFTAR": "🪪", "KTP TIDAK SESUAI": "🪪",
    "ICCID TIDAK VALID": "🔑", "NOMOR TIDAK VALID": "📱",
    "ICCID + NOMOR TIDAK VALID": "🔑📱", "FOTO BLUR": "📸",
    "NOMOR SUDAH TERDAFTAR": "📱", "SISTEM OPERATOR ERROR": "📡",
}

def alasan_hias(alasan):
    return f"{ALASAN_EMOJI.get(alasan, '❌')} {alasan}"

def langkah_desain(n, total, judul):
    return f"✦ LANGKAH {n} dari {total} — {judul}\n{BAR}"

def menu_kb(pending=False, uid=None):
    if not pending and uid is not None:
        d = load_draft(uid)
        pending = bool(d and d.get("items"))
    rows = []
    if pending:
        rows.append(["▶️ LANJUTKAN ORDER"])
    # v128: menu utama ringkas, 1 tombol = 1 aksi, 1 tombol per baris.
    # PROMO nempel di balasan CEK HARGA. JAM KERJA + BAHASA nempel di balasan BANTUAN.
    # KIRIM ULANG jalan otomatis dari hasil order (tetap bisa diketik). LEADERBOARD via /leaderboard.
    rows += [["📝 REGISTRASI"],
             ["💰 BAYAR SISA"],
             ["💳 SALDO SAYA"],
             ["📋 CARA LIST"],
             ["💰 CEK HARGA"],
             ["🆘 BANTUAN"],
             ["📂 MENU LENGKAP"]]
    return rk(rows)

def auto_kb():
    return rk([["✅ YA, LANJUTKAN"], ["❌ BATAL"], ["🆘 HUBUNGI ADMIN"], ["⬅️ KEMBALI", "🏠 MENU"]])

def provider_kb(exclude=None):
    # RAPI: 1 baris = 1 provider, nama + harga nempel di tombol. Gak ada lagi nebak warna.
    exclude = exclude or set()
    h = load_harga()
    rows = []
    for p in ("ISAT", "TRI", "XL/AXIS", "SMARTFREN"):
        if p in exclude:
            continue
        rows.append([f"{PROV_WARNA[p]} {p} — {rupiah(h.get(p, 0))} / PCS"])
    rows.append(["🆘 HUBUNGI ADMIN"])
    rows.append(["⬅️ KEMBALI", "🏠 MENU"])
    return rk(rows)

def teks_harga_provider():
    h = load_harga()
    return "\n".join(f"{PROV_WARNA[p]} {p} — {rupiah(h.get(p, 0))} / PCS"
                      for p in ("ISAT", "TRI", "XL/AXIS", "SMARTFREN"))

def teks_pilih_provider():
    # v130: member selalu tau lagi di langkah berapa.
    # v134: banner langkah + daftar harga provider.
    return langkah_desain(1, 4, "PILIH PROVIDER") + "\n📡 SILAHKAN PILIH PROVIDER:\n" + teks_harga_provider()

def tambah_kb():
    # v128: 1 tombol per baris. HAPUS ITEM keluar dari keyboard (ketik masih jalan).
    # UBAH PCS dipertahankan, salah ketik PCS itu sering.
    return rk([["➕ TAMBAH PROVIDER"],
               ["✏️ UBAH PCS"],
               ["➡️ LANJUT BAYAR"],
               ["🆘 HUBUNGI ADMIN"],
               ["⬅️ KEMBALI", "🏠 MENU"]])

def back_kb():
    return rk([["⬅️ KEMBALI", "🏠 MENU"]])

def cek_kb():
    return rk([["🧾 CEK PEMBAYARAN"], ["🆘 HUBUNGI ADMIN"], ["⬅️ KEMBALI", "🏠 MENU"]])

def topup_kb():
    return rk([["💰 TOP UP SALDO"], ["🆘 HUBUNGI ADMIN"], ["⬅️ KEMBALI", "🏠 MENU"]])

def kirim_kb():
    return rk([["✅ KIRIM LIST"], ["🆘 HUBUNGI ADMIN"], ["⬅️ KEMBALI", "🏠 MENU"]])

def bukti_kb():
    return rk([["📸 KIRIM BUKTI TOP UP", "🔄 CEK SALDO LAGI"], ["🆘 HUBUNGI ADMIN"], ["⬅️ KEMBALI", "🏠 MENU"]])

def hubungi_kb():
    # v130: keyboard langkah REGISTRASI yang teksnya bukan tombol aksi (ketik PCS, kirim list, nominal).
    return rk([["🆘 HUBUNGI ADMIN"], ["⬅️ KEMBALI", "🏠 MENU"]])

async def hubungi_admin(update, ctx, langkah, kb, state, info=None, konteks="REGISTRASI"):
    # v130: member pencet HUBUNGI ADMIN -> pesan diteruskan ke SEMUA admin,
    # member tetap di langkah yang sama, bisa langsung lanjut.
    # v131: info + konteks bisa diisi (BAYAR SISA) biar admin langsung tau masalahnya.
    u = update.effective_user
    ringkas = info if info is not None else (rincian_items(ctx) if ctx.user_data.get("items") else "belum pilih provider")
    for adm in semua_admin():
        try:
            await ctx.bot.send_message(
                adm,
                f"🆘 MEMBER BUTUH BANTUAN\nDari: {u.full_name} (@{u.username or '-'}) | ID: {u.id}\n"
                f"Langkah: {konteks} — {langkah}\nInfo: {ringkas}\n\n"
                f"Balas langsung ke member lewat chat ini (klik namanya).")
        except Exception:
            pass
    await update.message.reply_text(
        "✅ Pesan diteruskan ke admin.\nAdmin akan balas kamu di sini, tunggu sebentar ya.\n\n"
        "Sambil nunggu, kamu bisa lanjut dari langkah ini.",
        reply_markup=kb)
    return state

PROV_BTN = {"🟡 ISAT": "ISAT", "🟢 TRI": "TRI", "🔵 XL / AXIS": "XL/AXIS", "🟣 SMARTFREN": "SMARTFREN",
            "🟡": "ISAT", "🟢": "TRI", "🔵": "XL/AXIS", "🟣": "SMARTFREN",
            "ISAT": "ISAT", "TRI": "TRI", "XL / AXIS": "XL/AXIS", "XL/AXIS": "XL/AXIS",
            "SMARTFREN": "SMARTFREN", "SF": "SMARTFREN"}
PROV_WARNA = {"ISAT": "🟡", "TRI": "🟢", "XL/AXIS": "🔵", "SMARTFREN": "🟣"}
PROV_EMOJI = {"🟡": "ISAT", "🟢": "TRI", "🔵": "XL/AXIS", "🟣": "SMARTFREN"}

def provider_dari_tombol(t):
    # Cocokin segala bentuk tombol/ketikan: "🟡 ISAT — Rp4.500 / PCS", "🟡", "ISAT", "XL / AXIS", dll.
    t = (t or "").strip()
    if t in PROV_BTN:
        return PROV_BTN[t]
    for e, p in PROV_EMOJI.items():
        if t.startswith(e):
            return p
    up = t.upper()
    if "SMARTFREN" in up or up == "SF":
        return "SMARTFREN"
    if "XL" in up or "AXIS" in up:
        return "XL/AXIS"
    if "TRI" in up:
        return "TRI"
    if "ISAT" in up or "INDOSAT" in up:
        return "ISAT"
    return None

PREF = {"ISAT": ("0814", "0815", "0816", "0855", "0856", "0857", "0858"),
        "TRI": ("0895", "0896", "0897", "0898", "0899"),
        "XL/AXIS": ("0817", "0818", "0819", "0859", "0877", "0878", "0838", "0831", "0832", "0833"),
        "SMARTFREN": ("0881", "0882", "0883", "0884", "0885", "0886", "0887", "0888", "0889")}

def provider_dari_nomor(nomor):
    for p, prefs in PREF.items():
        if any(nomor.startswith(x) for x in prefs):
            return p
    return None

def is_list_text(t):
    # Ngerti: "0857******* 6479", "0819 9105 0699\n1133" (nomor + ICCID pisah baris),
    # tapi BUKAN nomor doang tanpa ICCID ("085712345678" -> False).
    if not t:
        return False
    padat = re.sub(r"(?<=\d)[ \t\n]+(?=\d)", "", t)
    return bool(re.search(r"08[\d*]{8,11}\s*\d{4}", padat)
                or re.search(r"08\d{8,11}\s+\d{4}", t))

# ---------- BASIC ----------
async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data.clear()
    uid = update.effective_user.id
    if is_blokir(uid):
        await update.message.reply_text(
            "⛔ Akun kamu diblokir admin. Hubungi admin untuk buka blokir.")
        return ConversationHandler.END
    draft = load_draft(uid)
    pending = bool(draft and draft.get("items"))
    teks = L(uid,
             ("🌟 SELAMAT DATANG DI BOT LIST DSE 🌟\n" + BAR +
              "\n\n📝 Registrasi cepat  •  💰 Saldo aman  •  ⚡ Proses kilat\n\n"
              "Silahkan pilih menu di bawah: 👇"),
             ("🌟 WELCOME TO BOT LIST DSE 🌟\n" + BAR +
              "\n\n📝 Fast registration  •  💰 Safe balance  •  ⚡ Fast process\n\n"
              "Please choose a menu below: 👇"))
    if pending:
        teks = L(uid,
            ("🌟 SELAMAT DATANG DI BOT LIST DSE 🌟\n" + BAR +
             "\n\n🤖 Kamu punya order tertunda.\n"
             "Pencet ▶️ LANJUTKAN ORDER untuk lanjut bayar / kirim list, "
             "atau 📝 REGISTRASI untuk order baru."),
            ("🌟 WELCOME TO BOT LIST DSE 🌟\n" + BAR +
             "\n\n🤖 You have a pending order.\n"
             "Tap ▶️ LANJUTKAN ORDER to continue payment / send list, "
             "or 📝 REGISTRASI for a new order."))
    await update.message.reply_text(teks, reply_markup=menu_kb(pending=pending))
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

PILIHAN_GAGAL_FILE = "pilihan_gagal.json"

def load_pilihan_gagal():
    try:
        with open(PILIHAN_GAGAL_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

def set_pilihan_gagal(uid, data):
    d = load_pilihan_gagal()
    d[str(uid)] = data
    with open(PILIHAN_GAGAL_FILE, "w") as f:
        json.dump(d, f)

def pop_pilihan_gagal(uid):
    d = load_pilihan_gagal()
    p = d.pop(str(uid), None)
    with open(PILIHAN_GAGAL_FILE, "w") as f:
        json.dump(d, f)
    return p

def sebab_detail_line(line, provider):
    # v133: sebab per baris yang lengkap — ICCID dan/atau NOMOR, beserta cara perbaikinya.
    sn, si = sebab_nomor(line, provider), sebab_iccid(line)
    parts = [x for x in (si, sn) if x]
    return " | ".join(parts) if parts else None

def kategori_data_salah(pl):
    # v133: kategori data yang salah di daftar gagal: iccid / nomor / format.
    kat = set()
    for l in pl["gagal_lines"]:
        s = sebab_gabungan(l, pl["provider"]) or ""
        if "FORMAT" in s:
            kat.add("format")
        if "ICCID" in s:
            kat.add("iccid")
        if "NOMOR" in s:
            kat.add("nomor")
    return kat

def cara_perbaiki_lines(pl):
    # v133: cara perbaiki — cuma kategori yang benar-benar salah yang ditampilkan.
    kat = kategori_data_salah(pl)
    out = []
    if "iccid" in kat:
        out.append("ICCID salah → cek kartu, kirim 4 angka TERAKHIR ICCID (19 digit di belakang kartu).")
    if "nomor" in kat:
        out.append(f"Nomor salah → cek 10-13 digit, awalan 08, prefix sesuai {pl['provider']}.")
    if "format" in kat:
        out.append("Format salah → NOMOR SPASI 4 ICCID TERAKHIR. Contoh: 0895xxxx 6479.")
    return out

def gagal_dengan_sebab(pl):
    # v133: daftar gagal + sebab per nomor (atau alasan global kalau datanya kelihatan benar).
    return [f"{l} — {sebab_detail_line(l, pl['provider']) or pl.get('alasan', '—')}"
            for l in pl["gagal_lines"]]

def perbaiki_prompt_text(pl):
    # v133: prompt tempel nomor yang sudah diperbaiki.
    # v134: banner + seksi nomor salah / cara perbaiki dipisah garis.
    t = (banner("🔧", f"PERBAIKI & KIRIM ULANG — {badge_provider(pl['provider'])}")
         + f"\n\nTempel nomor yang SUDAH DIPERBAIKI, satu nomor per baris.\n"
         + f"Nomor yang tidak ditempel otomatis KEMBALIKAN SALDO.\n\n"
         + f"❌ Nomor yang salah:\n" + "\n".join(gagal_dengan_sebab(pl)))
    fix = cara_perbaiki_lines(pl)
    if fix:
        t += f"\n\n{BAR}\n🔧 CARA PERBAIKI:\n" + "\n".join(fix)
    t += "\n\nKetik ❌ BATAL untuk kembali ke pilihan."
    return t

def pilihan_gagal_teks(uid, pl):
    # v132: ringkasan uang lengkap — sukses, gagal, total, saldo — baru pilihannya.
    # v133: gagal tampil per nomor + sebabnya, + cara perbaiki kalau ICCID/nomor yang salah.
    # v134: banner + badge provider + garis pembatas antar seksi.
    unit_s = pl['sukses_nominal'] // max(len(pl['sukses_lines']), 1)
    unit_g = pl['gagal_nominal'] // max(len(pl['gagal_lines']), 1)
    t = (banner("📋", f"HASIL ORDER — {badge_provider(pl['provider'])}")
         + f"\n\n✅ SUKSES ({len(pl['sukses_lines'])}):\n" + "\n".join(pl["sukses_lines"])
         + f"\n\n❌ GAGAL ({len(pl['gagal_lines'])}):\n" + "\n".join(gagal_dengan_sebab(pl))
         + f"\n\n{BAR}"
         + f"\n💰 Sukses: {len(pl['sukses_lines'])} x {rupiah(unit_s)} = {rupiah(pl['sukses_nominal'])}"
         + f"\n💸 Gagal: {len(pl['gagal_lines'])} x {rupiah(unit_g)} = {rupiah(pl['gagal_nominal'])}"
         + f"\n🧾 Total order: {rupiah(pl['total'])}"
         + f"\n👛 Saldo kamu: {rupiah(get_saldo(uid))}")
    if pl.get("alasan"):
        t += f"\n⚠️ Alasan gagal: {alasan_hias(pl['alasan'])}"
    fix = cara_perbaiki_lines(pl)
    if fix:
        t += "\n\n🔧 CARA PERBAIKI:\n" + "\n".join(fix)
    data_bad = [l for l in pl["gagal_lines"] if sebab_gabungan(l, pl["provider"])]
    semua_data_bad = bool(data_bad) and len(data_bad) == len(pl["gagal_lines"])
    t += f"\n\n{BAR}\n🎯 Pilih untuk nomor yang GAGAL:"
    if not semua_data_bad:
        # Kalau semua gagal karena ICCID/nomor, kirim ulang baris yang sama = gagal lagi. Sembunyikan.
        t += "\n🔁 KIRIM ULANG = SEMUA nomor gagal diproses lagi (diajukan ke admin)."
    if data_bad:
        t += "\n🔧 PERBAIKI & KIRIM ULANG = tempel lagi nomor yang SUDAH DIPERBAIKI."
    t += ("\n✏️ PILIH SEBAGIAN = sebagian kirim ulang, sisanya kembalikan saldo."
          "\n💰 KEMBALIKAN SALDO = SEMUA nominal gagal tidak dipotong dari saldo.")
    return t

def pilihan_gagal_kb(uid, pl):
    # v133: kalau ada ICCID/nomor yang salah -> tombol PERBAIKI. Kalau SEMUA gagal karena
    # ICCID/nomor, tombol KIRIM ULANG SEMUA disembunyikan (kirim ulang baris yang sama = gagal lagi).
    data_bad = [l for l in pl["gagal_lines"] if sebab_gabungan(l, pl["provider"])]
    semua_data_bad = bool(data_bad) and len(data_bad) == len(pl["gagal_lines"])
    rows = []
    if not semua_data_bad:
        rows.append([InlineKeyboardButton(
            f"🔁 KIRIM ULANG SEMUA ({len(pl['gagal_lines'])})",
            callback_data=f"pilihgagal_ulang_{uid}_{pl['provider']}")])
    if data_bad:
        rows.append([InlineKeyboardButton(
            f"🔧 PERBAIKI & KIRIM ULANG ({len(data_bad)})",
            callback_data=f"pilihgagal_perbaiki_{uid}_{pl['provider']}")])
    rows.append([InlineKeyboardButton(
        "✏️ PILIH SEBAGIAN",
        callback_data=f"pilihgagal_sebagian_{uid}_{pl['provider']}")])
    rows.append([InlineKeyboardButton(
        f"💰 KEMBALIKAN SALDO {rupiah(pl['gagal_nominal'])}",
        callback_data=f"pilihgagal_saldo_{uid}_{pl['provider']}")])
    return InlineKeyboardMarkup(rows)

async def kirim_pesan_pilihan(ctx, uid, pl):
    try:
        await ctx.bot.send_message(uid, pilihan_gagal_teks(uid, pl),
                                   reply_markup=pilihan_gagal_kb(uid, pl))
    except Exception as e:
        logging.warning("kirim pilihan gagal: %s", e)

async def kirim_hasil_dan_pilihan(ctx, uid, provider, sukses_lines, gagal_lines,
                                  sukses_nominal, gagal_nominal, total, alasan=""):
    # v123: hasil sukses + gagal dikirim ke MEMBER, member yang pilih kirim ulang / kembalikan saldo.
    pl = {"provider": provider, "sukses_lines": sukses_lines, "gagal_lines": gagal_lines,
          "sukses_nominal": sukses_nominal, "gagal_nominal": gagal_nominal,
          "total": total, "alasan": alasan, "ts": time.time(), "ingatkan": 0}
    set_pilihan_gagal(uid, pl)
    await kirim_pesan_pilihan(ctx, uid, pl)

async def finalisasi_hasil_pilihan(ctx, uid, pl):
    # v123: potong HANYA nominal sukses. Nominal gagal tidak dipotong (refund = tidak dipotong).
    provider = pl["provider"]
    sukses_nominal = pl["sukses_nominal"]
    sukses_lines, gagal_lines = pl["sukses_lines"], pl["gagal_lines"]
    total_pcs = len(sukses_lines) + len(gagal_lines)
    saldo = get_saldo(uid)
    potong = min(saldo, sukses_nominal)
    if potong > 0:
        add_saldo(uid, -potong)
    sisa = get_saldo(uid)
    sisa_bayar = max(sukses_nominal - potong, 0)
    if sisa_bayar > 0:
        tambah_tunggakan(uid, sisa_bayar)
    o = find_order(uid, provider)
    nama = (o or {}).get("name", "")
    catat_event(uid, nama, "sukses", provider, len(sukses_lines), sukses_nominal)
    if gagal_lines:
        catat_event(uid, nama, "gagal", provider, len(gagal_lines), pl["gagal_nominal"])
    hapus_draft_duplikat(uid, provider, total_pcs)
    pop_order(uid, provider)
    if sukses_lines:
        catat_status_nomor(uid, provider, sukses_lines, "sukses")
    if gagal_lines:
        catat_status_nomor(uid, provider, gagal_lines, "gagal")
    return potong, sisa, sisa_bayar

async def _proses_pilihan_tempel(update, ctx, uid, pl, lines, mode):
    # v133: inti tempel pilihan member — "sebagian" (tempel subset) & "perbaiki" (tempel yang sudah benar).
    # Baris yang DITEMPEL yang dipakai kirim ulang (koreksi member tidak dibuang lagi).
    # Baris gagal yang tidak tercakup = kembalikan saldo.
    gagal_lines = pl["gagal_lines"]
    provider = pl["provider"]
    if mode == "perbaiki":
        # Yang ditempel masih salah -> tolak, pilihan tetap jalan, member tempel ulang yang benar.
        masih = [(l, sebab_gabungan(l, provider)) for l in lines if sebab_gabungan(l, provider)]
        if masih:
            await update.message.reply_text(
                "❌ MASIH SALAH — perbaiki dulu nomor ini:\n"
                + "\n".join(f"{l} — {s}" for l, s in masih)
                + "\n\nTempel ulang yang sudah benar.", reply_markup=back_kb())
            return MENU
    gagal_norms = {norm_nomor(l): l for l in gagal_lines}
    gagal_icc = {norm_iccid(l): l for l in gagal_lines}
    ulang, asing, tercakup = [], [], set()
    for l in lines:
        hit = gagal_norms.get(norm_nomor(l)) or gagal_icc.get(norm_iccid(l))
        if hit and hit not in tercakup:
            tercakup.add(hit)
            ulang.append(l)
        elif not hit:
            asing.append(l)
    if asing:
        await update.message.reply_text(
            "Nomor ini TIDAK ADA di daftar gagal:\n" + "\n".join(asing)
            + "\n\nTempel ulang nomor yang ada di daftar gagal.", reply_markup=back_kb())
        return MENU
    if not ulang:
        await update.message.reply_text(
            "Tidak ada nomor yang bisa dibaca. Tempel nomor gagal yang mau kirim ulang.",
            reply_markup=back_kb())
        return MENU
    refund_lines = [g for g in gagal_lines if g not in tercakup]
    unit = pl["gagal_nominal"] // max(len(gagal_lines), 1)
    refund_nominal = unit * len(refund_lines)
    pop_pilihan_gagal(uid)
    potong, sisa, sisa_bayar = await finalisasi_hasil_pilihan(ctx, uid, pl)
    u = update.effective_user
    set_ulang_pending(uid, {"items": [{"provider": provider, "lines": ulang}],
                              "name": u.full_name, "username": u.username or "",
                              "msg_id": None, "ts": time.time()})
    await _ajukan_ulang_ke_admin(ctx, uid, u.full_name, u.username or "",
                                 [{"provider": provider, "lines": ulang}])
    judul = "PERBAIKI & KIRIM ULANG" if mode == "perbaiki" else "PILIH SEBAGIAN"
    await update.message.reply_text(
        f"✅ {judul} ({provider})\n"
        f"🔁 KIRIM ULANG ({len(ulang)}) diajukan ke admin.\n"
        f"💰 KEMBALIKAN SALDO ({len(refund_lines)}) = {rupiah(refund_nominal)} tidak dipotong.\n"
        f"Sukses dipotong {rupiah(potong)} | Sisa saldo {rupiah(sisa)}"
        + (f"\n⚠️ SISA BAYAR: {rupiah(sisa_bayar)} — lunasi lewat 💰 BAYAR SISA." if sisa_bayar else ""),
        reply_markup=menu_kb(uid=uid))
    for adm in semua_admin():
        try:
            await ctx.bot.send_message(adm,
                f"ℹ️ Member {u.full_name} (@{u.username or '-'}) | ID: {uid} pilih {judul} "
                f"({provider}): kirim ulang {len(ulang)}, kembalikan saldo {len(refund_lines)} = {rupiah(refund_nominal)}.")
        except Exception:
            pass
    return MENU

async def proses_pilihan_sebagian(update, ctx, uid, pl, lines):
    # v124: member tempel subset gagal -> subset itu kirim ulang, sisanya kembalikan saldo.
    return await _proses_pilihan_tempel(update, ctx, uid, pl, lines, "sebagian")

async def proses_pilihan_perbaiki(update, ctx, uid, pl, lines):
    # v133: member tempel nomor yang SUDAH DIPERBAIKI -> yang itu kirim ulang, sisanya kembalikan saldo.
    return await _proses_pilihan_tempel(update, ctx, uid, pl, lines, "perbaiki")

async def auto_refund_kedaluwarsa(ctx, uid, pl):
    # v124: pilihan tidak dipilih 24 jam -> otomatis kembalikan saldo.
    pop_pilihan_gagal(uid)
    potong, sisa, sisa_bayar = await finalisasi_hasil_pilihan(ctx, uid, pl)
    try:
        await ctx.bot.send_message(uid,
            f"⏰ 24 JAM TIDAK DIPILIH — OTOMATIS KEMBALIKAN SALDO ({pl['provider']})\n"
            f"Sukses ({len(pl['sukses_lines'])}): dipotong {rupiah(potong)}.\n"
            f"Gagal ({len(pl['gagal_lines'])}): {rupiah(pl['gagal_nominal'])} TIDAK dipotong dari saldo.\n"
            f"Sisa saldo: {rupiah(sisa)}"
            + (f"\n⚠️ SISA BAYAR: {rupiah(sisa_bayar)} — lunasi lewat 💰 BAYAR SISA." if sisa_bayar else ""))
    except Exception as e:
        logging.warning("notify auto-refund: %s", e)
    for adm in semua_admin():
        try:
            await ctx.bot.send_message(adm,
                f"ℹ️ Pilihan member ID {uid} ({pl['provider']}) kedaluwarsa 24 jam — "
                f"otomatis KEMBALIKAN SALDO. Gagal {len(pl['gagal_lines'])} = {rupiah(pl['gagal_nominal'])} tidak dipotong.")
        except Exception:
            pass
    return potong, sisa, sisa_bayar

async def libur_cmd(update, ctx):
    # v126: /libur - bot libur seharian (tutup + alasan libur).
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /libur.")
        return
    args = ctx.args or []
    m = load_json_file(TUTUP_FILE, {})
    if not args:
        if m.get("libur"):
            await update.message.reply_text(f"🏖️ Bot sedang LIBUR.\nAlasan: {m.get('libur_alasan', '-')}\nMatikan: /libur off")
        else:
            await update.message.reply_text("Bot tidak libur. Nyalakan: /libur <alasan>")
        return
    if args[0].lower() == "off":
        m.pop("libur", None)
        m.pop("libur_alasan", None)
        save_json_file(TUTUP_FILE, m)
        catat_logadmin(update.effective_user.id, "libur", "off")
        await update.message.reply_text("Libur dimatikan. Bot ikut jam kerja normal. ✅")
        return
    alasan = " ".join(args)
    m["libur"] = True
    m["libur_alasan"] = alasan
    save_json_file(TUTUP_FILE, m)
    catat_logadmin(update.effective_user.id, "libur", alasan)
    await update.message.reply_text(f"🏖️ Bot LIBUR.\nAlasan: {alasan}\nMatikan: /libur off")

async def setbonus_cmd(update, ctx):
    # v126: /setbonus - harga khusus per member.
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /setbonus.")
        return
    args = ctx.args or []
    if not args:
        await update.message.reply_text("Format: /setbonus <id> <provider> <harga>\nLihat: /setbonus <id>\nHapus: /setbonus <id> <provider> reset")
        return
    try:
        uid = str(int(re.sub(r"\D", "", args[0])))
    except Exception:
        await update.message.reply_text("ID member harus angka. Contoh: /setbonus 9127928652 ISAT 4000")
        return
    b = load_bonus()
    if len(args) == 1:
        cur = b.get(uid, {})
        if not cur:
            await update.message.reply_text(f"Member {uid} belum punya harga khusus (pakai harga global).")
        else:
            await update.message.reply_text(f"Harga khusus member {uid}:\n" + "\n".join(f"{p}: {rupiah(v)}" for p, v in cur.items()))
        return
    if len(args) < 3:
        await update.message.reply_text("Format: /setbonus <id> <provider> <harga>\nContoh: /setbonus 9127928652 ISAT 4000")
        return
    p = normal_provider(args[1])
    if not p:
        await update.message.reply_text("Provider tidak dikenal. Pakai: ISAT / TRI / XL / AXIS / SMARTFREN")
        return
    if args[2].lower() == "reset":
        if uid in b and p in b[uid]:
            del b[uid][p]
            if not b[uid]:
                del b[uid]
            save_json_file(BONUS_FILE, b)
        catat_logadmin(update.effective_user.id, "setbonus", f"{uid} {p} reset")
        await update.message.reply_text(f"Harga khusus {p} member {uid} dihapus, kembali ke harga global.")
        return
    try:
        nominal = int(re.sub(r"\D", "", args[2]))
    except Exception:
        await update.message.reply_text("Harga harus angka. Contoh: /setbonus 9127928652 ISAT 4000")
        return
    b.setdefault(uid, {})[p] = nominal
    save_json_file(BONUS_FILE, b)
    catat_logadmin(update.effective_user.id, "setbonus", f"{uid} {p} {nominal}")
    await update.message.reply_text(f"✅ Harga khusus member {uid}: {p} = {rupiah(nominal)} / PCS.")

async def setmodal_cmd(update, ctx):
    # v126: /setmodal - modal per provider untuk /untung.
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /setmodal.")
        return
    args = ctx.args or []
    mod = load_modal()
    if not args:
        h = load_harga()
        baris = ["Modal per provider (untuk /untung):"]
        for p in ("ISAT", "TRI", "XL/AXIS", "SMARTFREN"):
            baris.append(f"{p}: modal {rupiah(mod.get(p, 0))} | harga {rupiah(h.get(p, 0))}")
        baris.append("\nFormat: /setmodal <provider> <modal>")
        await update.message.reply_text("\n".join(baris))
        return
    if len(args) < 2:
        await update.message.reply_text("Format: /setmodal <provider> <modal>\nContoh: /setmodal ISAT 3500")
        return
    p = normal_provider(args[0])
    if not p:
        await update.message.reply_text("Provider tidak dikenal. Pakai: ISAT / TRI / XL / AXIS / SMARTFREN")
        return
    try:
        nominal = int(re.sub(r"\D", "", args[1]))
    except Exception:
        await update.message.reply_text("Modal harus angka. Contoh: /setmodal ISAT 3500")
        return
    mod[p] = nominal
    save_json_file(MODAL_FILE, mod)
    catat_logadmin(update.effective_user.id, "setmodal", f"{p} {nominal}")
    await update.message.reply_text(f"✅ Modal {p} = {rupiah(nominal)} / PCS.")

async def untung_cmd(update, ctx):
    # v126: /untung - laba dari nomor sukses (harga - modal), sebelum promo.
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /untung.")
        return
    mod = load_modal()
    st = load_status_nomor()
    per_prov = {}
    total = 0
    for e in st.values():
        if e.get("status") != "sukses":
            continue
        p = e.get("provider", "-")
        laba = harga_satuan(e.get("uid"), p) - int(mod.get(p, 0))
        per_prov[p] = per_prov.get(p, 0) + laba
        total += laba
    baris = ["💰 UNTUNG (nomor sukses, harga - modal, sebelum promo):\n"]
    if not per_prov:
        baris.append("Belum ada nomor sukses tercatat.")
    else:
        for p in ("ISAT", "TRI", "XL/AXIS", "SMARTFREN"):
            if p in per_prov:
                baris.append(f"{p}: {rupiah(per_prov[p])}")
        baris.append(f"\nTOTAL: {rupiah(total)}")
        baris.append("Set modal: /setmodal <provider> <modal>")
    await update.message.reply_text("\n".join(baris))

async def setpromo_cmd(update, ctx):
    # v126: /setpromo - atur promo global.
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /setpromo.")
        return
    args = ctx.args or []
    if not args:
        await update.message.reply_text(promo_text() + "\n\nFormat: /setpromo <min_pcs> <potongan>\nMatikan: /setpromo off")
        return
    if args[0].lower() == "off":
        save_json_file(PROMO_FILE, {"min_pcs": 50, "potongan": 0})
        catat_logadmin(update.effective_user.id, "setpromo", "off")
        await update.message.reply_text("Promo dimatikan.")
        return
    if len(args) < 2:
        await update.message.reply_text("Format: /setpromo <min_pcs> <potongan>\nContoh: /setpromo 50 500")
        return
    try:
        min_pcs = int(args[0])
        pot = int(re.sub(r"\D", "", args[1]))
    except Exception:
        await update.message.reply_text("Angka tidak valid. Contoh: /setpromo 50 500")
        return
    save_json_file(PROMO_FILE, {"min_pcs": min_pcs, "potongan": pot})
    catat_logadmin(update.effective_user.id, "setpromo", f"{min_pcs} {pot}")
    await update.message.reply_text(f"✅ {promo_text()}")

async def template_cmd(update, ctx):
    # v126: /template - simpan / lihat template pesan admin.
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /template.")
        return
    args = ctx.args or []
    t = load_json_file(TEMPLATE_FILE, {})
    if not args:
        if not t:
            await update.message.reply_text("Belum ada template. Simpan: /template <nama> <teks>\nContoh: /template sukses Order sukses, terima kasih 🙏")
        else:
            await update.message.reply_text("Template tersimpan:\n" + "\n".join(f"/template {k}" for k in t))
        return
    nama = args[0].lower()
    if len(args) == 1:
        if nama in t:
            await update.message.reply_text(f"Template {nama}:\n\n{t[nama]}")
        else:
            await update.message.reply_text(f"Template {nama} tidak ada. Lihat daftar: /template")
        return
    t[nama] = " ".join(args[1:])
    save_json_file(TEMPLATE_FILE, t)
    catat_logadmin(update.effective_user.id, "template", nama)
    await update.message.reply_text(f"✅ Template {nama} disimpan.")

async def pindah_cmd(update, ctx):
    # v126: /pindah - pindahkan order member ke provider lain (total dihitung ulang).
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /pindah.")
        return
    args = ctx.args or []
    if len(args) < 2:
        await update.message.reply_text("Format: /pindah <id> <provider_tujuan>\nAtau: /pindah <id> <dari> <ke>")
        return
    try:
        uid = int(re.sub(r"\D", "", args[0]))
    except Exception:
        await update.message.reply_text("ID member harus angka.")
        return
    orders = get_orders(uid)
    if not orders:
        await update.message.reply_text(f"Member {uid} tidak punya order tertunda.")
        return
    if len(args) == 2:
        if len(orders) > 1:
            await update.message.reply_text("Member punya lebih dari 1 order. Pakai: /pindah <id> <dari> <ke>")
            return
        dari = orders[0]["provider"]
        ke = normal_provider(args[1])
    else:
        dari = normal_provider(args[1])
        ke = normal_provider(args[2])
    if not ke or not dari:
        await update.message.reply_text("Provider tidak dikenal. Pakai: ISAT / TRI / XL / AXIS / SMARTFREN")
        return
    o = find_order(uid, dari)
    if not o:
        await update.message.reply_text(f"Tidak ada order {dari} untuk member {uid}.")
        return
    if dari == ke:
        await update.message.reply_text("Provider tujuan sama dengan asal.")
        return
    pop_order(uid, dari)
    o["provider"] = ke
    o["total"], _ = total_harga(ke, o.get("pcs", 0), uid)
    save_order(uid, o)
    catat_logadmin(update.effective_user.id, "pindah", f"{uid} {dari}->{ke}")
    try:
        await ctx.bot.send_message(uid, f"ℹ️ Order kamu dipindahkan admin: {dari} -> {ke}. Total baru: {rupiah(o['total'])}.")
    except Exception:
        pass
    await update.message.reply_text(f"✅ Order member {uid} dipindah {dari} -> {ke}. Total baru: {rupiah(o['total'])}.")

async def setlimit_cmd(update, ctx):
    # v126: /setlimit - batas PCS per order (global / per member).
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /setlimit.")
        return
    args = ctx.args or []
    d = load_json_file(LIMIT_FILE, {})
    if not args:
        baris = [f"Limit global: {d.get('global', 0) or 'tidak ada'} PCS per order"]
        pm = d.get("per_member", {})
        if pm:
            baris.append("Per member: " + ", ".join(f"{k}={v}" for k, v in pm.items()))
        baris.append("\nFormat: /setlimit <pcs> (global) | /setlimit <id> <pcs> (per member) | /setlimit <id> 0 (hapus)")
        await update.message.reply_text("\n".join(baris))
        return
    if len(args) == 1:
        try:
            pcs = int(args[0])
        except Exception:
            await update.message.reply_text("Format: /setlimit <pcs>")
            return
        d["global"] = pcs
        save_json_file(LIMIT_FILE, d)
        catat_logadmin(update.effective_user.id, "setlimit", f"global {pcs}")
        await update.message.reply_text(f"✅ Limit global: {pcs} PCS per order." if pcs else "✅ Limit global dihapus.")
        return
    try:
        uid = str(int(re.sub(r"\D", "", args[0])))
        pcs = int(args[1])
    except Exception:
        await update.message.reply_text("Format: /setlimit <id> <pcs>")
        return
    pm = d.setdefault("per_member", {})
    if pcs <= 0:
        pm.pop(uid, None)
        save_json_file(LIMIT_FILE, d)
        await update.message.reply_text(f"Limit per member {uid} dihapus (pakai limit global).")
    else:
        pm[uid] = pcs
        save_json_file(LIMIT_FILE, d)
        catat_logadmin(update.effective_user.id, "setlimit", f"{uid} {pcs}")
        await update.message.reply_text(f"✅ Limit member {uid}: {pcs} PCS per order.")

async def catat_cmd(update, ctx):
    # v126: /catat - catat order manual (di luar bot). Tidak mengubah saldo.
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /catat.")
        return
    args = ctx.args or []
    if not args:
        items = load_catatan()[-10:]
        if not items:
            await update.message.reply_text("Belum ada catatan. Format: /catat <id> <provider> <pcs> <sukses|gagal> [keterangan]")
            return
        baris = ["📝 CATATAN MANUAL (10 terakhir):"]
        for e in reversed(items):
            tgl = time.strftime("%d-%m %H:%M", time.localtime(e.get("ts", 0)))
            baris.append(f"{tgl} | ID {e['uid']} | {e['provider']} {e['pcs']} PCS {e['status']} | {e.get('ket', '-')}")
        await update.message.reply_text("\n".join(baris))
        return
    if len(args) < 4:
        await update.message.reply_text("Format: /catat <id> <provider> <pcs> <sukses|gagal> [keterangan]")
        return
    try:
        uid = int(re.sub(r"\D", "", args[0]))
        pcs = int(args[2])
    except Exception:
        await update.message.reply_text("ID dan PCS harus angka. Contoh: /catat 9127928652 ISAT 10 sukses via WA")
        return
    p = normal_provider(args[1])
    status = args[3].lower()
    if not p or status not in ("sukses", "gagal"):
        await update.message.reply_text("Provider / status tidak valid. Status: sukses / gagal.")
        return
    d = load_catatan()
    d.append({"ts": time.time(), "uid": uid, "provider": p, "pcs": pcs, "status": status,
              "ket": " ".join(args[4:]) or "-", "admin": update.effective_user.id})
    save_json_file(CATATAN_FILE, d[-200:])
    catat_logadmin(update.effective_user.id, "catat", f"{uid} {p} {pcs} {status}")
    await update.message.reply_text(f"✅ Dicatat: ID {uid} | {p} {pcs} PCS {status}.\nCatatan ini tidak mengubah saldo.")

async def blokir_cmd(update, ctx):
    # v126: /blokir - blokir / buka blokir member.
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /blokir.")
        return
    args = ctx.args or []
    b = load_json_file(BLOCKED_FILE, {})
    if not args:
        if not b:
            await update.message.reply_text("Tidak ada member yang diblokir.")
        else:
            baris = ["⛔ MEMBER DIBLOKIR:"]
            for uid, e in b.items():
                baris.append(f"ID {uid} | {e.get('alasan', '-')}")
            baris.append("\nBuka blokir: /blokir <id> buka")
            await update.message.reply_text("\n".join(baris))
        return
    try:
        uid = int(re.sub(r"\D", "", args[0]))
    except Exception:
        await update.message.reply_text("ID member harus angka. Contoh: /blokir 9127928652 spam")
        return
    if is_admin(uid):
        await update.message.reply_text("Tidak bisa blokir admin.")
        return
    if len(args) > 1 and args[1].lower() == "buka":
        if str(uid) in b:
            del b[str(uid)]
            save_json_file(BLOCKED_FILE, b)
            catat_logadmin(update.effective_user.id, "blokir", f"{uid} buka")
            try:
                await ctx.bot.send_message(uid, "✅ Blokir kamu dibuka admin. Silahkan /start lagi.")
            except Exception:
                pass
            await update.message.reply_text(f"✅ Blokir member {uid} dibuka.")
        else:
            await update.message.reply_text(f"Member {uid} tidak diblokir.")
        return
    alasan = " ".join(args[1:]) or "Diblokir admin."
    b[str(uid)] = {"alasan": alasan, "ts": time.time(), "admin": update.effective_user.id}
    save_json_file(BLOCKED_FILE, b)
    catat_logadmin(update.effective_user.id, "blokir", f"{uid} {alasan}")
    try:
        await ctx.bot.send_message(uid, f"⛔ Akun kamu diblokir admin. Alasan: {alasan}")
    except Exception:
        pass
    await update.message.reply_text(f"⛔ Member {uid} diblokir. Alasan: {alasan}")

async def logadmin_cmd(update, ctx):
    # v126: /logadmin - lihat jejak aksi admin.
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /logadmin.")
        return
    args = ctx.args or []
    if args and args[0].lower() == "hapus":
        save_json_file(LOGADMIN_FILE, [])
        await update.message.reply_text("Log admin dihapus.")
        return
    d = load_json_file(LOGADMIN_FILE, [])
    n = 15
    if args:
        try:
            n = max(1, min(int(args[0]), 50))
        except Exception:
            pass
    if not d:
        await update.message.reply_text("Belum ada log admin.")
        return
    baris = [f"📋 LOG ADMIN ({min(n, len(d))} terakhir):"]
    for e in reversed(d[-n:]):
        tgl = time.strftime("%d-%m %H:%M", time.localtime(e.get("ts", 0)))
        baris.append(f"{tgl} | admin {e.get('admin')} | {e.get('aksi')} | {e.get('detail', '')}")
    await update.message.reply_text("\n".join(baris))

async def proses_cmd(update, ctx):
    # v126: /proses - tandai order sedang diproses + kabari member.
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /proses.")
        return
    args = ctx.args or []
    if not args:
        baris = ["⏳ ORDER SEDANG DIPROSES:"]
        ada = False
        for uid_s, lst in load_orders().items():
            for o in lst:
                if o.get("status") == "diproses":
                    ada = True
                    baris.append(f"ID {uid_s} | {o.get('name', '')} | {o['provider']} {o.get('pcs', 0)} PCS")
        if not ada:
            baris.append("Tidak ada.")
        await update.message.reply_text("\n".join(baris))
        return
    try:
        uid = int(re.sub(r"\D", "", args[0]))
    except Exception:
        await update.message.reply_text("ID member harus angka. Contoh: /proses 9127928652 ISAT")
        return
    orders = get_orders(uid)
    if not orders:
        await update.message.reply_text(f"Member {uid} tidak punya order tertunda.")
        return
    if len(args) > 1:
        p = normal_provider(args[1])
    elif len(orders) == 1:
        p = orders[0]["provider"]
    else:
        await update.message.reply_text("Member punya lebih dari 1 order. Pakai: /proses <id> <provider>")
        return
    o = find_order(uid, p)
    if not o:
        await update.message.reply_text(f"Tidak ada order {p} untuk member {uid}.")
        return
    pop_order(uid, p)
    o["status"] = "diproses"
    save_order(uid, o)
    catat_logadmin(update.effective_user.id, "proses", f"{uid} {p}")
    try:
        await ctx.bot.send_message(uid, f"⏳ Order kamu ({p} {o.get('pcs', 0)} PCS) SEDANG DIPROSES admin. Mohon tunggu.")
    except Exception:
        pass
    await update.message.reply_text(f"✅ Order {p} member {uid} ditandai SEDANG DIPROSES.")

async def infogangguan_cmd(update, ctx):
    # v126: /infogangguan - broadcast info gangguan ke semua member.
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /infogangguan.")
        return
    args = ctx.args or []
    cur = load_json_file(GANGGUAN_FILE, {})
    if not args:
        if cur.get("aktif"):
            await update.message.reply_text(f"⚠️ Gangguan aktif:\n{cur.get('pesan')}\nMatikan: /infogangguan off")
        else:
            await update.message.reply_text("Tidak ada gangguan aktif. Kirim: /infogangguan <pesan>")
        return
    if args[0].lower() == "off":
        save_json_file(GANGGUAN_FILE, {"aktif": False, "pesan": ""})
        catat_logadmin(update.effective_user.id, "infogangguan", "off")
        await update.message.reply_text("Info gangguan dimatikan.")
        return
    pesan = " ".join(args)
    save_json_file(GANGGUAN_FILE, {"aktif": True, "pesan": pesan, "ts": time.time()})
    catat_logadmin(update.effective_user.id, "infogangguan", pesan)
    target = set()
    for uid_s in load_saldo():
        target.add(int(uid_s))
    for uid_s in load_orders():
        target.add(int(uid_s))
    terkirim = 0
    for uid in sorted(target):
        if is_admin(uid):
            continue
        try:
            await ctx.bot.send_message(uid, f"⚠️ INFO GANGGUAN\n\n{pesan}\n\nMohon bersabar, admin sedang menangani. 🙏")
            terkirim += 1
        except Exception:
            pass
    await update.message.reply_text(f"✅ Info gangguan terkirim ke {terkirim} member.")

async def restore_cmd(update, ctx):
    # v126: /restore - petunjuk restore. Implementasi: restore_doc (v97) -
    # admin kirim file backup JSON sebagai dokumen, langsung dipulihkan.
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /restore.")
        return
    args = ctx.args or []
    if args and args[0].lower() == "batal":
        await update.message.reply_text("Tidak ada restore tertunda. Restore jalan begitu file backup dikirim.")
        return
    await update.message.reply_text(
        "📦 RESTORE: kirim file backup JSON sebagai dokumen ke chat ini, file langsung dipulihkan (JSON divalidasi dulu).\n\nFile yang diterima:\n" + ", ".join(BACKUP_FILES) + "\n\nAmbil file backup dari /backup.")

async def setdp_cmd(update, ctx):
    # v126: /setdp - atur persen DP minimal.
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /setdp.")
        return
    args = ctx.args or []
    if not args:
        await update.message.reply_text(f"DP minimal sekarang: {dp_persen()}%\nUbah: /setdp <persen>\nContoh: /setdp 50")
        return
    try:
        persen = int(args[0])
    except Exception:
        await update.message.reply_text("Persen harus angka. Contoh: /setdp 50")
        return
    if not 0 <= persen <= 100:
        await update.message.reply_text("Persen harus 0-100.")
        return
    save_json_file(DP_FILE, {"persen": persen})
    catat_logadmin(update.effective_user.id, "setdp", str(persen))
    await update.message.reply_text(f"✅ DP minimal diubah ke {persen}%.")

KEYWORD_LAST = {}

async def keyword_group(update, ctx):
    # v126: auto-reply keyword di grup BIOMETRIK DSE (HARGA / FORMAT / PROMO / JAM / BANTUAN).
    try:
        if update.effective_user and update.effective_user.is_bot:
            return
        chat = update.effective_chat
        if not chat or chat.type not in ("group", "supergroup"):
            return
        now = time.time()
        if now - KEYWORD_LAST.get(chat.id, 0) < 30:
            return
        kata = re.sub(r"[^A-Z0-9 ]", " ", (update.message.text or "").upper()).strip()
        kata = re.sub(r"\s+", " ", kata)
        if kata in ("HARGA", "CEK HARGA"):
            balasan = "💰 " + harga_text()
        elif kata in ("FORMAT", "CARA LIST", "LIST"):
            balasan = ("📋 CARA LIST:\nNOMOR SPASI 4 ICCID TERAKHIR\n"
                       "Contoh: 085712345678 1234\nKirim list lewat bot @list_bio_dse_bot, pencet 📝 REGISTRASI.")
        elif kata == "PROMO":
            balasan = "🎁 " + promo_text()
        elif kata in ("JAM", "JAM KERJA"):
            balasan = "🕐 JAM KERJA: 08:00 - 00:00 WIB. Di luar jam itu bot tutup otomatis."
        elif kata in ("BANTUAN", "HELP"):
            balasan = "🆘 BANTUAN: tulis kendala kamu di sini, admin akan bantu. Atau chat bot @list_bio_dse_bot."
        elif kata == "SALDO":
            balasan = "💳 Cek saldo di chat pribadi bot @list_bio_dse_bot, pencet 💳 SALDO SAYA."
        elif kata in ("REGISTRASI", "DAFTAR"):
            balasan = "📝 REGISTRASI lewat chat pribadi bot @list_bio_dse_bot, pencet 📝 REGISTRASI."
        else:
            return
        KEYWORD_LAST[chat.id] = now
        await update.message.reply_text(balasan)
    except Exception as e:
        logging.warning("keyword_group: %s", e)

async def panel_cmd(update, ctx):
    # v125: dashboard admin 1 pesan.
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /panel.")
        return
    orders = load_orders()
    n_order = sum(len(v) for v in orders.values())
    n_pcs = sum(o.get("pcs", 0) for v in orders.values() for o in v if isinstance(o, dict))
    pil = load_pilihan_gagal()
    ulang = load_ulang_pending()
    tung = load_tunggakan()
    tung_total = sum(v for v in tung.values() if isinstance(v, (int, float)))
    tung_n = sum(1 for v in tung.values() if isinstance(v, (int, float)) and v > 0)
    saldo = load_saldo()
    saldo_total = sum(v for v in saldo.values() if isinstance(v, (int, float)))
    st = load_status_nomor()
    today = wib_now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    gagal_hari_ini = sum(1 for e in st.values() if e.get("status") == "gagal" and e.get("ts", 0) >= today)
    sukses_hari_ini = sum(1 for e in st.values() if e.get("status") == "sukses" and e.get("ts", 0) >= today)
    await update.message.reply_text(
        f"📊 PANEL ADMIN — {wib_now().strftime('%d-%m-%Y %H:%M')} WIB\n\n"
        f"📦 Order tertunda: {n_order} order ({n_pcs} PCS)\n"
        f"⏳ Menunggu pilihan member: {len(pil)} (lihat /menunggu)\n"
        f"📥 Pengajuan kirim ulang: {len(ulang)}\n"
        f"💰 Tunggakan: {rupiah(tung_total)} ({tung_n} member)\n"
        f"💳 Total saldo member: {rupiah(saldo_total)}\n"
        f"📈 Hari ini: sukses {sukses_hari_ini} | gagal {gagal_hari_ini}\n"
        f"📝 Catatan manual: {len(load_catatan())}\n"
        f"🏖️ Libur: {'YA - ' + load_json_file(TUTUP_FILE, {}).get('libur_alasan', '') if load_json_file(TUTUP_FILE, {}).get('libur') else 'tidak'}\n"
        f"⚠️ Gangguan: {load_json_file(GANGGUAN_FILE, {}).get('pesan', 'tidak ada') if load_json_file(GANGGUAN_FILE, {}).get('aktif') else 'tidak ada'}")

async def pilihuntuk_cmd(update, ctx):
    # v125: admin putuskan pilihan member yang nyangkut (member tidak bisa dihubungi).
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /pilihuntuk.")
        return
    args = ctx.args or []
    if len(args) < 2:
        await update.message.reply_text(
            "Format: /pilihuntuk <id_member> <ulang|saldo|sebagian|perbaiki>\nContoh: /pilihuntuk 9127928652 perbaiki")
        return
    try:
        uid = int(re.sub(r"\D", "", args[0]))
        if uid <= 0:
            raise ValueError
    except Exception:
        await update.message.reply_text("ID member harus angka. Contoh: /pilihuntuk 9127928652 ulang")
        return
    aksi = args[1].lower()
    if aksi not in ("ulang", "saldo", "sebagian", "perbaiki"):
        await update.message.reply_text("Pilihan: ulang / saldo / sebagian / perbaiki. Contoh: /pilihuntuk 9127928652 perbaiki")
        return
    pl = load_pilihan_gagal().get(str(uid))
    if not pl:
        await update.message.reply_text(f"Tidak ada pilihan yang menunggu untuk member {uid}. Cek /menunggu.")
        return
    if aksi == "sebagian":
        set_pending(update.effective_user.id, {"step": "pilihuntuk_sebagian", "uid": uid,
                                               "provider": pl["provider"]})
        catat_logadmin(update.effective_user.id, "pilihuntuk", f"{uid} sebagian")
        await update.message.reply_text(
            f"✏️ PILIH SEBAGIAN untuk member {uid} ({pl['provider']})\n\n"
            f"Tempel nomor GAGAL yang mau KIRIM ULANG saja, satu nomor per baris.\n"
            f"Sisanya otomatis KEMBALIKAN SALDO.\n\nDaftar gagal:\n"
            + "\n".join(pl["gagal_lines"]) + "\n\nKetik ❌ BATAL untuk batal.")
        return
    if aksi == "perbaiki":
        # v133: admin suruh member perbaiki ICCID/nomor -> prompt perbaiki dikirim ke member.
        pl["mode"] = "perbaiki"
        set_pilihan_gagal(uid, pl)
        catat_logadmin(update.effective_user.id, "pilihuntuk", f"{uid} perbaiki")
        try:
            await ctx.bot.send_message(uid, perbaiki_prompt_text(pl))
        except Exception as e:
            logging.warning("notify pilihuntuk perbaiki: %s", e)
        await update.message.reply_text(f"✅ Prompt PERBAIKI dikirim ke member {uid}.")
        return
    o = find_order(uid, pl["provider"])
    nama = (o or {}).get("name", "") or f"ID {uid}"
    pop_pilihan_gagal(uid)
    potong, sisa, sisa_bayar = await finalisasi_hasil_pilihan(ctx, uid, pl)
    if aksi == "saldo":
        try:
            await ctx.bot.send_message(uid,
                f"ℹ️ Admin memilihkan KEMBALIKAN SALDO untuk kamu ({pl['provider']}).\n"
                f"Sukses dipotong {rupiah(potong)}. Gagal {rupiah(pl['gagal_nominal'])} tidak dipotong.\n"
                f"Sisa saldo: {rupiah(sisa)}")
        except Exception as e:
            logging.warning("notify pilihuntuk saldo: %s", e)
        catat_logadmin(update.effective_user.id, "pilihuntuk", f"{uid} saldo")
        await update.message.reply_text(
            f"✅ Dipilihkan KEMBALIKAN SALDO untuk {nama} (ID {uid}). "
            f"Sukses dipotong {rupiah(potong)}. Gagal {rupiah(pl['gagal_nominal'])} tidak dipotong.")
        return
    set_ulang_pending(uid, {"items": [{"provider": pl["provider"], "lines": pl["gagal_lines"]}],
                              "name": nama, "username": "", "msg_id": None, "ts": time.time()})
    await _ajukan_ulang_ke_admin(ctx, uid, nama, "", [{"provider": pl["provider"], "lines": pl["gagal_lines"]}])
    try:
        await ctx.bot.send_message(uid,
            f"ℹ️ Admin memilihkan KIRIM ULANG untuk kamu ({pl['provider']}).\n"
            f"{len(pl['gagal_lines'])} nomor gagal diajukan untuk diproses lagi. Tunggu persetujuan admin.")
    except Exception as e:
        logging.warning("notify pilihuntuk ulang: %s", e)
    catat_logadmin(update.effective_user.id, "pilihuntuk", f"{uid} ulang")
    await update.message.reply_text(
        f"✅ Dipilihkan KIRIM ULANG untuk {nama} (ID {uid}). "
        f"{len(pl['gagal_lines'])} nomor diajukan. Sukses dipotong {rupiah(potong)}.")

async def riwayatgagal_cmd(update, ctx):
    # v125: riwayat nomor gagal dari status per nomor.
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /riwayatgagal.")
        return
    st = load_status_nomor()
    gagal = {k: e for k, e in st.items() if e.get("status") == "gagal"}
    if ctx.args:
        try:
            uid = str(int(re.sub(r"\D", "", ctx.args[0])))
        except Exception:
            await update.message.reply_text("Format: /riwayatgagal <id_member>")
            return
        items = [(k, e) for k, e in gagal.items() if str(e.get("uid")) == uid]
        if not items:
            await update.message.reply_text(f"Tidak ada nomor gagal untuk member {uid}.")
            return
        items.sort(key=lambda kv: kv[1].get("ts", 0), reverse=True)
        baris = [f"❌ RIWAYAT GAGAL — ID {uid} ({len(items)} nomor)"]
        for k, e in items[:30]:
            tgl = time.strftime("%d-%m %H:%M", time.localtime(e.get("ts", 0)))
            baris.append(f"{e.get('line', '-')} | {e.get('provider', '-')} | percobaan {e.get('percobaan', 0)} | {tgl}")
        if len(items) > 30:
            baris.append(f"... dan {len(items) - 30} lagi")
        await update.message.reply_text("\n".join(baris))
        return
    if not gagal:
        await update.message.reply_text("Belum ada nomor gagal tercatat.")
        return
    from collections import defaultdict
    grup = defaultdict(list)
    for k, e in gagal.items():
        grup[str(e.get("uid"))].append(e)
    baris = ["❌ RIWAYAT GAGAL — SEMUA MEMBER\n"]
    for uid, items in sorted(grup.items(), key=lambda kv: -len(kv[1]))[:15]:
        prov = {}
        for e in items:
            prov[e.get("provider", "-")] = prov.get(e.get("provider", "-"), 0) + 1
        baris.append(f"ID {uid}: {len(items)} gagal (" + ", ".join(f"{k} {v}" for k, v in prov.items()) + ")")
    baris.append("\nDetail per member: /riwayatgagal <id>")
    await update.message.reply_text("\n".join(baris))

def limit_untuk(uid):
    # v126: /setlimit - limit per member, kalau tidak ada pakai limit global.
    d = load_json_file(LIMIT_FILE, {})
    pm = d.get("per_member", {})
    if str(uid) in pm:
        return int(pm[str(uid)])
    return int(d.get("global", 0) or 0)

def is_blokir(uid):
    return str(uid) in load_json_file(BLOCKED_FILE, {})

def catat_logadmin(admin_id, aksi, detail=""):
    # v126: /logadmin - jejak aksi admin.
    d = load_json_file(LOGADMIN_FILE, [])
    d.append({"ts": time.time(), "admin": int(admin_id), "aksi": aksi, "detail": str(detail)[:200]})
    save_json_file(LOGADMIN_FILE, d[-200:])

def load_catatan():
    return load_json_file(CATATAN_FILE, [])

async def menunggu_cmd(update, ctx):
    # v124: admin lihat pilihan member yang belum dipilih + auto-refund yang kedaluwarsa.
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /menunggu.")
        return
    for uid_s, pl in list(load_pilihan_gagal().items()):
        if time.time() - pl.get("ts", 0) > 86400:
            await auto_refund_kedaluwarsa(ctx, int(uid_s), pl)
    data = load_pilihan_gagal()
    if not data:
        await update.message.reply_text("Tidak ada pilihan member yang menunggu. ✅")
        return
    baris = ["⏳ MENUNGGU PILIHAN MEMBER\n"]
    for uid_s, pl in data.items():
        uid = int(uid_s)
        o = find_order(uid, pl["provider"])
        nama = (o or {}).get("name", "") or f"ID {uid}"
        umur = time.time() - pl.get("ts", 0)
        jam, menit = int(umur // 3600), int((umur % 3600) // 60)
        baris.append(f"{nama} (ID {uid}) — {pl['provider']}\n"
                     f"Sukses {len(pl['sukses_lines'])} | Gagal {len(pl['gagal_lines'])} = {rupiah(pl['gagal_nominal'])}\n"
                     f"Menunggu {jam}j {menit}m"
                     + (" | 🔧 lagi perbaiki" if pl.get("mode") == "perbaiki"
                          else (" | ✏️ lagi pilih sebagian" if pl.get("mode") == "sebagian" else "")))
    await update.message.reply_text("\n\n".join(baris))

async def pilihan_gagal_cb(update, ctx):
    # Member pencet 🔁 KIRIM ULANG / 💰 KEMBALIKAN SALDO di pesan hasil. Bukan admin.
    q = update.callback_query
    m = re.fullmatch(r"pilihgagal_(ulang|saldo|sebagian|perbaiki)_(\d+)_(.+)", q.data or "")
    if not m:
        await q.answer("Data tidak valid.")
        return
    aksi, uid, provider = m.group(1), int(m.group(2)), m.group(3)
    if update.effective_user.id != uid:
        await q.answer("Bukan untuk kamu.", show_alert=True)
        return
    pl = load_pilihan_gagal().get(str(uid))
    if not pl:
        await q.answer("Sesi pilihan sudah berakhir.")
        return
    u = update.effective_user
    if aksi == "perbaiki":
        # v133: member mau perbaiki ICCID/nomor -> minta tempel yang sudah benar.
        pl["mode"] = "perbaiki"
        set_pilihan_gagal(uid, pl)
        await q.answer("Tempel nomor yang sudah diperbaiki.")
        try:
            await q.edit_message_text(perbaiki_prompt_text(pl))
        except Exception:
            pass
        return
    if aksi == "sebagian":
        # v124: member mau pilih sebagian -> minta tempel subset nomor gagal.
        pl["mode"] = "sebagian"
        set_pilihan_gagal(uid, pl)
        await q.answer("Tempel nomor yang mau kirim ulang.")
        try:
            await q.edit_message_text(
                f"✏️ PILIH SEBAGIAN ({pl['provider']})\n\n"
                f"Tempel nomor GAGAL yang mau KIRIM ULANG saja, satu nomor per baris.\n"
                f"Sisanya otomatis KEMBALIKAN SALDO.\n\nDaftar gagal:\n"
                + "\n".join(pl["gagal_lines"])
                + "\n\nKetik ❌ BATAL untuk kembali ke pilihan.")
        except Exception:
            pass
        return
    pop_pilihan_gagal(uid)
    if aksi == "saldo":
        potong, sisa, sisa_bayar = await finalisasi_hasil_pilihan(ctx, uid, pl)
        try:
            await q.edit_message_text(
                f"✅ KEMBALIKAN SALDO DIPILIH\n\n"
                f"Sukses ({len(pl['sukses_lines'])}): dipotong {rupiah(potong)}.\n"
                f"Gagal ({len(pl['gagal_lines'])}): {rupiah(pl['gagal_nominal'])} TIDAK dipotong dari saldo.\n"
                f"Sisa saldo: {rupiah(sisa)}"
                + (f"\n⚠️ SISA BAYAR: {rupiah(sisa_bayar)} — lunasi lewat 💰 BAYAR SISA." if sisa_bayar else ""))
        except Exception:
            pass
        await q.answer("Saldo gagal tidak dipotong.")
        for adm in semua_admin():
            try:
                await ctx.bot.send_message(adm,
                    f"ℹ️ Member {u.full_name} (@{u.username or '-'}) | ID: {uid} pilih KEMBALIKAN SALDO "
                    f"({provider}). Sukses {len(pl['sukses_lines'])} dipotong {rupiah(potong)}. "
                    f"Gagal {len(pl['gagal_lines'])} = {rupiah(pl['gagal_nominal'])} tidak dipotong.")
            except Exception:
                pass
        return
    # aksi == "ulang": nomor yang sama diajukan ulang ke admin (tanpa cek bermasalah — admin sudah tahu ini gagal).
    potong, sisa, sisa_bayar = await finalisasi_hasil_pilihan(ctx, uid, pl)
    set_ulang_pending(uid, {"items": [{"provider": provider, "lines": pl["gagal_lines"]}],
                              "name": u.full_name, "username": u.username or "",
                              "msg_id": None, "ts": time.time()})
    await _ajukan_ulang_ke_admin(ctx, uid, u.full_name, u.username or "",
                                 [{"provider": provider, "lines": pl["gagal_lines"]}])
    try:
        await q.edit_message_text(
            f"✅ KIRIM ULANG DIAJUKAN\n\n"
            f"{len(pl['gagal_lines'])} nomor gagal diajukan ke admin untuk diproses lagi.\n"
            f"Sukses ({len(pl['sukses_lines'])}): dipotong {rupiah(potong)}.\n"
            f"⏳ Tunggu persetujuan admin."
            + (f"\n⚠️ SISA BAYAR: {rupiah(sisa_bayar)} — lunasi lewat 💰 BAYAR SISA." if sisa_bayar else ""))
    except Exception:
        pass
    await q.answer("Kirim ulang diajukan.")

async def proses_sukses(update, ctx, uid, provider, jumlah_sukses, gagal_lines=None, alasan=""):
    # 1. Hitung sukses & gagal dari total order.
    # 2. v123: kalau ada yang gagal, hasil + pilihan dikirim ke MEMBER. Member yang pilih
    #    kirim ulang / kembalikan saldo. Admin tidak transfer manual lagi.
    o = find_order(uid, provider)
    total_pcs = o.get("pcs") if o else jumlah_sukses
    sukses_nominal, h = total_harga(provider, jumlah_sukses, uid)
    gagal_pcs = max(0, total_pcs - jumlah_sukses)
    gagal_nominal, _ = total_harga(provider, gagal_pcs, uid)
    total, _ = total_harga(provider, total_pcs, uid)
    if gagal_nominal > 0:
        semua_lines = (o or {}).get("list", [])
        gagal_norms = {norm_nomor(l) for l in (gagal_lines or [])}
        gagal_icc = {norm_iccid(l) for l in (gagal_lines or [])}
        sukses_lines = [l for l in semua_lines
                         if norm_nomor(l) not in gagal_norms and norm_iccid(l) not in gagal_icc]
        gagal_final = [l for l in semua_lines
                       if norm_nomor(l) in gagal_norms or norm_iccid(l) in gagal_icc]
        await kirim_hasil_dan_pilihan(ctx, uid, provider, sukses_lines, gagal_final,
                                      sukses_nominal, gagal_nominal, total, alasan=alasan)
        await update.message.reply_text(
            f"Sukses: {jumlah_sukses} x {rupiah(h)} = {rupiah(sukses_nominal)}\n"
            f"Gagal: {gagal_pcs} x {rupiah(h)} = {rupiah(gagal_nominal)}\n"
            f"Hasil + pilihan sudah dikirim ke member. Menunggu pilihan member "
            f"(kirim ulang / kembalikan saldo).")
        return
    # Tidak ada yang gagal -> langsung potong saldo.
    await potong_sukses(update, ctx, uid, provider, jumlah_sukses, sukses_nominal, 0, 0, total, alasan=alasan)

async def potong_sukses(update, ctx, uid, provider, jumlah_sukses, sukses_nominal, gagal_pcs, gagal_nominal, total, alasan=""):
    # Potong saldo otomatis (total order) setelah admin mengembalikan nominal gagal.
    saldo = get_saldo(uid)
    potong = min(saldo, total)
    if potong > 0:
        add_saldo(uid, -potong)
    sisa = get_saldo(uid)
    # Sisa bayar order ini: yg sukses dikurangi yg sudah dibayar (potong dikurangi yg gagal dikembalikan).
    sisa_bayar = max(sukses_nominal - potong + gagal_nominal, 0)
    if sisa_bayar > 0:
        tambah_tunggakan(uid, sisa_bayar)
    nama = (find_order(uid, provider) or {}).get("name", "")
    catat_event(uid, nama, "sukses", provider, jumlah_sukses, sukses_nominal)
    if gagal_pcs > 0:
        catat_event(uid, nama, "gagal", provider, gagal_pcs, gagal_nominal)
    hapus_draft_duplikat(uid, provider, jumlah_sukses + gagal_pcs)
    pop_order(uid, provider)
    kb_struk = (rk([["💰 BAYAR SISA"], ["🔁 KIRIM ULANG"], ["⬅️ KEMBALI", "🏠 MENU"]]) if sisa_bayar
                else rk([["🔁 KIRIM ULANG"], ["⬅️ KEMBALI", "🏠 MENU"]]))
    try:
        await ctx.bot.send_message(uid,
            f"===== STRUK BIOMETRIK DSE =====\n"
            f"Tanggal: {wib_now().strftime('%d-%m-%Y %H:%M')} WIB\nMember ID: {uid}\n"
            f"PENGERJAAN SUKSES ✅\n"
            f"Provider: {provider} | PCS sukses: {jumlah_sukses}\n"
            f"Nominal sukses: {rupiah(sukses_nominal)}\n"
            f"Nominal gagal dikembalikan: {rupiah(gagal_nominal)}\n"
            + (f"Alasan gagal: {alasan}\n" if gagal_pcs > 0 and alasan else "")
            + f"Saldo terpotong: {rupiah(potong)}\n"
            f"Sisa saldo: {rupiah(sisa)}\n"
            + (f"⚠️ SISA BAYAR: {rupiah(sisa_bayar)} — tunggakan tercatat, lunasi lewat tombol 💰 BAYAR SISA di bawah.\n" if sisa_bayar else "")
            + f"\n"
            f"⚠️ SILAHKAN PERIKSA STATUS KARTU SATU PER SATU.\n"
            f"Kartu yang NON AKTIF, kirim ulang list-nya dengan tombol KIRIM ULANG di bawah.\n\nTERIMA KASIH 🙏",
            reply_markup=kb_struk)
    except Exception as e:
        logging.warning("notify sukses: %s", e)
    await update.message.reply_text(
        f"✅ SUKSES TERKIRIM — {provider} {jumlah_sukses} PCS = {rupiah(sukses_nominal)}\n"
        f"Gagal: {gagal_pcs} PCS = {rupiah(gagal_nominal)}\n"
        f"Potong {rupiah(potong)} | Sisa {rupiah(sisa)}"
        + (f"\nAlasan: {alasan}" if gagal_pcs > 0 and alasan else "")
        + (f"\n⚠️ SISA BAYAR {rupiah(sisa_bayar)} — tagih ke member" if sisa_bayar else ""))


def foto_di_state(state):
    async def h(update, ctx):
        await update.message.reply_text(
            "🤖 Di langkah ini bot nunggu teks / list, bukan foto. Kalau mau kirim bukti transfer, pencet 💳 TOP UP SALDO atau kirim fotonya di menu.")
        return state
    return h

# ---------- MENU /SUKSES & /GAGAL BARU (v82): member -> provider -> aksi ----------
async def setharga(update, ctx):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa ubah harga.")
        return
    if not ctx.args:
        await update.message.reply_text(harga_text() + "\n\nFormat: /setharga <provider> <harga>\nContoh: /setharga ISAT 4000\nBisa sekaligus: /setharga ISAT 4000 TRI 4200")
        return
    if len(ctx.args) % 2:
        await update.message.reply_text("Format: /setharga <provider> <harga>\nContoh: /setharga ISAT 4000")
        return
    harga = load_harga()
    out = []
    for i in range(0, len(ctx.args), 2):
        p = normal_provider(ctx.args[i])
        try:
            nominal = int(re.sub(r"\D", "", ctx.args[i + 1]))
        except Exception:
            nominal = 0
        if not p or nominal < 500:
            await update.message.reply_text(f"Provider / harga salah (minimal 500): {ctx.args[i]} {ctx.args[i + 1]}")
            return
        harga[p] = nominal
        out.append(f"{p} = {rupiah(nominal)}")
    save_harga(harga)
    catat_logadmin(update.effective_user.id, "setharga", " ".join(ctx.args))
    await update.message.reply_text("HARGA DIUBAH:\n" + "\n".join(out) + "\n\n" + harga_text())

async def laporan(update, ctx):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa lihat laporan.")
        return
    if ctx.args and ctx.args[0].lower() == "kemarin":
        tanggal = (wib_now() - timedelta(days=1)).strftime("%Y-%m-%d")
    elif ctx.args and re.fullmatch(r"\d{4}-\d{2}-\d{2}", ctx.args[0]):
        tanggal = ctx.args[0]
    else:
        tanggal = wib_now().strftime("%Y-%m-%d")
    await update.message.reply_text(laporan_text(tanggal))

async def leaderboard_cmd(update, ctx):
    await update.message.reply_text(leaderboard_text())

async def lang_cmd(update, ctx):
    uid = update.effective_user.id
    if not ctx.args:
        lang = get_lang(uid)
        await update.message.reply_text(
            f"Bahasa bot sekarang: {'Indonesia' if lang == 'id' else 'English'}.\nKetik /lang id (Indonesia) atau /lang en (English).")
        return
    arg = ctx.args[0].lower()
    if arg in ("id", "indonesia"):
        set_lang(uid, "id")
        await update.message.reply_text("Bahasa diubah ke Indonesia. ✅")
    elif arg in ("en", "english", "inggris"):
        set_lang(uid, "en")
        await update.message.reply_text("Language changed to English. ✅")
    else:
        await update.message.reply_text("Ketik /lang id atau /lang en.")

async def broadcast(update, ctx):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa broadcast.")
        return
    pesan = update.message.text.partition(" ")[2].strip()
    if not pesan:
        await update.message.reply_text("Format: /broadcast <pesan>\nContoh: /broadcast PROMO! Per 50 PCS potongan 500 / PCS.")
        return
    if len(pesan) > 4000:
        await update.message.reply_text(f"Pesan kepanjangan ({len(pesan)} karakter, maks 4000). Pendekin dulu baru /broadcast lagi.")
        return
    uids = set(load_riwayat().keys()) | set(load_orders().keys()) | set(load_saldo().keys())
    uids.discard(str(ADMIN_ID))
    ok = gagal = 0
    for uid_s in sorted(uids):
        try:
            await ctx.bot.send_message(int(uid_s), f"📣 INFO BIOMETRIK DSE:\n\n{pesan}")
            ok += 1
        except Exception:
            gagal += 1
        await asyncio.sleep(0.05)
    await update.message.reply_text(f"Broadcast terkirim ke {ok} member, gagal {gagal}.")

# ---------- LOOP LATAR v84: pengingat + laporan harian ----------
async def cek_pengingat(app):
    drafts = load_json_file(DRAFT_FILE, {})
    # Bersihkan draft basi (>24 jam) supaya tidak menumpuk.
    segar = {k: v for k, v in drafts.items() if not v.get("ts") or time.time() - v["ts"] <= 86400}
    if len(segar) != len(drafts):
        save_json_file(DRAFT_FILE, segar)
        drafts = segar
    remind = load_json_file(REMIND_FILE, {})
    berubah = False
    now = time.time()
    for uid_s, d in drafts.items():
        items = d.get("items") or []
        if not items:
            continue
        ts = d.get("ts")
        if not ts:
            continue
        umur = now - ts
        ringkas = ", ".join(f"{i['provider']} {i['pcs']} PCS" for i in items)
        base = f"{uid_s}_{ts}"
        if umur >= 3600 and base + "_m" not in remind:
            try:
                await app.bot.send_message(int(uid_s), L(int(uid_s),
                    f"🤖 PENGINGAT: Order {ringkas} kamu belum selesai. Pencet ▶️ LANJUTKAN ORDER di bot untuk lanjut bayar / kirim list.",
                    f"🤖 REMINDER: Your {ringkas} order is not finished yet. Tap ▶️ LANJUTKAN ORDER in the bot to continue payment / send list."))
            except Exception:
                pass
            remind[base + "_m"] = True
            berubah = True
        if umur >= 7200 and base + "_a" not in remind:
            for adm in semua_admin():
                try:
                    await app.bot.send_message(adm,
                        f"⚠️ ORDER NGANGGUR 2 JAM: member ID {uid_s} — {ringkas} belum selesai.")
                except Exception:
                    pass
            remind[base + "_a"] = True
            berubah = True
    if berubah:
        save_json_file(REMIND_FILE, remind)

async def cek_laporan_harian(app):
    state = load_json_file(REMIND_FILE, {})
    today = wib_now().strftime("%Y-%m-%d")
    if "last_laporan" not in state:
        # Pertama kali jalan: tandai saja, jangan kirim laporan kosong.
        state["last_laporan"] = today
        save_json_file(REMIND_FILE, state)
        return
    if state.get("last_laporan") == today:
        return
    kemarin = (wib_now() - timedelta(days=1)).strftime("%Y-%m-%d")
    try:
        await app.bot.send_message(ADMIN_ID, "📊 LAPORAN HARIAN OTOMATIS\n" + laporan_text(kemarin))
    except Exception:
        pass
    state["last_laporan"] = today
    save_json_file(REMIND_FILE, state)

async def background_loop(app):
    try:
        await asyncio.sleep(60)
        while True:
            try:
                await cek_pengingat(app)
                await cek_laporan_harian(app)
                await cek_backup_harian(app)
                await cek_rekap_mingguan(app)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logging.warning("background_loop: %s", e)
            await asyncio.sleep(600)
    except asyncio.CancelledError:
        # Railway mematikan bot: berhenti rapi, jangan sampai "Task was destroyed".
        pass

async def post_shutdown(app):
    task = app.bot_data.get("bg_task")
    if task and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


# ---------- PERINTAH BARU v87 ----------
BACKUP_FILES = [SALDO_FILE, TUNGGAKAN_FILE, ORDERS_FILE, RIWAYAT_FILE, DRAFT_FILE, HARGA_FILE, BUKTI_PAKAI_FILE,
                STATS_FILE, REMIND_FILE, LANG_FILE, PENDING_FILE, ADMINS_FILE, TUTUP_FILE,
                STATUS_NOMOR_FILE, RESEND_FILE]

async def kirim_backup(bot, chat_id):
    terkirim = 0
    for path in BACKUP_FILES:
        try:
            with open(path, "rb") as f:
                await bot.send_document(chat_id, f, filename=path)
            terkirim += 1
        except FileNotFoundError:
            continue
        except Exception as e:
            logging.warning("backup %s: %s", path, e)
    return terkirim

async def backup_cmd(update, ctx):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa backup.")
        return
    n = await kirim_backup(ctx.bot, update.effective_user.id)
    await update.message.reply_text(f"Backup terkirim: {n} file.")

async def cek_backup_harian(app):
    state = load_json_file(REMIND_FILE, {})
    today = wib_now().strftime("%Y-%m-%d")
    if state.get("last_backup") == today:
        return
    try:
        n = await kirim_backup(app.bot, ADMIN_ID)
        await app.bot.send_message(ADMIN_ID, f"📦 BACKUP HARIAN OTOMATIS\n{n} file data bot terkirim.")
    except Exception as e:
        logging.warning("backup harian: %s", e)
    state["last_backup"] = today
    save_json_file(REMIND_FILE, state)

# ---------- /batalin: member batalkan order-nya sendiri ----------
async def batalin(update, ctx):
    uid = update.effective_user.id
    orders = get_orders(uid)
    if not orders:
        await update.message.reply_text("Tidak ada order yang bisa dibatalkan.")
        return
    kb = [[InlineKeyboardButton(f"❌ {o['provider']} {o['pcs']} PCS",
                                callback_data=f"batalin_{i}")] for i, o in enumerate(orders)]
    await update.message.reply_text("Pilih order yang mau dibatalkan:",
                                    reply_markup=InlineKeyboardMarkup(kb))

async def batalin_cb(update, ctx):
    q = update.callback_query
    u = update.effective_user
    m = re.fullmatch(r"batalin_(\d+)", q.data or "")
    if not m:
        await q.answer("Data tidak valid.")
        return
    idx = int(m.group(1))
    data = load_orders()
    lst = data.get(str(u.id), [])
    if idx >= len(lst):
        await q.answer("Order sudah tidak ada.", show_alert=True)
        return
    o = lst.pop(idx)
    if lst:
        data[str(u.id)] = lst
    else:
        data.pop(str(u.id), None)
    save_json_file(ORDERS_FILE, data)
    try:
        await q.edit_message_text(f"Order {o['provider']} {o['pcs']} PCS dibatalkan. ✅")
    except Exception:
        pass
    for adm in semua_admin():
        try:
            await ctx.bot.send_message(adm,
                f"🚫 ORDER DIBATALKAN MEMBER\n{u.full_name} (@{u.username}) | ID: {u.id}\n{o['provider']} {o['pcs']} PCS")
        except Exception:
            pass
    await q.answer("Order dibatalkan.")

# ---------- /cari: lacak satu nomor ----------
async def cari(update, ctx):
    if not ctx.args:
        await update.message.reply_text("Format: /cari <nomor>\nContoh: /cari 089612345678")
        return
    target = re.sub(r"\D", "", ctx.args[0])
    if len(target) < 8:
        await update.message.reply_text("Nomor tidak valid.")
        return
    uid = update.effective_user.id
    admin = is_admin(uid)
    hasil = []
    def cocok(nomor):
        n = re.sub(r"\D", "", nomor)
        return n == target or n.startswith(target) or target.startswith(n)
    for k, lst in load_orders().items():
        if not admin and k != str(uid):
            continue
        for o in lst:
            for l in o.get("list", []):
                if l.split() and cocok(l.split()[0]):
                    hasil.append(f"⏳ PENDING — {o['provider']} {o['pcs']} PCS, member ID {k}")
    for k, entries in load_riwayat().items():
        if not admin and k != str(uid):
            continue
        for e in entries:
            for l in e.get("list", []):
                if l.split() and cocok(l.split()[0]):
                    hasil.append(f"✅ PERNAH DILIST — {e.get('provider', '')}, member ID {k}")
    for k, d in load_json_file(DRAFT_FILE, {}).items():
        if not admin and k != str(uid):
            continue
        for it in d.get("items", []):
            for l in (it.get("list") or []):
                if l.split() and cocok(l.split()[0]):
                    hasil.append(f"📝 DI DRAFT — {it['provider']}, member ID {k}")
        for p, lst in (d.get("auto_lists") or {}).items():
            for l in lst:
                if l.split() and cocok(l.split()[0]):
                    hasil.append(f"📝 DI DRAFT — {p}, member ID {k}")
    if not hasil:
        await update.message.reply_text(f"Nomor {target} tidak ditemukan di order / riwayat / draft.")
        return
    unik = list(dict.fromkeys(hasil))[:20]
    await update.message.reply_text(f"Hasil lacak {target}:\n" + "\n".join(unik))

# ---------- /tutup & /buka ----------
async def tutup_cmd(update, ctx):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa tutup bot.")
        return
    alasan = " ".join(ctx.args) or "Bot tutup sementara."
    save_json_file(TUTUP_FILE, {"tutup": True, "alasan": alasan})
    catat_logadmin(update.effective_user.id, "tutup", alasan)
    await update.message.reply_text(f"Bot ditutup.\nAlasan: {alasan}\nKetik /buka untuk buka lagi.")

async def buka_cmd(update, ctx):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa buka bot.")
        return
    save_json_file(TUTUP_FILE, {"tutup": False, "alasan": ""})
    catat_logadmin(update.effective_user.id, "buka", "")
    await update.message.reply_text("Bot dibuka lagi. ✅")

# ---------- /export: riwayat ke CSV ----------
async def export_cmd(update, ctx):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa export.")
        return
    import csv
    path = "export_riwayat.csv"
    total = 0
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ID Member", "Provider", "Nomor", "ICCID"])
        for k, entries in load_riwayat().items():
            for e in entries:
                for l in e.get("list", []):
                    parts = l.split()
                    w.writerow([k, e.get("provider", ""), parts[0] if parts else "",
                                parts[1] if len(parts) > 1 else ""])
                    total += 1
    with open(path, "rb") as f:
        await update.message.reply_document(f, filename="riwayat_list.csv",
                                            caption=f"Export riwayat: {total} nomor.")
    try:
        os.remove(path)
    except Exception:
        pass

# ---------- Multi-admin: tambah / hapus / list ----------
async def tambahadmin(update, ctx):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Hanya admin utama yang bisa tambah admin.")
        return
    if not ctx.args:
        await update.message.reply_text("Format: /tambahadmin <ID Telegram>\nContoh: /tambahadmin 123456789")
        return
    try:
        nid = int(re.sub(r"\D", "", ctx.args[0]))
    except Exception:
        await update.message.reply_text("ID harus angka.")
        return
    lst = load_admins()
    if nid == ADMIN_ID or str(nid) in lst:
        await update.message.reply_text(f"{nid} sudah admin.")
        return
    lst.append(str(nid))
    save_admins(lst)
    try:
        await ctx.bot.set_my_commands(ADMIN_COMMANDS, scope=BotCommandScopeChat(nid))
    except Exception:
        pass
    await update.message.reply_text(f"Admin ditambah: {nid} ✅")

async def hapusadmin(update, ctx):
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Hanya admin utama yang bisa hapus admin.")
        return
    if not ctx.args:
        await update.message.reply_text("Format: /hapusadmin <ID Telegram>")
        return
    nid = re.sub(r"\D", "", ctx.args[0])
    lst = load_admins()
    if nid not in lst:
        await update.message.reply_text(f"{nid} bukan admin tambahan.")
        return
    lst.remove(nid)
    save_admins(lst)
    try:
        await ctx.bot.set_my_commands(MEMBER_COMMANDS, scope=BotCommandScopeChat(int(nid)))
    except Exception:
        pass
    await update.message.reply_text(f"Admin dihapus: {nid} ✅")

async def listadmin(update, ctx):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa lihat daftar admin.")
        return
    teks = f"Daftar admin:\n⭐ Utama: {ADMIN_ID}"
    for a in load_admins():
        teks += f"\n👤 {a}"
    await update.message.reply_text(teks)

# ---------- Rekap mingguan ke grup ----------
async def cek_rekap_mingguan(app):
    state = load_json_file(REMIND_FILE, {})
    now = wib_now()
    iso = now.isocalendar()
    kunci = f"{iso[0]}-W{iso[1]}"
    if now.weekday() != 6 or now.hour < 20 or state.get("last_rekap") == kunci:
        return
    monday = (now - timedelta(days=6)).strftime("%Y-%m-%d")
    order_n = order_pcs = suk_pcs = suk_nom = 0
    agg = {}
    try:
        with open(STATS_FILE) as f:
            for line in f:
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                if e.get("tanggal", "") < monday:
                    continue
                if e["jenis"] == "order":
                    order_n += 1; order_pcs += e["pcs"]
                elif e["jenis"] == "sukses":
                    suk_pcs += e["pcs"]; suk_nom += e["nominal"]
                    a = agg.setdefault(e["uid"], {"pcs": 0, "name": e.get("name", "")})
                    a["pcs"] += e["pcs"]
                    if e.get("name"):
                        a["name"] = e["name"]
    except FileNotFoundError:
        pass
    medal = ["🥇", "🥈", "🥉"]
    teks = ("📊 REKAP MINGGUAN BIOMETRIK DSE\n"
            f"Order masuk: {order_n} order ({order_pcs} PCS)\n"
            f"Sukses: {suk_pcs} PCS ({rupiah(suk_nom)})\n")
    if agg:
        teks += "\n🏆 TOP MEMBER MINGGU INI:\n"
        for i, (uid, a) in enumerate(sorted(agg.items(), key=lambda kv: -kv[1]["pcs"])[:3]):
            teks += f"{medal[i]} {a['name'] or ('ID ' + uid)} — {a['pcs']} PCS\n"
    target = GROUP_ID if GROUP_ID else ADMIN_ID
    try:
        await app.bot.send_message(target, teks)
    except Exception:
        if GROUP_ID:
            try:
                await app.bot.send_message(ADMIN_ID, teks + "\n\n(Gagal kirim ke grup, cek GROUP_ID & bot sudah jadi admin grup.)")
            except Exception:
                pass
    state["last_rekap"] = kunci
    save_json_file(REMIND_FILE, state)


# ---------- MENU 3 LAPIS v88: member liat dikit, admin liat semua ----------
MEMBER_COMMANDS = [
    BotCommand("start", "Mulai bot"),
    BotCommand("menu", "Menu perintah"),
    BotCommand("bantuan", "Cara pakai bot"),
    BotCommand("saldo", "Cek saldo"),
    BotCommand("mutasi", "Riwayat saldo"),
    BotCommand("orderan", "Order saya"),
    BotCommand("batalin", "Batalkan order"),
    BotCommand("cari", "Lacak satu nomor"),
    BotCommand("antrian", "Posisi antrian order"),
    BotCommand("leaderboard", "Top member minggu ini"),
    BotCommand("id", "Cek ID Telegram kamu"),
    BotCommand("lang", "Ganti bahasa ID/EN"),
    BotCommand("sisa", "Cek tunggakan"),
    BotCommand("cancel", "Batalkan proses"),
]
ADMIN_COMMANDS = MEMBER_COMMANDS + [
    BotCommand("versi", "Cek versi bot"),
    BotCommand("sukses", "Order sukses, potong saldo (admin)"),
    BotCommand("gagal", "Order gagal, kembalikan saldo (admin)"),
    BotCommand("tambah", "Tambah saldo member (admin)"),
    BotCommand("kosongkan", "Kosongkan saldo member (admin)"),
    BotCommand("setharga", "Ubah harga provider (admin)"),
    BotCommand("laporan", "Laporan harian (admin)"),
    BotCommand("broadcast", "Kirim info ke semua member (admin)"),
    BotCommand("backup", "Kirim backup file data (admin)"),
    BotCommand("export", "Export riwayat ke CSV (admin)"),
    BotCommand("tutup", "Tutup bot manual (admin)"),
    BotCommand("buka", "Buka bot lagi (admin)"),
    BotCommand("tambahadmin", "Tambah admin (admin utama)"),
    BotCommand("hapusadmin", "Hapus admin (admin utama)"),
    BotCommand("listadmin", "Daftar admin"),
    BotCommand("menunggu", "Pilihan member yang menunggu"),
    BotCommand("panel", "Dashboard admin"),
    BotCommand("pilihuntuk", "Putuskan pilihan member"),
    BotCommand("riwayatgagal", "Riwayat nomor gagal"),
    BotCommand("libur", "Set bot libur"),
    BotCommand("setbonus", "Harga khusus per member"),
    BotCommand("setmodal", "Set modal provider"),
    BotCommand("untung", "Laporan laba"),
    BotCommand("setpromo", "Atur promo"),
    BotCommand("template", "Template pesan admin"),
    BotCommand("pindah", "Pindah order ke provider lain"),
    BotCommand("setlimit", "Batas PCS per order"),
    BotCommand("catat", "Catat order manual"),
    BotCommand("blokir", "Blokir / buka blokir member"),
    BotCommand("logadmin", "Jejak aksi admin"),
    BotCommand("proses", "Tandai order diproses"),
    BotCommand("infogangguan", "Broadcast info gangguan"),
    BotCommand("restore", "Restore file backup"),
    BotCommand("setdp", "Atur persen DP"),
    BotCommand("status", "Kesehatan bot"),
]
# v129: katalog member LENGKAP - semua perintah member, dikelompokkan biar ringkas.
MEMBER_MENU = {
    "uang": ("💰 UANG", [("/saldo", "Cek saldo"), ("/sisa", "Cek tunggakan"),
                          ("/mutasi", "Riwayat saldo")]),
    "order": ("📝 ORDER", [("/orderan", "Order saya"), ("/batalin", "Batalkan order"),
                            ("/cari", "Lacak satu nomor"), ("/antrian", "Posisi antrian")]),
    "info": ("📊 INFO", [("/leaderboard", "Top member minggu ini"), ("/id", "Lihat ID saya"),
                          ("/lang", "Ganti bahasa ID/EN")]),
    "lain": ("🆘 LAINNYA", [("/menu", "Menu perintah"), ("/bantuan", "Cara pakai bot"),
                             ("/start", "Mulai lagi"), ("/cancel", "Batalkan proses")]),
}
ADMIN_MENU = {
    "uang": ("💰 UANG", [("/sukses", "Order sukses, potong saldo"), ("/gagal", "Order gagal, kembalikan saldo"),
                         ("/tambah", "Tambah saldo member"), ("/kosongkan", "Kosongkan saldo member"),
                         ("/setharga", "Ubah harga provider"), ("/setpromo", "Atur promo"),
                         ("/setdp", "Atur persen DP"), ("/setlimit", "Batas PCS per order"),
                         ("/setmodal", "Set modal provider"), ("/untung", "Laporan laba"),
                         ("/setbonus", "Harga khusus per member")]),
    "order": ("📦 ORDER", [("/orderan", "Lihat semua order"), ("/cari", "Lacak satu nomor"),
                           ("/antrian", "Posisi antrian"), ("/batalin", "Batalkan order sendiri"),
                           ("/menunggu", "Pilihan member yang menunggu"), ("/proses", "Tandai order diproses"),
                           ("/pindah", "Pindah order ke provider lain"), ("/pilihuntuk", "Putuskan pilihan member"),
                           ("/panel", "Dashboard admin"), ("/catat", "Catat order manual")]),
    "member": ("👥 MEMBER", [("/saldo", "Cek saldo"), ("/mutasi", "Riwayat saldo"), ("/sisa", "Cek tunggakan"),
                             ("/tambahadmin", "Tambah admin"), ("/hapusadmin", "Hapus admin"),
                             ("/listadmin", "Daftar admin"), ("/id", "Cek ID Telegram"),
                             ("/blokir", "Blokir / buka blokir member"), ("/riwayatgagal", "Riwayat nomor gagal")]),
    "data": ("📊 DATA", [("/laporan", "Laporan harian"), ("/leaderboard", "Top member"),
                         ("/export", "Export riwayat ke CSV"), ("/backup", "Kirim backup file"),
                         ("/restore", "Restore file backup"), ("/logadmin", "Jejak aksi admin")]),
    "bot": ("⚙️ BOT", [("/tutup", "Tutup bot manual"), ("/buka", "Buka bot lagi"), ("/libur", "Set bot libur"),
                       ("/infogangguan", "Broadcast info gangguan"), ("/broadcast", "Kirim info ke semua member"),
                       ("/template", "Template pesan admin"), ("/versi", "Cek versi bot"),
                       ("/lang", "Ganti bahasa ID/EN"), ("/status", "Kesehatan bot")]),
}

async def menu_cmd(update, ctx):
    uid = update.effective_user.id
    if is_admin(uid):
        kb = [[InlineKeyboardButton(t, callback_data=f"amenu_{k}")] for k, (t, _) in ADMIN_MENU.items()]
        await update.message.reply_text("MENU ADMIN — pilih kategori:", reply_markup=InlineKeyboardMarkup(kb))
    else:
        kb = [[InlineKeyboardButton(t, callback_data=f"mmenu_{k}")] for k, (t, _) in MEMBER_MENU.items()]
        await update.message.reply_text("MENU — pilih kategori:", reply_markup=InlineKeyboardMarkup(kb))

async def menu_cb(update, ctx):
    q = update.callback_query
    u = update.effective_user
    data = q.data or ""
    admin = is_admin(u.id)
    if data == "menu_back":
        katalog = ADMIN_MENU if admin else MEMBER_MENU
        judul = "MENU ADMIN — pilih kategori:" if admin else "MENU — pilih kategori:"
        pref = "amenu_" if admin else "mmenu_"
        kb = [[InlineKeyboardButton(t, callback_data=f"{pref}{k}")] for k, (t, _) in katalog.items()]
        try:
            await q.edit_message_text(judul, reply_markup=InlineKeyboardMarkup(kb))
        except Exception:
            pass
        await q.answer()
        return
    if data.startswith("amenu_") and admin:
        k = data[6:]
        title, items = ADMIN_MENU.get(k, ("", []))
    elif data.startswith("mmenu_"):
        k = data[6:]
        title, items = MEMBER_MENU.get(k, ("", []))
    else:
        await q.answer("Tidak tersedia.")
        return
    teks = title + "\n" + "\n".join(f"{cmd} — {desc}" for cmd, desc in items)
    kb = [[InlineKeyboardButton("⬅️ KEMBALI", callback_data="menu_back")]]
    try:
        await q.edit_message_text(teks, reply_markup=InlineKeyboardMarkup(kb))
    except Exception:
        pass
    await q.answer()

async def bantuan_cmd(update, ctx):
    if is_admin(update.effective_user.id):
        teks = ("❓ BANTUAN ADMIN\n\n"
                "Ketik /menu lalu pilih kategori — semua perintah admin ada di sana.\n\n"
                "💰 UANG: /sukses /gagal /tambah /kosongkan /setharga\n"
                "📦 ORDER: /orderan /cari /batalin /antrian\n"
                "👥 MEMBER: /saldo /mutasi /tambahadmin /hapusadmin /listadmin /id\n"
                "📊 DATA: /laporan /leaderboard /export /backup\n"
                "⚙️ BOT: /tutup /buka /broadcast /versi /lang\n\n"
                "Perintah member (saldo, orderan, dsb) juga bisa dipakai admin.")
    else:
        teks = ("❓ BANTUAN\n\n"
                "Pakai tombol di bawah chat untuk order — gak perlu hafal perintah.\n\n"
                "Perintah yang sering dipakai:\n"
                "/saldo — cek saldo\n"
                "/mutasi — riwayat saldo\n"
                "/orderan — order saya\n"
                "/batalin — batalkan order\n"
                "/cari — lacak satu nomor\n"
                "/antrian — posisi antrian order\n"
                "/leaderboard — top member minggu ini\n"
                "/id — lihat ID Telegram saya\n\n"
                "Ketik /menu untuk lihat semua perintah per kategori.")
    await update.message.reply_text(teks)

async def antrian_cmd(update, ctx):
    uid = str(update.effective_user.id)
    flat = []
    for k, lst in load_orders().items():
        for o in lst:
            flat.append((k, o))
    mine = [i for i, (k, o) in enumerate(flat) if k == uid]
    if not mine:
        await update.message.reply_text("Kamu tidak punya order yang menunggu.")
        return
    o = flat[mine[0]][1]
    await update.message.reply_text(
        f"Order kamu: {o['provider']} {o['pcs']} PCS\nPosisi antrian: ke-{mine[0] + 1} dari {len(flat)} order yang menunggu.")

async def mutasi_cmd(update, ctx):
    uid = str(update.effective_user.id)
    rows = []
    try:
        with open(STATS_FILE) as f:
            for line in f:
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                if e.get("uid") == uid and e.get("jenis") in ("topup", "sukses", "gagal"):
                    rows.append(e)
    except FileNotFoundError:
        pass
    if not rows:
        await update.message.reply_text("Belum ada mutasi saldo.")
        return
    label = {"topup": "➕ TOP UP", "sukses": "➖ SUKSES", "gagal": "➕ REFUND GAGAL"}
    teks = "MUTASI SALDO (15 terakhir):\n" + "\n".join(
        f"{e['tanggal']} {label.get(e['jenis'], e['jenis'])} {e.get('provider', '')} "
        f"{e['pcs']} PCS {rupiah(e['nominal'])}" for e in rows[-15:])
    teks += f"\n\nSALDO SEKARANG: {rupiah(get_saldo(update.effective_user.id))}"
    await update.message.reply_text(teks)

async def sukses(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # /sukses v132: 1 menu (sk_*) buat sukses & gagal — /gagal buka menu yang sama.
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /sukses.")
        return
    uid, provider, jumlah = parse_sukses_target(update, ctx)
    if uid and provider and jumlah:
        await proses_sukses(update, ctx, uid, provider, jumlah)
        return
    if not load_orders():
        await update.message.reply_text("Tidak ada order tertunda.")
        return
    await update.message.reply_text(sk_list_text(), reply_markup=sk_list_kb())

def gagal_kb(nominal):
    return rk([[f"💸 POTONG {rupiah(nominal)}", "❌ BATAL"]])

async def tanya_nominal_gagal(update, ctx, uid, provider, gagal_pcs, gagal_lines=None, alasan=""):
    # Bot suruh admin klik nominal pengembalian sisa yang batal.
    # gagal_lines diisi kalau admin gagal-in lewat sk_cb (SEMUA GAGAL) -> dipakai catat status + tawar ulang.
    nominal, h = total_harga(provider, gagal_pcs, uid)
    set_pending(update.effective_user.id, {"step": "gagal_nominal", "uid": uid, "provider": provider,
                           "gagal_pcs": gagal_pcs, "nominal": nominal, "gagal_lines": gagal_lines or [],
                           "alasan": alasan})
    await update.message.reply_text(
        f"❌ BATAL / GAGAL — {provider} {gagal_pcs} PCS = {rupiah(nominal)}\n"
        + (f"Alasan: {alasan}\n" if alasan else "")
        + f"Klik tombol untuk potong saldo member sebesar itu.",
        reply_markup=gagal_kb(nominal))

async def gagal(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # v132: /gagal buka daftar order yang SAMA kayak /sukses — satu menu buat sukses & gagal.
    # Jalur cepat tetap ada: /gagal <id> <pcs> <provider> langsung tanya nominal gagal.
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /gagal.")
        return
    uid, provider, jumlah = parse_sukses_target(update, ctx)
    if uid and provider and jumlah:
        await tanya_nominal_gagal(update, ctx, uid, provider, jumlah)
        return
    if not load_orders():
        await update.message.reply_text("Tidak ada order tertunda.")
        return
    await update.message.reply_text(sk_list_text(), reply_markup=sk_list_kb())

async def proses_gagal_per_nomor(update, ctx, uid, provider, gagal_lines, alasan=""):
    # v107: admin pilih nomor yang gagal (bukan cuma PCS). Sisanya otomatis sukses.
    o = find_order(uid, provider)
    if not o:
        await update.message.reply_text("Order ini sudah diproses / tidak ditemukan.")
        return
    semua = o.get("list", [])
    gagal_norms = {norm_nomor(l) for l in gagal_lines}
    sukses_lines = [l for l in semua if norm_nomor(l) not in gagal_norms]
    if not gagal_lines or len(gagal_lines) > len(semua):
        await update.message.reply_text("Nomor gagal tidak valid. Tempel nomor yang ada di order ini.")
        return
    await proses_sukses(update, ctx, uid, provider, len(sukses_lines), gagal_lines=gagal_lines, alasan=alasan)

def kirim_ulang_teks(uid, provider, gagal_lines, alasan=""):
    # v119: teks pesan tawaran kirim ulang (dipakai juga saat render ulang setelah pilih 1 nomor).
    return ("⚠️ NOMOR GAGAL:\n" + "\n".join(
        l + (f" — {sebab_gabungan(l, provider)}" if sebab_gabungan(l, provider) else "")
        for l in gagal_lines) +
        (f"\n\nAlasan: {alasan}" if alasan else "") +
        f"\n\nNomor di atas GAGAL diproses dan TIDAK dipotong saldo.\n"
        f"Pencet nomornya untuk kirim ulang 1 nomor, atau KIRIM ULANG SEMUA untuk kirim {len(gagal_lines)} nomor pengganti sekaligus.")

def kirim_ulang_kb(uid, provider, gagal_lines):
    # v119: 1 tombol per nomor gagal + SEMUA + TIDAK.
    rows = []
    for l in gagal_lines:
        nomor = l.split()[0] if l.split() else l
        rows.append([InlineKeyboardButton(f"🔁 {nomor}", callback_data=f"ulang_satu_{uid}_{provider}_{l}")])
    rows.append([InlineKeyboardButton(f"🔁 KIRIM ULANG SEMUA ({len(gagal_lines)})",
                                      callback_data=f"ulang_gagal_{uid}_{provider}")])
    rows.append([InlineKeyboardButton("❌ TIDAK", callback_data=f"ulang_tidak_{uid}_{provider}")])
    return InlineKeyboardMarkup(rows)

async def tawarkan_kirim_ulang(ctx, uid, provider, gagal_lines, alasan=""):
    # v119: kirim ke member daftar nomor gagal + tombol per nomor / SEMUA / TIDAK. Sesi disimpan di file.
    set_resend(uid, provider, gagal_lines, alasan=alasan)
    try:
        await ctx.bot.send_message(uid, kirim_ulang_teks(uid, provider, gagal_lines, alasan),
                                   reply_markup=kirim_ulang_kb(uid, provider, gagal_lines))
    except Exception as e:
        logging.warning("tawarkan ulang: %s", e)

async def ulang_gagal_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # Member pencet 🔁 KIRIM ULANG / ❌ TIDAK di pesan tawaran. Bukan admin.
    q = update.callback_query
    m = re.fullmatch(r"ulang_(gagal|tidak)_(\d+)_(.+)", q.data or "")
    if not m:
        await q.answer("Data tidak valid.")
        return
    aksi, uid, provider = m.group(1), int(m.group(2)), m.group(3)
    if update.effective_user.id != uid:
        await q.answer("Bukan untuk kamu.", show_alert=True)
        return
    sesi = load_resend().get(str(uid))
    if aksi == "tidak":
        clear_resend(uid)
        await q.answer("OK, tidak dikirim ulang.")
        await q.edit_message_text("OK, nomor gagal tidak dikirim ulang. Saldo nomor gagal tidak dipotong.")
        return
    if not sesi:
        await q.answer("Sesi kirim ulang sudah berakhir.")
        return
    # v119: gabung yang dipilih + sisa -> kirim ulang semua yang belum beres.
    current = list(dict.fromkeys((sesi.get("gagal_lines") or []) + (sesi.get("sisa") or [])))
    set_resend(uid, provider, current, alasan=sesi.get("alasan", ""), sisa=[])
    await q.answer("Silahkan kirim list penggantinya.")
    await q.edit_message_text(
        f"🔁 KIRIM ULANG {provider}\nKirim {len(current)} nomor pengganti, satu nomor per baris.\n"
        "Boleh nomor yang sama (coba lagi) atau nomor baru.\nNomor yang sudah gagal 2x tidak bisa dicoba lagi.")

async def ulang_satu_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # v119: member pencet tombol 1 nomor di pesan tawaran -> kirim ulang nomor itu saja.
    q = update.callback_query
    m = re.fullmatch(r"ulang_satu_(\d+)_([A-Z/]+)_(.+)", q.data or "")
    if not m:
        await q.answer("Data tidak valid.")
        return
    uid, provider, line = int(m.group(1)), m.group(2), m.group(3)
    if update.effective_user.id != uid:
        await q.answer("Bukan untuk kamu.", show_alert=True)
        return
    sesi = load_resend().get(str(uid)) or {}
    current = list(dict.fromkeys((sesi.get("gagal_lines") or []) + (sesi.get("sisa") or [])))
    if line not in current:
        await q.answer("Nomor ini sudah diproses / tidak ditemukan.")
        return
    sisa = [x for x in current if x != line]
    set_resend(uid, provider, [line], alasan=sesi.get("alasan", ""), sisa=sisa)
    if sisa:
        await q.edit_message_text(kirim_ulang_teks(uid, provider, sisa, sesi.get("alasan", "")),
                                  reply_markup=kirim_ulang_kb(uid, provider, sisa))
    else:
        await q.edit_message_text("Semua nomor gagal sudah dipilih untuk kirim ulang.\nKirim nomor penggantinya di bawah.")
    n = get_percobaan(uid, line)
    await q.answer("Silahkan kirim nomor penggantinya.")
    await ctx.bot.send_message(uid,
        f"🔁 KIRIM ULANG 1 NOMOR — {provider}\nPengganti untuk: {line}\n"
        f"Kirim 1 nomor (boleh nomor yang sama untuk coba lagi, atau nomor baru)."
        + (f"\nNomor ini sudah gagal {n}x." if n else "")
        + ("\nNomor yang sudah gagal 2x tidak bisa dicoba lagi." if n >= 2 else ""))

def anotasi_ulang(uid, provider, lines, gagal_lines=None, alasan=""):
    # v120: tiap baris kiriman ulang ditandai retry (🔁) atau baru (🆕) + jumlah gagal sebelumnya.
    gagal_by_num = {norm_nomor(l): l for l in (gagal_lines or [])}
    gagal_by_icc = {norm_iccid(l): l for l in (gagal_lines or []) if norm_iccid(l)}
    out = []
    for l in lines:
        n = get_percobaan(uid, l)
        lama = gagal_by_num.get(norm_nomor(l)) or gagal_by_icc.get(norm_iccid(l))
        if lama is not None:
            out.append(f"🔁 {l} — coba lagi (sebelumnya gagal: {alasan or '—'}, gagal {n}x)")
        elif n > 0:
            out.append(f"🔁 {l} — pernah gagal {n}x")
        else:
            out.append(f"🆕 {l} — nomor baru")
    return out

def kb_order_ulang(uid, provider):
    # v120: menu admin untuk order kirim ulang: SUKSES / GAGAL + PERCOBAAN.
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(f"✅ SUKSES {provider}", callback_data=f"sukses_{uid}_{provider}"),
         InlineKeyboardButton(f"❌ GAGAL {provider}", callback_data=f"gagal_{uid}_{provider}")],
        [InlineKeyboardButton("📋 PERCOBAAN", callback_data=f"ulang_cek_{uid}_{provider}")],
    ])

async def ulang_cek_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # v120: admin pencet 📋 PERCOBAAN di pesan order kirim ulang -> detail percobaan per nomor.
    q = update.callback_query
    m = re.fullmatch(r"ulang_cek_(\d+)_(.+)", q.data or "")
    if not m:
        await q.answer("Data tidak valid.")
        return
    uid, provider = int(m.group(1)), m.group(2)
    if not is_admin(update.effective_user.id):
        await q.answer("Hanya admin.", show_alert=True)
        return
    o = find_order(uid, provider)
    if not o:
        await q.answer("Order sudah diproses / tidak ditemukan.")
        return
    lines = o.get("list", [])
    status_data = load_status_nomor()
    detail = []
    for l in lines:
        st = status_data.get(f"{uid}:{norm_nomor(l)}", {})
        detail.append(f"{l} — gagal {st.get('percobaan', 0)}x (status: {st.get('status', '—')})")
    await q.answer("Detail percobaan dikirim.")
    await ctx.bot.send_message(update.effective_user.id,
        f"📋 PERCOBAAN KIRIM ULANG\nDari: {o.get('name', '')} | ID: {uid} | {provider} | {len(lines)} PCS\n\n" +
        "\n".join(detail) +
        "\n\nGagal 2x = nomor itu tidak bisa dicoba lagi, member harus pakai kartu baru.")

async def proses_resend_gagal(update, ctx, sesi):
    # v107: member kirim list pengganti untuk nomor gagal. Satu-satunya jalur kirim ulang per nomor.
    uid = update.effective_user.id
    provider = sesi["provider"]
    gagal_lines = sesi["gagal_lines"]
    gagal_by_num = {norm_nomor(l): l for l in gagal_lines}
    gagal_by_icc = {norm_iccid(l): l for l in gagal_lines if norm_iccid(l)}
    ok, bad = valid_list(update.message.text, provider)
    if bad:
        await tolak_dan_hapus(update, ctx, "❌ FORMAT SALAH:\n" + "\n".join(bad), reply_markup=back_kb())
        return MENU
    if len(ok) != len(gagal_lines):
        await tolak_dan_hapus(update, ctx, f"❌ JUMLAH SALAH — butuh {len(gagal_lines)} nomor, kamu kirim {len(ok)}.", reply_markup=back_kb())
        return MENU
    tolak = []
    for l in ok:
        lama = gagal_by_num.get(norm_nomor(l)) or gagal_by_icc.get(norm_iccid(l))
        if lama is not None:
            # Coba lagi nomor/kartu yang sama: mentok 2x gagal.
            if get_percobaan(uid, lama) >= 2:
                tolak.append((l, "sudah gagal 2x, pakai kartu baru"))
        else:
            d = cek_list_duplikat(uid, [l])
            if d:
                tolak.append((l, d[0][1]))
    if tolak:
        await tolak_dan_hapus(update, ctx, "⛔ KIRIM ULANG DITOLAK:\n" + "\n".join(f"{l} — {alasan}" for l, alasan in tolak) + "\n\nPerbaiki lalu kirim ulang.", reply_markup=back_kb())
        return MENU
    total, _ = total_harga(provider, len(ok), uid)
    u = update.effective_user
    save_order(uid, {"provider": provider, "pcs": len(ok), "total": total, "name": u.full_name, "list": ok})
    fresh = [l for l in ok if norm_nomor(l) not in gagal_by_num and norm_iccid(l) not in gagal_by_icc]
    if fresh:
        tambah_riwayat(uid, provider, fresh)
    for l in ok:
        lama = gagal_by_num.get(norm_nomor(l)) or gagal_by_icc.get(norm_iccid(l))
        if lama is not None:
            # Nomor/kartu yang sama dicoba lagi: percobaan dipertahankan, naik kalau gagal lagi.
            catat_status_nomor(uid, provider, [lama], "kirim_ulang")
            if norm_nomor(l) != norm_nomor(lama):
                catat_status_nomor(uid, provider, [l], "kirim_ulang")
        else:
            catat_status_nomor(uid, provider, [l], "menunggu")
    catat_event(uid, u.full_name, "order", provider, len(ok), total)
    sisa = sesi.get("sisa") or []
    if sisa:
        # v119: kirim ulang sebagian -> sisanya tetap menunggu di pesan tawaran.
        set_resend(uid, provider, sisa, alasan=sesi.get("alasan", ""))
    else:
        clear_resend(uid)
    try:
        await ctx.bot.send_message(ADMIN_ID,
            f"ORDER KIRIM ULANG (GAGAL SEBELUMNYA)\nDari: {u.full_name} (@{u.username}) | ID: {uid}\n"
            f"Provider: {provider} | {len(ok)} PCS | Total: {rupiah(total)}\n\n" +
            "\n".join(anotasi_ulang(uid, provider, ok, gagal_lines=gagal_lines,
                                    alasan=sesi.get("alasan", ""))),
            reply_markup=kb_order_ulang(uid, provider))
    except Exception as e:
        logging.warning("admin notify resend: %s", e)
    await update.message.reply_text(
        f"LIST KIRIM ULANG DITERIMA ✅\n\nORDER MENUNGGU PENGERJAAN\nSALDO AKAN TERPOTONG SAAT PENGERJAAN SUKSES\nTERIMA KASIH 🙏"
        + (f"\n\nSisa {len(sisa)} nomor gagal belum dikirim ulang — pencet tombol nomornya di pesan tawaran." if sisa else ""),
        reply_markup=menu_kb(uid=uid))
    return MENU

async def kosongkan(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # Admin: /kosongkan <id_user> -> bot minta konfirmasi, lalu saldo member jadi Rp0.
    if not is_admin(update.effective_user.id):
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
        set_pending(update.effective_user.id, {"step": "kosongkan_id"})
        await update.message.reply_text("Saldo member mana yang mau dikosongkan?\nKetik ID-nya saja. Contoh: 8024668838\nKetik /batal untuk batal.")
        return
    saldo = get_saldo(uid)
    set_pending(update.effective_user.id, {"step": "kosongkan_confirm", "uid": uid, "saldo": saldo})
    await update.message.reply_text(
        f"Yakin kosongkan saldo member {uid}?\nSaldo sekarang: {rupiah(saldo)} -> jadi Rp0\n\nKetik YA untuk lanjut, atau /batal untuk batal.")

async def batal_sukses(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return
    if pop_pending(update.effective_user.id):
        await update.message.reply_text("Dibatalkan. /sukses tidak jadi diproses.")
    else:
        await update.message.reply_text("Tidak ada /sukses yang sedang berjalan.")

KNOWN_STEPS = {"gagal_id", "gagal_provider", "gagal_pcs", "gagal_nominal", "sukses_kembali",
               "kosongkan_id", "kosongkan_confirm", "id", "provider", "pcs", "sk_pcs", "sk_gagal_lines",
               "ulang_tolak_alasan", "gagal_alasan", "gagal_alasan_ketik", "gagal_alasan_siap",
               "gagal_alasan_auto", "pilihuntuk_sebagian"}

class PendingSuksesFilter(filters.MessageFilter):
    def filter(self, message):
        return message.from_user and is_admin(message.from_user.id) and str(message.from_user.id) in load_pending()

async def jawab_sukses(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # v96: jangan pernah diam. Error / step basi -> sesi dibersihkan + admin dikasih tau.
    try:
        await jawab_sukses_impl(update, ctx)
    except Exception:
        logging.exception("jawab_sukses error")
        pop_pending(update.effective_user.id)
        try:
            await update.message.reply_text("Terjadi error, sesi /sukses dibatalkan. Ulangi /sukses atau pencet menu.")
        except Exception:
            pass

def bersihkan_tempel_manual(text):
    # v121: tempelan manual admin sering kecampur penomoran / bullet / baris sampah.
    # "1. 0857... 3442" -> "0857... 3442"; "- 0857..." -> "0857..."; "." / "-" / teks tanpa angka -> dibuang.
    out = []
    for raw in (text or "").splitlines():
        l = raw.strip()
        l = re.sub(r'^\d+[.)\-:]+\s*', '', l)   # penomoran: "1. ", "1) ", "1- ", "1: "
        l = re.sub(r'^[-\u2022*>\s]+', '', l)    # bullet: "- ", bullet, "* ", "> "
        l = l.strip()
        if not re.search(r'\d', l):  # baris tanpa angka (titik, strip, teks nyasar) -> abaikan
            continue
        out.append(l)
    return out

async def jawab_sukses_impl(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # Admin menjawab pertanyaan bot saat /sukses (ID / provider / jumlah PCS).
    p = load_pending().get(str(update.effective_user.id))
    if not p:
        return
    # v96: step basi / dari versi lama -> batalkan otomatis, jangan telan pesan admin diam-diam.
    if not isinstance(p, dict) or p.get("step") not in KNOWN_STEPS:
        pop_pending(update.effective_user.id)
        await update.message.reply_text("Sesi /sukses lama dibatalkan otomatis. Silahkan /sukses lagi atau pencet menu.")
        return
    text = update.message.text.strip()
    step = p.get("step")
    if step == "pilihuntuk_sebagian":
        # v125: admin tempel subset gagal untuk member (lanjutan /pilihuntuk ... sebagian).
        if text == "❌ BATAL":
            pop_pending(update.effective_user.id)
            await update.message.reply_text("Dibatalkan. Pilihan member tetap menunggu.")
            return
        uid = p["uid"]
        pl = load_pilihan_gagal().get(str(uid))
        if not pl:
            pop_pending(update.effective_user.id)
            await update.message.reply_text("Pilihan member sudah tidak ada (sudah dipilih / kedaluwarsa).")
            return
        gagal_lines = pl["gagal_lines"]
        gagal_norms = {norm_nomor(l): l for l in gagal_lines}
        gagal_icc = {norm_iccid(l): l for l in gagal_lines}
        ulang, asing = [], []
        for l in bersihkan_tempel_manual(text):
            hit = gagal_norms.get(norm_nomor(l)) or gagal_icc.get(norm_iccid(l))
            if hit and hit not in ulang:
                ulang.append(hit)
            elif not hit:
                asing.append(l)
        if asing:
            await update.message.reply_text(
                "Nomor ini TIDAK ADA di daftar gagal:\n" + "\n".join(asing)
                + "\n\nTempel ulang nomor yang ada di daftar gagal.")
            return
        if not ulang:
            await update.message.reply_text("Tidak ada nomor yang bisa dibaca. Tempel nomor gagal yang mau kirim ulang.")
            return
        refund_lines = [l for l in gagal_lines if l not in ulang]
        unit = pl["gagal_nominal"] // max(len(gagal_lines), 1)
        refund_nominal = unit * len(refund_lines)
        o = find_order(uid, pl["provider"])
        nama = (o or {}).get("name", "") or f"ID {uid}"
        pop_pending(update.effective_user.id)
        pop_pilihan_gagal(uid)
        potong, sisa, sisa_bayar = await finalisasi_hasil_pilihan(ctx, uid, pl)
        set_ulang_pending(uid, {"items": [{"provider": pl["provider"], "lines": ulang}],
                                  "name": nama, "username": "", "msg_id": None, "ts": time.time()})
        await _ajukan_ulang_ke_admin(ctx, uid, nama, "", [{"provider": pl["provider"], "lines": ulang}])
        try:
            await ctx.bot.send_message(uid,
                f"ℹ️ Admin memilihkan PILIH SEBAGIAN untuk kamu ({pl['provider']}).\n"
                f"🔁 KIRIM ULANG ({len(ulang)}) diajukan.\n"
                f"💰 KEMBALIKAN SALDO ({len(refund_lines)}) = {rupiah(refund_nominal)} tidak dipotong.\n"
                f"Sisa saldo: {rupiah(sisa)}")
        except Exception as e:
            logging.warning("notify pilihuntuk sebagian: %s", e)
        await update.message.reply_text(
            f"✅ PILIH SEBAGIAN untuk {nama} (ID {uid}).\n"
            f"🔁 KIRIM ULANG ({len(ulang)}) diajukan.\n"
            f"💰 KEMBALIKAN SALDO ({len(refund_lines)}) = {rupiah(refund_nominal)} tidak dipotong.\n"
            f"Sukses dipotong {rupiah(potong)}.")
        return
    if step == "ulang_tolak_alasan":
        # v112: admin ketik alasan penolakan pengajuan kirim ulang.
        alasan = text.strip()
        if not alasan:
            await update.message.reply_text("Alasan tidak boleh kosong. Ketik alasan penolakan.")
            return
        pop_pending(update.effective_user.id)
        await proses_tolak_ulang(update, ctx, p["uid"], alasan)
        return
    if step == "gagal_alasan":
        await update.message.reply_text("Pencet tombol alasan di atas, atau ❌ BATAL.")
        return
    if step == "gagal_alasan_auto":
        await update.message.reply_text("Pencet tombol di atas: GAGALKAN YANG TERDETEKSI / TEMPEL MANUAL.")
        return
    if step == "gagal_alasan_siap":
        await update.message.reply_text("Pencet tombol YA, PROSES GAGAL / BATAL di atas.")
        return
    if step == "gagal_alasan_ketik":
        alasan = text.strip()
        if not alasan:
            await update.message.reply_text("Alasan tidak boleh kosong. Ketik alasan gagalnya.")
            return
        await lanjut_setelah_alasan(update, ctx, p["uid"], p["provider"], alasan)
        return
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
            set_pending(update.effective_user.id, {"step": "gagal_pcs", "uid": uid, "provider": provider})
            await update.message.reply_text(
                f"Berapa PCS yang BATAL / GAGAL untuk member {uid} ({provider})?\nKetik angkanya saja. Contoh: 2")
        else:
            set_pending(update.effective_user.id, {"step": "gagal_provider", "uid": uid})
            await update.message.reply_text(f"Provider member {uid} apa?\nKetik: ISAT / TRI / XL / AXIS / SMARTFREN")
        return
    if step == "gagal_provider":
        provider = normal_provider(text)
        if not provider:
            await update.message.reply_text("Provider tidak dikenal / ditolak. Ketik salah satu: ISAT / TRI / XL / AXIS / SMARTFREN")
            return
        set_pending(update.effective_user.id, {"step": "gagal_pcs", "uid": p["uid"], "provider": provider})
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
        await tanya_nominal_gagal(update, ctx, p["uid"], p["provider"], jumlah, alasan=p.get("alasan", ""))
        return
    if step == "gagal_nominal":
        if text == "❌ BATAL":
            pop_pending(update.effective_user.id)
            await update.message.reply_text("Dibatalkan. Saldo member tidak berubah.")
            return
        if text.startswith("💸 POTONG"):
            uid, provider, gagal_pcs, nominal = p["uid"], p["provider"], p["gagal_pcs"], p["nominal"]
            pop_pending(update.effective_user.id)
            saldo = get_saldo(uid)
            potong = min(saldo, nominal)
            if potong > 0:
                add_saldo(uid, -potong)
            sisa = get_saldo(uid)
            # Kalau semua PCS batal, order selesai -> hapus order tertunda.
            # Kalau sebagian, order tetap tersimpan untuk /sukses sisanya.
            o = find_order(uid, provider)
            catat_event(uid, (o or {}).get("name", ""), "gagal", provider, gagal_pcs, nominal)
            if o and gagal_pcs >= o.get("pcs", 0):
                hapus_draft_duplikat(uid, provider, o.get("pcs", 0))
                pop_order(uid, provider)
            # v107: SEMUA GAGAL lewat sk_cb -> catat status per nomor + tawarkan kirim ulang.
            if p.get("gagal_lines"):
                catat_status_nomor(uid, provider, p["gagal_lines"], "gagal")
                await tawarkan_kirim_ulang(ctx, uid, provider, p["gagal_lines"], alasan=p.get("alasan", ""))
            try:
                await ctx.bot.send_message(uid,
                    f"===== STRUK BIOMETRIK DSE =====\n"
                    f"Tanggal: {wib_now().strftime('%d-%m-%Y %H:%M')} WIB\nMember ID: {uid}\n"
                    f"PENGERJAAN BATAL / GAGAL ⚠️\n"
                    f"Provider: {provider} | PCS batal: {gagal_pcs}\n"
                    + (f"Alasan: {p.get('alasan', '')}\n" if p.get("alasan") else "")
                    + f"Saldo terpotong: {rupiah(potong)} (dikembalikan ke admin)\n"
                    f"Sisa saldo: {rupiah(sisa)}\n\nHubungi admin untuk info lebih lanjut.")
            except Exception as e:
                logging.warning("notify gagal: %s", e)
            await update.message.reply_text(
                f"BATAL DIPROSES untuk {uid}\n"
                f"Provider: {provider} | {gagal_pcs} PCS batal\n"
                + (f"Alasan: {p.get('alasan', '')}\n" if p.get("alasan") else "")
                + f"Saldo dihapus: {rupiah(potong)} | Sisa saldo member: {rupiah(sisa)}")
            return
        await update.message.reply_text("Klik tombol nominal di bawah, atau ❌ BATAL untuk batal.",
            reply_markup=gagal_kb(p["nominal"]))
        return
    if step == "sukses_kembali":
        # v123: alur lama (admin transfer + tombol) diganti -> hasil + pilihan ke member.
        if text == "❌ BATAL":
            pop_pending(update.effective_user.id)
            await update.message.reply_text("Dibatalkan. Saldo member tidak berubah.")
            return
        pop_pending(update.effective_user.id)
        o = find_order(p["uid"], p["provider"])
        semua_lines = (o or {}).get("list", [])
        gagal_lines = p.get("gagal_lines") or []
        gagal_norms = {norm_nomor(l) for l in gagal_lines}
        gagal_icc = {norm_iccid(l) for l in gagal_lines}
        sukses_lines = [l for l in semua_lines
                         if norm_nomor(l) not in gagal_norms and norm_iccid(l) not in gagal_icc]
        gagal_final = [l for l in semua_lines
                       if norm_nomor(l) in gagal_norms or norm_iccid(l) in gagal_icc]
        await kirim_hasil_dan_pilihan(ctx, p["uid"], p["provider"], sukses_lines, gagal_final,
                                      p["sukses_nominal"], p["gagal_nominal"], p["total"],
                                      alasan=p.get("alasan", ""))
        await update.message.reply_text(
            "Alur diganti (v123): hasil + pilihan dikirim ke member, member yang pilih "
            "kirim ulang / kembalikan saldo.\n"
            "Kalau uang gagal sudah terlanjur ditransfer manual, kabari member — "
            "bot tidak akan memotong nominal gagal dari saldo.")
        return

    if step == "sk_gagal_lines":
        # v107: admin tempel nomor gagal (subset order) / SEMUA.
        o = find_order(p["uid"], p["provider"])
        if not o:
            pop_pending(update.effective_user.id)
            await update.message.reply_text("Order ini sudah diproses / tidak ditemukan.")
            return
        if text.strip().upper() in ("SEMUA", "SEMUA GAGAL", "ALL"):
            gagal_lines = list(o.get("list", []))
        else:
            lines = bersihkan_tempel_manual(text)
            if not lines:
                await update.message.reply_text("Tidak ada nomor yang bisa dibaca. Tempel lagi nomor yang gagal, satu nomor per baris, atau ketik SEMUA.")
                return
            order_norms = {norm_nomor(l) for l in o.get("list", [])}
            order_icc = {norm_iccid(l) for l in o.get("list", [])}
            asing = [l for l in lines if norm_nomor(l) not in order_norms and norm_iccid(l) not in order_icc]
            if asing:
                await update.message.reply_text("Nomor ini TIDAK ADA di order:\n" + "\n".join(asing) + "\n\nTempel ulang nomor yang ada di order, atau ketik SEMUA.")
                return
            # Pakai baris asli dari order (biar formatnya konsisten).
            gagal_lines = [l for l in o.get("list", []) if norm_nomor(l) in {norm_nomor(x) for x in lines} or norm_iccid(l) in {norm_iccid(x) for x in lines}]
        pop_pending(update.effective_user.id)
        await proses_gagal_per_nomor(update, ctx, p["uid"], p["provider"], gagal_lines, alasan=p.get("alasan", ""))
        return
    if step == "sk_pcs":
        try:
            jumlah = int(re.sub(r"\D", "", text))
            if jumlah <= 0:
                raise ValueError
        except Exception:
            await update.message.reply_text("Ketik angka PCS-nya saja. Contoh: 10")
            return
        o = find_order(p["uid"], p["provider"])
        if not o:
            pop_pending(update.effective_user.id)
            await update.message.reply_text("Order ini sudah diproses / tidak ditemukan.")
            return
        if jumlah > o["pcs"]:
            await update.message.reply_text(f"Melebihi PCS order ({o['pcs']} PCS). Ketik ulang angkanya.")
            return
        pop_pending(update.effective_user.id)
        await update.message.reply_text(sk_confirm_text(p["uid"], p["provider"], jumlah),
                                        reply_markup=sk_confirm_kb(p["uid"], p["provider"], jumlah))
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
        set_pending(update.effective_user.id, {"step": "kosongkan_confirm", "uid": uid, "saldo": saldo})
        await update.message.reply_text(
            f"Yakin kosongkan saldo member {uid}?\nSaldo sekarang: {rupiah(saldo)} -> jadi Rp0\n\nKetik YA untuk lanjut, atau /batal untuk batal.")
        return
    if step == "kosongkan_confirm":
        if text.upper() in ("YA", "Y", "YES", "OK"):
            uid = p["uid"]
            saldo = get_saldo(uid)
            pop_pending(update.effective_user.id)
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
            pop_pending(update.effective_user.id)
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
            set_pending(update.effective_user.id, {"step": "pcs", "uid": uid, "provider": provider})
            await update.message.reply_text(
                f"Berapa PCS yang SUKSES untuk member {uid} ({provider})?\nKetik angkanya saja. Contoh: 12")
        else:
            set_pending(update.effective_user.id, {"step": "provider", "uid": uid})
            await update.message.reply_text(f"Provider member {uid} apa?\nKetik: ISAT / TRI / XL / AXIS / SMARTFREN")
        return
    if step == "provider":
        provider = normal_provider(text)
        if not provider:
            await update.message.reply_text("Provider tidak dikenal / ditolak. Ketik salah satu: ISAT / TRI / XL / AXIS / SMARTFREN")
            return
        set_pending(update.effective_user.id, {"step": "pcs", "uid": p["uid"], "provider": provider})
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
        pop_pending(update.effective_user.id)
        await proses_sukses(update, ctx, p["uid"], p["provider"], jumlah)
        return

async def tambah(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # Admin: /tambah <id_user> <nominal> — tambah saldo member setelah bukti top up dicek
    if not is_admin(update.effective_user.id):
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

async def restore_doc(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # v97: admin kirim file backup JSON (dari pesan backup bot) -> file data dipulihkan.
    # Jalan juga saat admin kejebak state NOMINAL/dll, karena DOCUMENT gak ditangkap ConversationHandler.
    doc = update.message.document
    if not doc:
        return  # v99: ATTACHMENT juga nangkep foto/dll -> cuma dokumen backup yang diproses
    if not is_admin(update.effective_user.id):
        return
    name = (doc.file_name or "").strip()
    if name not in BACKUP_FILES:
        await update.message.reply_text(
            f"File {name or '(tanpa nama)'} bukan file data bot.\nKirim salah satu file backup: " + ", ".join(BACKUP_FILES))
        return
    try:
        f = await ctx.bot.get_file(doc.file_id)
        raw = bytes(await f.download_as_bytearray())
        obj = json.loads(raw.decode("utf-8"))
    except Exception:
        await update.message.reply_text(f"File {name} rusak / bukan JSON valid. Tidak disimpan.")
        return
    with open(name, "wb") as fh:
        fh.write(raw)
    catat_logadmin(update.effective_user.id, "restore", name)
    if name == ORDERS_FILE and isinstance(obj, dict):
        total_order = sum(len(v) for v in obj.values() if isinstance(v, list))
        total_pcs = sum(o.get("pcs", 0) for v in obj.values() if isinstance(v, list) for o in v if isinstance(o, dict))
        info = f" | {total_order} order, {total_pcs} PCS"
    elif name == SALDO_FILE and isinstance(obj, dict):
        info = f" | {len(obj)} member, total saldo {rupiah(sum(obj.values()))}" if obj and all(isinstance(v, (int, float)) for v in obj.values()) else f" | {len(obj)} entri"
    elif isinstance(obj, dict):
        info = f" | {len(obj)} entri"
    elif isinstance(obj, list):
        info = f" | {len(obj)} item"
    else:
        info = ""
    await update.message.reply_text(f"✅ {name} dipulihkan{info}.\nLanjut kirim file backup lainnya, atau cek /sukses.")

# ---------- MENU /sukses v98: daftar order flat + detail + konfirmasi ----------
def sk_hitungan(uid, provider, pcs_sukses):
    o = find_order(uid, provider)
    total_pcs = o["pcs"] if o else pcs_sukses
    sukses_nominal, h = total_harga(provider, pcs_sukses, uid)
    gagal_pcs = max(0, total_pcs - pcs_sukses)
    gagal_nominal, _ = total_harga(provider, gagal_pcs, uid)
    total, _ = total_harga(provider, total_pcs, uid)
    saldo = get_saldo(uid)
    potong = min(saldo, total)
    sisa_bayar = max(sukses_nominal - potong + gagal_nominal, 0)
    return {"o": o, "total_pcs": total_pcs, "sukses_nominal": sukses_nominal, "h": h,
            "gagal_pcs": gagal_pcs, "gagal_nominal": gagal_nominal, "total": total,
            "saldo": saldo, "potong": potong, "sisa_bayar": sisa_bayar, "sisa_saldo": saldo - potong}

def sk_list_text():
    total = sum(len(v) for v in load_orders().values())
    return f"📋 ORDER TERTUNDA ({total})\nPilih order yang mau diproses:"

def sk_list_kb():
    rows = []
    for uid, lst in load_orders().items():
        for o in lst:
            total, _ = total_harga(o["provider"], o["pcs"], uid)
            rows.append([InlineKeyboardButton(
                f"👤 {o.get('name', '')} | {o['provider']} | {o['pcs']} PCS | {rupiah(total)}",
                callback_data=f"sk_ord_{uid}_{o['provider']}")])
    rows.append([InlineKeyboardButton("🔄 REFRESH", callback_data="sk_list"),
                 InlineKeyboardButton("❌ TUTUP", callback_data="sk_close")])
    return InlineKeyboardMarkup(rows)

def sk_detail_text(uid, provider):
    o = find_order(uid, provider)
    if not o:
        return "Order ini sudah diproses / tidak ditemukan."
    h = sk_hitungan(uid, provider, o["pcs"])
    txt = (banner("🧾", f"DETAIL ORDER — {badge_provider(provider)}")
           + f"\n👤 {o.get('name', '')} (ID {uid})  •  📦 {o['pcs']} PCS  •  💰 {rupiah(h['total'])}"
           + f"\n👛 Saldo: {rupiah(h['saldo'])} → Potong {rupiah(h['potong'])} | Sisa {rupiah(h['sisa_saldo'])}")
    if h['sisa_bayar'] > 0:
        txt += f"\n⚠️ Sisa bayar: {rupiah(h['sisa_bayar'])}"
    txt += f"\n\n{BAR}\n🎯 Pilih aksi di bawah 👇"
    return txt

def sk_detail_kb(uid, provider):
    o = find_order(uid, provider)
    pcs = o["pcs"] if o else 0
    # v132: SEMUA GAGAL balik ke sini — 1 layar buat sukses & gagal.
    # 1 tombol per baris. TUTUP dihapus, KEMBALI sudah cukup.
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ SEMUA SUKSES", callback_data=f"sk_all_{uid}_{provider}")],
        [InlineKeyboardButton("✏️ ISI PCS SUKSES", callback_data=f"sk_inp_{uid}_{provider}")],
        [InlineKeyboardButton("🔢 PILIH NOMOR GAGAL", callback_data=f"sk_pilihgagal_{uid}_{provider}")],
        [InlineKeyboardButton("❌ SEMUA GAGAL", callback_data=f"sk_gagal_{uid}_{provider}")],
        [InlineKeyboardButton("⬅️ KEMBALI", callback_data="sk_list")]])

def sk_confirm_text(uid, provider, jumlah, gagal_mode=False, alasan=""):
    o = find_order(uid, provider)
    nama = o.get("name", "") if o else ""
    if gagal_mode:
        h = sk_hitungan(uid, provider, 0)
        txt = (banner("❌", f"KONFIRMASI GAGAL — {badge_provider(provider)}")
               + f"\n👤 {nama} (ID {uid})"
               + f"\n💸 Gagal: {h['total_pcs']} x {rupiah(h['h'])} = {rupiah(h['total'])}"
               + f"\n👛 Saldo: {rupiah(h['saldo'])}")
        if alasan:
            txt += f"\n⚠️ Alasan: {alasan_hias(alasan)}"
        # v133: kalau gagalnya soal ICCID/nomor, tampilkan rincian per jenis biar admin cek sekilas.
        if o and any(k in alasan for k in ("ICCID", "NOMOR")):
            daftar = o.get("list", [])
            n_i = sum(1 for l in daftar if sebab_iccid(l))
            n_n = sum(1 for l in daftar if sebab_nomor(l, provider))
            n_b = sum(1 for l in daftar if sebab_iccid(l) and sebab_nomor(l, provider))
            txt += f"\nRincian: ICCID salah {n_i} | Nomor salah {n_n}" + (f" | keduanya {n_b}" if n_b else "")
        return txt
    h = sk_hitungan(uid, provider, jumlah)
    txt = (f"✅ KONFIRMASI — {nama} ({uid}) | {provider}\n"
           f"Sukses: {jumlah} x {rupiah(h['h'])} = {rupiah(h['sukses_nominal'])}\n"
           f"Gagal: {h['gagal_pcs']} x {rupiah(h['h'])} = {rupiah(h['gagal_nominal'])}\n"
           f"Potong {rupiah(h['potong'])} | Sisa {rupiah(h['sisa_saldo'])}")
    if h["sisa_bayar"] > 0:
        txt += f"\n⚠️ Sisa bayar: {rupiah(h['sisa_bayar'])}"
    if h["gagal_nominal"] > 0:
        txt += f"\n⚠️ Kembalikan {rupiah(h['gagal_nominal'])} ke member dulu."
    return txt

def sk_confirm_kb(uid, provider, jumlah, gagal_mode=False, alasan_idx=-1):
    if gagal_mode:
        # v116: indeks alasan ikut di callback biar nyampe ke proses gagal.
        cb = f"sk_gogagal_{uid}_{provider}_{alasan_idx}" if alasan_idx >= 0 else f"sk_gogagal_{uid}_{provider}"
        return InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ YA, PROSES GAGAL", callback_data=cb)],
            [InlineKeyboardButton("⬅️ KEMBALI", callback_data=f"sk_ord_{uid}_{provider}")]])
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ YA, PROSES", callback_data=f"sk_go_{uid}_{provider}_{jumlah}")],
        [InlineKeyboardButton("⬅️ KEMBALI", callback_data=f"sk_ord_{uid}_{provider}")]])

# ---------- MENU GAGAL v116 ----------
ALASAN_GAGAL = ["KARTU NON AKTIF", "NIK SUDAH TERDAFTAR", "KTP TIDAK SESUAI",
                "ICCID TIDAK VALID", "NOMOR TIDAK VALID", "ICCID + NOMOR TIDAK VALID",
                "FOTO BLUR", "NOMOR SUDAH TERDAFTAR", "SISTEM OPERATOR ERROR"]

def gagal_alasan_text(uid, provider):
    # v134: banner + info order + ajakan pilih.
    o = find_order(uid, provider)
    nama = o.get("name", "") if o else ""
    return (banner("❌", f"GAGAL — {badge_provider(provider)}")
            + f"\n👤 {nama} (ID {uid})\n\nAlasan gagalnya apa? 👇")

def gagal_alasan_kb(uid, provider):
    rows = []
    for i in range(0, len(ALASAN_GAGAL), 2):
        row = [InlineKeyboardButton(alasan_hias(ALASAN_GAGAL[i]), callback_data=f"gf_rsn_{uid}_{provider}_{i}")]
        if i + 1 < len(ALASAN_GAGAL):
            row.append(InlineKeyboardButton(alasan_hias(ALASAN_GAGAL[i + 1]), callback_data=f"gf_rsn_{uid}_{provider}_{i + 1}"))
        rows.append(row)
    rows.append([InlineKeyboardButton("✏️ ALASAN LAIN (KETIK)", callback_data=f"gf_ketik_{uid}_{provider}")])
    rows.append([InlineKeyboardButton("⬅️ KEMBALI", callback_data=f"gf_batal_{uid}_{provider}")])
    return InlineKeyboardMarkup(rows)

def gagal_auto_text(uid, provider, alasan, groups, catatan=""):
    # v118: groups = [(judul, [(baris, sebab), ...]), ...] biar campuran kelihatan 2 kelompok.
    o = find_order(uid, provider)
    nama = o.get("name", "") if o else ""
    total = len((o or {}).get("list", []))
    n_gagal = len({l for _, entries in groups for l, _ in entries})
    h = (banner("🔍", f"DETEKSI OTOMATIS — {badge_provider(provider)}")
         + f"\n👤 {nama} (ID {uid})\n⚠️ Alasan: {alasan_hias(alasan)}\n")
    if catatan:
        h += f"{catatan}\n"
    h += "\n"
    if not groups:
        return (h + "Tidak ada nomor yang terdeteksi cacat di order ini.\n"
                "Mungkin ICCID/nomornya salah di sisi operator tapi formatnya kelihatan benar.\n"
                "Tempel manual nomor yang gagal.")
    for judul, entries in groups:
        h += f"{alasan_hias(judul)} ({len(entries)}):\n" + "\n".join(f"• {l} — {s}" for l, s in entries) + "\n\n"
    h += f"{BAR}\n✅ Sisanya ({total - n_gagal} PCS) otomatis SUKSES."
    return h

def gagal_auto_kb(uid, provider, alasan, n_primary, n_other):
    rows = []
    if n_primary:
        label = "YANG TERDETEKSI" if not n_other else f"{alasan} SAJA"
        rows.append([InlineKeyboardButton(f"✅ GAGALKAN {label} ({n_primary} PCS)",
                                          callback_data=f"gf_auto_{uid}_{provider}_0")])
    if n_other:
        rows.append([InlineKeyboardButton(f"✅ GAGALKAN SEMUA ({n_primary + n_other} PCS)",
                                          callback_data=f"gf_auto_{uid}_{provider}_1")])
    rows.append([InlineKeyboardButton("✏️ TEMPEL MANUAL", callback_data=f"gf_manual_{uid}_{provider}")])
    rows.append([InlineKeyboardButton("⬅️ KEMBALI", callback_data=f"gf_batal_{uid}_{provider}")])
    return InlineKeyboardMarkup(rows)

async def lanjut_setelah_alasan(update, ctx, uid, provider, alasan, idx=-1):
    # Setelah alasan dipilih/diketik: lanjut sesuai mode gagal yang dipilih admin.
    p = load_pending().get(str(update.effective_user.id)) or {}
    mode = p.get("mode", "all")
    pop_pending(update.effective_user.id)
    q = getattr(update, "callback_query", None)
    if mode == "all":
        if idx >= 0:
            kb = sk_confirm_kb(uid, provider, 0, gagal_mode=True, alasan_idx=idx)
        else:
            # Alasan ketik bebas tidak muat di callback -> simpan di pending.
            set_pending(update.effective_user.id, {"step": "gagal_alasan_siap", "mode": "all",
                                                   "uid": uid, "provider": provider, "alasan": alasan})
            kb = sk_confirm_kb(uid, provider, 0, gagal_mode=True)
        txt = sk_confirm_text(uid, provider, 0, gagal_mode=True, alasan=alasan)
        if q:
            await q.edit_message_text(txt, reply_markup=kb)
        else:
            await update.message.reply_text(txt, reply_markup=kb)
        return
    if mode == "pick":
        set_pending(update.effective_user.id, {"step": "sk_gagal_lines", "uid": uid, "provider": provider,
                                               "alasan": alasan})
        o = find_order(uid, provider)
        if q:
            await q.answer("Terhubung ke member.")
        await ctx.bot.send_message(ADMIN_ID,
            f"Tempel NOMOR yang GAGAL untuk member {uid} ({provider}), satu nomor per baris.\n"
            f"Tempel persis seperti list di bawah, tanpa nomor urut / bullet.\n"
            f"List order:\n" + "\n".join((o or {}).get("list", [])) +
            "\n\nKetik SEMUA kalau semuanya gagal. Ketik /batal untuk batal.")
        return
    # mode == "pcs"
    set_pending(update.effective_user.id, {"step": "gagal_pcs", "uid": uid, "provider": provider,
                                           "alasan": alasan})
    if q:
        await q.answer("Terhubung ke member.")
    await ctx.bot.send_message(ADMIN_ID,
        f"Berapa PCS yang GAGAL untuk member {uid} ({provider})?\nKetik angkanya saja.")
    return

async def gf_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not is_admin(update.effective_user.id):
        await q.answer("Hanya admin yang bisa pencet ini.", show_alert=True)
        return
    m = re.fullmatch(r"gf_(menu|all|pick|inp|back|batal|ketik|rsn|auto|manual)_(?:(\d+)_([A-Z]+)(?:_(\d+))?)?", q.data or "")
    if not m:
        await q.answer("Data tidak valid.")
        return
    kind, uid_s, provider, idx_s = m.group(1), m.group(2), m.group(3), m.group(4)
    uid = int(uid_s) if uid_s else None
    if kind in ("menu", "batal"):
        pop_pending(update.effective_user.id)
        if not find_order(uid, provider):
            await q.answer("Order ini sudah diproses / tidak ditemukan.")
            return
        # v132: KEMBALI dari menu alasan -> layar detail sukses & gagal yang sama.
        await q.edit_message_text(sk_detail_text(uid, provider), reply_markup=sk_detail_kb(uid, provider))
        return
    if kind == "back":
        pop_pending(update.effective_user.id)
        await q.edit_message_text(sk_detail_text(uid, provider), reply_markup=sk_detail_kb(uid, provider))
        return
    if kind == "inp":
        # v127: tombol ISI PCS GAGAL sudah dihapus (tidak pasti nomor mana yang gagal).
        await q.answer("Tombol ini sudah dihapus. Pakai PILIH NOMOR GAGAL biar pasti nomornya.", show_alert=True)
        return
    if kind in ("all", "pick"):
        if not find_order(uid, provider):
            await q.answer("Order ini sudah diproses / tidak ditemukan.")
            return
        set_pending(update.effective_user.id, {"step": "gagal_alasan", "mode": kind,
                                               "uid": uid, "provider": provider})
        await q.edit_message_text(gagal_alasan_text(uid, provider), reply_markup=gagal_alasan_kb(uid, provider))
        return
    if kind == "ketik":
        if not find_order(uid, provider):
            await q.answer("Order ini sudah diproses / tidak ditemukan.")
            return
        p = load_pending().get(str(update.effective_user.id)) or {}
        set_pending(update.effective_user.id, {"step": "gagal_alasan_ketik", "mode": p.get("mode", "all"),
                                               "uid": uid, "provider": provider})
        try:
            await q.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        await q.answer("Ketik alasannya.")
        await ctx.bot.send_message(ADMIN_ID, "Ketik alasan gagalnya (bebas).")
        return
    if kind == "auto":
        # v118: _0 = kelompok yang dipilih saja, _1 = semua kelompok (campuran).
        p = load_pending().get(str(update.effective_user.id)) or {}
        if p.get("step") != "gagal_alasan_auto" or not find_order(uid, provider):
            await q.answer("Sesi sudah berakhir.")
            return
        pilih_semua = (idx_s == "1")
        det = p.get("detected_all") if pilih_semua else p.get("detected")
        det = det or []
        alasan = p.get("alasan", "")
        if pilih_semua and p.get("other_n", 0) > 0 and "+" not in alasan:
            alasan = "ICCID + NOMOR TIDAK VALID"
        pop_pending(update.effective_user.id)
        try:
            await q.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        await proses_gagal_per_nomor(update, ctx, uid, provider, det, alasan=alasan)
        return
    if kind == "manual":
        # v117: deteksi kosong / admin mau pilih sendiri -> tempel manual.
        p = load_pending().get(str(update.effective_user.id)) or {}
        if p.get("step") != "gagal_alasan_auto":
            await q.answer("Sesi sudah berakhir.")
            return
        await lanjut_setelah_alasan(update, ctx, uid, provider, p.get("alasan", ""))
        return
    if kind == "rsn":
        idx = int(idx_s) if idx_s else -1
        if idx < 0 or idx >= len(ALASAN_GAGAL) or not find_order(uid, provider):
            await q.answer("Data tidak valid.")
            return
        alasan = ALASAN_GAGAL[idx]
        pend = load_pending().get(str(update.effective_user.id)) or {}
        if alasan in ("ICCID TIDAK VALID", "NOMOR TIDAK VALID", "ICCID + NOMOR TIDAK VALID") and pend.get("mode") == "pick":
            # v118: scan order, kelompokkan cacat ICCID & cacat NOMOR (bisa campuran).
            o = find_order(uid, provider)
            det_iccid, det_nomor = [], []
            for l in (o or {}).get("list", []):
                si, sn = sebab_iccid(l), sebab_nomor(l, provider)
                if si:
                    det_iccid.append((l, si))
                if sn:
                    det_nomor.append((l, sn))
            if alasan == "ICCID TIDAK VALID":
                primary, other = det_iccid, det_nomor
                primary_judul, other_judul, other_alasan = "ICCID TIDAK VALID", "NOMOR TIDAK VALID", "NOMOR TIDAK VALID"
            elif alasan == "NOMOR TIDAK VALID":
                primary, other = det_nomor, det_iccid
                primary_judul, other_judul, other_alasan = "NOMOR TIDAK VALID", "ICCID TIDAK VALID", "ICCID TIDAK VALID"
            else:
                primary, other = [], []
                primary_judul, other_judul, other_alasan = "", "", ""
            catatan = ""
            alasan_tampil = alasan
            if alasan in ("ICCID TIDAK VALID", "NOMOR TIDAK VALID"):
                if not primary and other:
                    # Yang dipilih kosong, tapi jenis lain ada -> tawarkan jenis lain.
                    primary, other = other, []
                    primary_judul, other_judul = other_judul, ""
                    alasan_tampil = other_alasan
                    catatan = f"Tidak ada yang cacat {alasan.lower()}, tapi ketemu {len(primary)} yang {other_alasan.lower()}."
                groups = []
                if primary:
                    groups.append((primary_judul, primary))
                if other:
                    groups.append((other_judul, other))
                union = [l for l, _ in primary] + [l for l, _ in other if l not in {x for x, _ in primary}]
            else:
                groups = []
                if det_iccid:
                    groups.append(("ICCID TIDAK VALID", det_iccid))
                if det_nomor:
                    groups.append(("NOMOR TIDAK VALID", det_nomor))
                union = [l for l, _ in det_iccid] + [l for l, _ in det_nomor if l not in {x for x, _ in det_iccid}]
                primary = [(l, sebab_gabungan(l, provider) or "") for l in union]
            set_pending(update.effective_user.id, {"step": "gagal_alasan_auto", "mode": "pick",
                                                   "uid": uid, "provider": provider, "alasan": alasan_tampil,
                                                   "detected": [l for l, _ in primary],
                                                   "detected_all": union, "other_n": len(other)})
            await q.edit_message_text(gagal_auto_text(uid, provider, alasan_tampil, groups, catatan=catatan),
                                      reply_markup=gagal_auto_kb(uid, provider, alasan_tampil, len(primary), len(other)))
            return
        await lanjut_setelah_alasan(update, ctx, uid, provider, alasan, idx)
        return

async def sk_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not is_admin(update.effective_user.id):
        await q.answer("Hanya admin yang bisa pencet ini.", show_alert=True)
        return
    m = re.fullmatch(r"sk_(list|close|ord|all|inp|pilihgagal|gagal|go|gogagal)(?:_(\d+)_([A-Z]+)(?:_(\d+))?)?", q.data or "")  # v132: sk_list/sk_close tanpa uid juga match (dulu TUTUP & KEMBALI mati)
    if not m:
        await q.answer("Data tidak valid.")
        return
    kind, uid_s, provider, jumlah_s = m.group(1), m.group(2), m.group(3), m.group(4)
    uid = int(uid_s) if uid_s else None
    if kind == "list":
        if not load_orders():
            await q.edit_message_text("Tidak ada order tertunda.", reply_markup=None)
            return
        await q.edit_message_text(sk_list_text(), reply_markup=sk_list_kb())
        return
    if kind == "close":
        pop_pending(update.effective_user.id)
        await q.edit_message_text("Menu ditutup.", reply_markup=None)
        return
    o = find_order(uid, provider) if provider else None
    if kind == "ord":
        if not o:
            await q.answer("Order ini sudah diproses / tidak ditemukan.")
            await q.edit_message_text(sk_list_text(), reply_markup=sk_list_kb())
            return
        await q.edit_message_text(sk_detail_text(uid, provider), reply_markup=sk_detail_kb(uid, provider))
        return
    if kind == "all":
        if not o:
            await q.answer("Order ini sudah diproses / tidak ditemukan.")
            return
        await q.edit_message_text(sk_confirm_text(uid, provider, o["pcs"]), reply_markup=sk_confirm_kb(uid, provider, o["pcs"]))
        return
    if kind == "inp":
        if not o:
            await q.answer("Order ini sudah diproses / tidak ditemukan.")
            return
        try:
            await q.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        set_pending(update.effective_user.id, {"step": "sk_pcs", "uid": uid, "provider": provider})
        await q.answer("Terhubung ke member.")
        await ctx.bot.send_message(ADMIN_ID,
            f"Berapa PCS SUKSES? Total: {o['pcs']} PCS.\nKetik angkanya saja.")
        try:
            await ctx.bot.send_message(uid, f"⏳ ADMIN SEDANG MEMPROSES order {provider} kamu.")
        except Exception:
            pass
        return
    if kind == "pilihgagal":
        # v116: tanya alasan dulu, baru tempel nomor yang gagal.
        if not o:
            await q.answer("Order ini sudah diproses / tidak ditemukan.")
            return
        set_pending(update.effective_user.id, {"step": "gagal_alasan", "mode": "pick",
                                               "uid": uid, "provider": provider})
        await q.edit_message_text(gagal_alasan_text(uid, provider), reply_markup=gagal_alasan_kb(uid, provider))
        return
    if kind == "gagal":
        # v116: tanya alasan dulu, baru konfirmasi SEMUA GAGAL.
        if not o:
            await q.answer("Order ini sudah diproses / tidak ditemukan.")
            return
        set_pending(update.effective_user.id, {"step": "gagal_alasan", "mode": "all",
                                               "uid": uid, "provider": provider})
        await q.edit_message_text(gagal_alasan_text(uid, provider), reply_markup=gagal_alasan_kb(uid, provider))
        return
    if kind == "gogagal":
        if not o:
            await q.answer("Order ini sudah diproses / tidak ditemukan.")
            return
        try:
            await q.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        # v116: alasan dari indeks callback, atau dari pending (alasan ketik bebas).
        idx = int(jumlah_s) if jumlah_s else -1
        alasan = ALASAN_GAGAL[idx] if 0 <= idx < len(ALASAN_GAGAL) else ""
        if not alasan:
            pend = load_pending().get(str(update.effective_user.id)) or {}
            if pend.get("step") == "gagal_alasan_siap":
                alasan = pend.get("alasan", "")
                pop_pending(update.effective_user.id)
        await tanya_nominal_gagal(update, ctx, uid, provider, o["pcs"], gagal_lines=o.get("list", []), alasan=alasan)
        return
    if kind == "go":
        jumlah = int(jumlah_s) if jumlah_s else 0
        key = f"{uid}_{provider}_{jumlah}"
        done = ctx.bot_data.setdefault("sk_done", set())
        if key in done or not o:
            await q.answer("Sudah diproses / order tidak ditemukan.")
            return
        done.add(key)
        try:
            await q.edit_message_reply_markup(reply_markup=None)
        except Exception:
            pass
        await proses_sukses(update, ctx, uid, provider, jumlah)
        return

async def status_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # v101: /status - cek kesehatan bot dalam 1 perintah (admin saja).
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Hanya admin yang bisa pakai /status.")
        return
    orders = load_orders()
    n_order = sum(len(v) for v in orders.values())
    n_pcs = sum(o.get("pcs", 0) for v in orders.values() for o in v if isinstance(o, dict))
    saldo = load_saldo()
    tunggakan = load_tunggakan()
    riwayat = load_json_file(RIWAYAT_FILE, [])
    harga = load_harga()
    remind = load_json_file(REMIND_FILE, {})
    total_saldo = sum(v for v in saldo.values() if isinstance(v, (int, float)))
    total_tunggakan = sum(v for v in tunggakan.values() if isinstance(v, (int, float)))
    mode = "⛔ TUTUP" if is_tutup() else "✅ BUKA"
    await update.message.reply_text(
        f"✅ {VERSION} — HIDUP\n"
        f"Waktu: {wib_now().strftime('%d-%m-%Y %H:%M')} WIB\n\n"
        f"📁 DATA:\n"
        f"Order tertunda: {n_order} order ({n_pcs} PCS)\n"
        f"Saldo: {len(saldo)} member, total {rupiah(total_saldo)}\n"
        f"Tunggakan: {len(tunggakan)} member, total {rupiah(total_tunggakan)}\n"
        f"Riwayat: {len(riwayat) if isinstance(riwayat, list) else '-'} entri\n\n"
        f"💰 HARGA: SMARTFREN {rupiah(harga['SMARTFREN'])} | ISAT {rupiah(harga['ISAT'])} | "
        f"TRI {rupiah(harga['TRI'])} | XL/AXIS {rupiah(harga['XL'])}/{rupiah(harga['AXIS'])}\n\n"
        f"⚙️ SISTEM:\n"
        f"Mode: {mode}\n"
        f"Backup harian terakhir: {remind.get('last_backup', '-')}\n"
        f"Admin: {len(semua_admin())} orang\n\n"
        f"🧪 TES CEPAT: /sukses | /orderan | /laporan | /backup")

async def saldo_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if ctx.args and is_admin(update.effective_user.id):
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
    if not is_admin(update.effective_user.id):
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


# ---------- v102: tombol menu = ENTRY POINT ----------
# Penyebab "orang lain gak terbaca": tombol cuma jalan kalau user udah punya
# conversation. Habis redeploy (persistence kehapus), semua member jadi fresh ->
# pencet REGISTRASI/CEK HARGA = bot diem. List masih kebales karena list-regex
# emang entry point. Sekarang semua tombol menu juga entry point.
MENU_BUTTONS = ["▶️ LANJUTKAN ORDER", "📝 REGISTRASI", "💰 BAYAR SISA", "💰 CEK HARGA", "🎁 PROMO",
                "💳 SALDO SAYA", "📋 CARA LIST", "🕐 JAM KERJA", "🏆 LEADERBOARD", "🆘 BANTUAN",
                "🌐 BAHASA", "🔁 KIRIM ULANG", "🏠 MENU", "⬅️ KEMBALI",
                "REGISTRASI", "CEK HARGA", "PROMO", "SALDO SAYA", "CARA LIST", "JAM KERJA",
                "LEADERBOARD", "BANTUAN", "BAYAR SISA", "LANJUTKAN ORDER", "KIRIM ULANG", "MENU", "KEMBALI"]
MENU_ENTRY_RE = "^(" + "|".join(re.escape(b) for b in MENU_BUTTONS) + ")$"

async def menu_entry(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # User fresh (belum ada conversation) pencet tombol menu -> masuk lewat menu_msg.
    return await menu_msg(update, ctx)

# ---------- HAPUS OTOMATIS v109: list yang ditolak langsung terhapus ----------
HAPUS_TOLAK_DELAY = 60  # detik: pesan penolakan bot ikut terhapus, tapi member sempat baca alasannya.

async def _hapus_pesan_nanti(ctx, chat_id, msg_id, delay):
    try:
        await asyncio.sleep(delay)
        await ctx.bot.delete_message(chat_id, msg_id)
    except Exception:
        pass

async def hapus_ditolak(update, ctx, bot_msg=None):
    # v109: pesan list yang DITOLAK langsung dihapus (chat pribadi + grup) biar gak nyangkut / dicopas.
    try:
        await update.message.delete()
    except Exception:
        pass
    if bot_msg is not None:
        try:
            asyncio.create_task(_hapus_pesan_nanti(ctx, bot_msg.chat_id, bot_msg.message_id, HAPUS_TOLAK_DELAY))
        except Exception:
            pass

async def tolak_dan_hapus(update, ctx, teks, **kw):
    # v109: kirim pesan penolakan, langsung hapus pesan list member, jadwalkan hapus pesan penolakan.
    try:
        m = await update.message.reply_text(teks + "\n⏳ Pesan ini terhapus otomatis.", **kw)
    except Exception:
        return None
    await hapus_ditolak(update, ctx, m)
    return m

# ---------- ANTI-DIAM v110: error / pesan nyasar TIDAK BOLEH bikin bot diam ----------
def tangkap_error(jatuh):
    # Bungkus handler list: error apa pun -> member dikasih tau + disuruh kirim ulang, jangan diam.
    def deco(fn):
        async def bungkus(update, ctx):
            try:
                return await fn(update, ctx)
            except Exception:
                logging.exception("error %s", fn.__name__)
                try:
                    await update.message.reply_text(
                        "⚠️ BOT ERROR — list kamu gagal diproses (gangguan sistem), bukan ditolak. "
                        "Kirim ulang list yang sama. Kalau masih error, hubungi admin.",
                        reply_markup=menu_kb(uid=update.effective_user.id))
                except Exception:
                    pass
                return jatuh
        return bungkus
    return deco

async def fallback_jawab(update, ctx):
    # v110: teks apa pun yang lolos dari semua state handler HARUS dibalas — jangan jatuh ke /cancel doang.
    try:
        if is_list_text(update.message.text):
            return await tolak_list_langsung(update, ctx)
        await update.message.reply_text("Silahkan pilih menu di bawah:",
            reply_markup=menu_kb(uid=update.effective_user.id))
    except Exception:
        logging.exception("fallback_jawab error")
    return MENU

async def on_error(update, ctx):
    # v110: error handler global — error di handler mana pun tidak boleh bikin bot diam.
    logging.exception("update error: %s", getattr(ctx, "error", None))
    try:
        if update and update.effective_message:
            await update.effective_message.reply_text(
                "⚠️ BOT ERROR — pesan kamu gagal diproses (gangguan sistem). Kirim ulang pesanmu. "
                "Kalau masih error, hubungi admin.")
    except Exception:
        pass
    try:
        await ctx.bot.send_message(ADMIN_ID, f"⚠️ BOT ERROR: {getattr(ctx, 'error', None)!r}\nUpdate: {str(update)[:500]}")
    except Exception:
        pass

# ---------- TOLAK LIST LANGSUNG v92: list tanpa REGISTRASI = DITOLAK ----------
@tangkap_error(MENU)
async def tolak_list_langsung(update, ctx):
    uid = update.effective_user.id
    # v107: sesi kirim ulang nomor gagal didahulukan dari semua jalur list.
    sesi = load_resend().get(str(uid))
    if sesi and is_list_text(update.message.text):
        return await proses_resend_gagal(update, ctx, sesi)
    # v103: JANGAN tolak buta. Bot sering udah nyuruh kirim list (lewat BENAR / CEK /
    # KIRIM LIST) tapi state member ke-reset (redeploy / pindah chat / kepencet MENU)
    # -> list yang sah ikut ditolak. Cek dulu ada order jalan / draft gak?
    items = ctx.user_data.get("items")
    if not items:
        draft = load_draft(uid)
        if draft and draft.get("items"):
            items = draft["items"]
            ctx.user_data["items"] = items
            ctx.user_data["total"] = draft.get("total", sum(i.get("total", 0) for i in items))
            ctx.user_data["auto_lists"] = draft.get("auto_lists")
            ctx.user_data["list_index"] = draft.get("list_index", 0)
            ctx.user_data["terpotong"] = draft.get("terpotong", False)
    if items:
        total = ctx.user_data.get("total", 0) or sum(i.get("total", 0) for i in items)
        # Gate bayar: udah lewat KIRIM LIST (terpotong) ATAU saldo/DP udah cukup.
        if ctx.user_data.get("terpotong") or get_saldo(uid) >= dp_minimal(total):
            ctx.user_data["terpotong"] = True
            save_draft(uid, ctx)
            return await list_msg(update, ctx)
        await update.message.reply_text(
            f"🤖 Order kamu ketemu ({sum(i.get('pcs', 0) for i in items)} PCS), tapi saldo/DP belum cukup.\n"
            f"Total: {rupiah(total)} | Saldo: {rupiah(get_saldo(uid))}.\n"
            "Top up dulu / pencet ▶️ LANJUTKAN ORDER, baru kirim list.",
            reply_markup=menu_kb(uid=uid))
        return MENU
    # v108: state hilang (redeploy / kepencet MENU) tapi list-nya cocok riwayat sendiri -> itu KIRIM ULANG, terima.
    garis = [l.strip() for l in update.message.text.splitlines() if l.strip()]
    ok_nyasar = [l for l in garis if re.fullmatch(r"08\d{8,11}\s+\d{4}", l)]
    prov_nyasar = cek_list_pernah_dilist(uid, ok_nyasar) if ok_nyasar else None
    if prov_nyasar:
        await terima_kirim_ulang(update, ctx, prov_nyasar, ok_nyasar)
        return MENU
    # v122: list cocok order yang masih diproses admin -> suruh TUNGGU, bukan REGISTRASI.
    if ok_nyasar and _nyasar_cocok_order_terbuka(uid, ok_nyasar):
        await tolak_dan_hapus(update, ctx,
            "⏳ Order kamu masih diproses admin.\nTunggu sampai selesai, baru tempel lagi nomor yang gagal.",
            reply_markup=menu_kb(uid=uid))
        return MENU
    teks = "❌ LIST DITOLAK — kirim lewat 📝 REGISTRASI dulu."
    await tolak_dan_hapus(update, ctx, teks, reply_markup=menu_kb(uid=uid))
    return MENU

def _nyasar_cocok_order_terbuka(uid, lines):
    # v122: tempelan member cocok order yang MASIH DIPROSES admin (belum masuk riwayat).
    nums = {re.sub(r"\D", "", l.split()[0]) for l in lines if l.split()}
    icc = {re.sub(r"\D", "", l.split()[1]) for l in lines if len(l.split()) > 1}
    for o in get_orders(uid):
        old_nums = {re.sub(r"\D", "", l.split()[0]) for l in o.get("list", []) if l.split()}
        old_icc = {re.sub(r"\D", "", l.split()[1]) for l in o.get("list", []) if len(l.split()) > 1}
        if (nums & old_nums) or (icc & old_icc):
            return True
    return False

# ---------- BAYAR SISA v131: ringkas & lengkap — 1 teks + 1 keyboard buat semua jalur ----------
def teks_bayar_sisa(uid):
    # Satu-satunya teks BAYAR SISA: dipakai menu, /sisa, konfirmasi, & pesan error.
    tunggakan = get_tunggakan(uid)
    saldo = get_saldo(uid)
    teks = (f"💰 BAYAR SISA\n\nTUNGGAKAN: {rupiah(tunggakan)}\nSALDO KAMU: {rupiah(saldo)}\n\n"
            f"CARA BAYAR:\n1. Transfer ke DANA {DANA} / scan QRIS di bawah\n"
            f"2. Kirim foto bukti transfer di sini\n3. Ketik nominalnya\n\n"
            f"Boleh bayar SEBAGIAN — sisa tunggakan tetap tercatat.\n"
            f"Kalau transfer LEBIH dari tunggakan, kelebihannya masuk SALDO.\n"
            f"Kalau LUNAS, order baru langsung kebuka lagi.")
    if tunggakan > 0 and saldo >= tunggakan:
        teks += "\n\n💡 Saldo kamu cukup — bisa lunasi langsung pencet 💳 LUNASI DARI SALDO, tanpa transfer."
    return teks

def bayar_sisa_kb(uid):
    # v131: tombol aksi BAYAR SISA — LUNASI DARI SALDO cuma muncul kalau saldo cukup.
    rows = [["📸 KIRIM BUKTI TRANSFER"]]
    if 0 < get_tunggakan(uid) <= get_saldo(uid):
        rows.append(["💳 LUNASI DARI SALDO"])
    rows.append(["🆘 HUBUNGI ADMIN"])
    rows.append(["⬅️ KEMBALI", "🏠 MENU"])
    return rk(rows)

# ---------- BAYAR SISA v94: member lunasi tunggakan tanpa order baru ----------
async def bayar_sisa_start(update, ctx):
    uid = update.effective_user.id
    tunggakan = get_tunggakan(uid)
    if tunggakan <= 0:
        await update.message.reply_text("✅ Tidak ada tunggakan. Saldo: " + rupiah(get_saldo(uid)),
            reply_markup=menu_kb(uid=uid))
        return MENU
    # v131: QRIS beneran dikirim (dulu teksnya bilang "scan QRIS di bawah" tapi fotonya nggak ada).
    try:
        with open(QRIS_FILE, "rb") as f:
            await update.message.reply_photo(photo=f, caption=f"Scan QRIS ini atau transfer ke DANA {DANA} untuk bayar sisa.")
    except FileNotFoundError:
        pass
    await update.message.reply_text(teks_bayar_sisa(uid), reply_markup=bayar_sisa_kb(uid))
    return BAYARSISA

async def bayar_sisa_foto(update, ctx):
    fid, fuid = foto_bukti_file(update.message)
    ctx.user_data["pending_bukti_sisa"] = fid
    ctx.user_data["pending_bukti_sisa_fuid"] = fuid
    cap = (update.message.caption or "").strip()
    digits = re.sub(r"\D", "", cap)
    if digits and int(digits) >= 1000:
        # v131: nominal ikut di caption foto -> langsung proses, kayak bukti top up.
        return await proses_bukti_sisa(update, ctx, int(digits))
    await update.message.reply_text("Foto bukti diterima. Sekarang KETIK NOMINAL transfernya (angka saja, contoh: 60000).",
        reply_markup=bayar_sisa_kb(update.effective_user.id))
    return BAYARSISA

async def bayar_sisa_msg(update, ctx):
    t = update.message.text.strip()
    u = update.effective_user
    if t in ("⬅️ KEMBALI", "🏠 MENU"):
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb(uid=update.effective_user.id))
        return MENU
    if t == "🆘 HUBUNGI ADMIN":
        return await hubungi_admin(update, ctx, "bayar tunggakan", bayar_sisa_kb(u.id), BAYARSISA,
            info=f"Tunggakan: {rupiah(get_tunggakan(u.id))} | Saldo: {rupiah(get_saldo(u.id))}", konteks="BAYAR SISA")
    if t == "📸 KIRIM BUKTI TRANSFER":
        await update.message.reply_text(
            f"SILAHKAN KIRIM FOTO BUKTI TRANSFER DI SINI.\nHanya terima transfer ke DANA {DANA} / QRIS DSE.",
            reply_markup=bayar_sisa_kb(u.id))
        return BAYARSISA
    if t == "💳 LUNASI DARI SALDO":
        tunggakan = get_tunggakan(u.id)
        saldo = get_saldo(u.id)
        if tunggakan <= 0 or saldo < tunggakan:
            await update.message.reply_text(teks_bayar_sisa(u.id), reply_markup=bayar_sisa_kb(u.id))
            return BAYARSISA
        await update.message.reply_text(
            f"💳 LUNASI DARI SALDO?\n\nTunggakan: {rupiah(tunggakan)}\nSaldo kamu: {rupiah(saldo)}\n"
            f"Sisa saldo setelah lunas: {rupiah(saldo - tunggakan)}\n\nPencet ✅ YA, LUNASI DARI SALDO kalau setuju.",
            reply_markup=rk([["✅ YA, LUNASI DARI SALDO"], ["❌ BATAL"], ["⬅️ KEMBALI", "🏠 MENU"]]))
        return BAYARSISA
    if t == "✅ YA, LUNASI DARI SALDO":
        tunggakan = get_tunggakan(u.id)
        saldo = get_saldo(u.id)
        if tunggakan <= 0:
            await update.message.reply_text("✅ Sudah tidak ada tunggakan.", reply_markup=menu_kb(uid=u.id))
            return MENU
        if saldo < tunggakan:
            await update.message.reply_text(
                f"⛔ Saldo tidak cukup lagi (saldo {rupiah(saldo)}, tunggakan {rupiah(tunggakan)}).\n\n" + teks_bayar_sisa(u.id),
                reply_markup=bayar_sisa_kb(u.id))
            return BAYARSISA
        add_saldo(u.id, -tunggakan)
        dibayar, sisa, kelebihan = bayar_tunggakan(u.id, tunggakan)
        await update.message.reply_text(
            f"🎉 TUNGGAKAN LUNAS!\nDibayar dari saldo: {rupiah(dibayar)}\nSisa saldo: {rupiah(get_saldo(u.id))}\n"
            f"Sekarang kamu bisa REGISTRASI lagi.",
            reply_markup=menu_kb(uid=u.id))
        for adm in semua_admin():
            try:
                await ctx.bot.send_message(
                    adm,
                    f"ℹ️ Member {u.full_name} (@{u.username or '-'}) | ID: {u.id} lunasi tunggakan {rupiah(dibayar)} DARI SALDO. "
                    f"Sisa saldo: {rupiah(get_saldo(u.id))}")
            except Exception:
                pass
        return MENU
    if t == "❌ BATAL":
        await update.message.reply_text(teks_bayar_sisa(u.id), reply_markup=bayar_sisa_kb(u.id))
        return BAYARSISA
    digits = re.sub(r"\D", "", t)
    if not digits:
        await update.message.reply_text("Ketik nominal angka saja, contoh: 60000.", reply_markup=bayar_sisa_kb(u.id))
        return BAYARSISA
    return await proses_bukti_sisa(update, ctx, int(digits))

async def proses_bukti_sisa(update, ctx, nominal):
    # v131: inti BAYAR SISA — dipakai foto + caption, ketik nominal, & foto tanpa caption.
    u = update.effective_user
    if nominal <= 0:
        await update.message.reply_text("Nominal harus lebih dari 0. Ketik nominal transfernya (angka saja, contoh: 60000).",
            reply_markup=bayar_sisa_kb(u.id))
        return BAYARSISA
    file_id = ctx.user_data.get("pending_bukti_sisa")
    if not file_id:
        await update.message.reply_text("Kirim foto bukti transfernya dulu.", reply_markup=bayar_sisa_kb(u.id))
        return BAYARSISA
    # v105: foto struk yang sama persis sudah pernah dipakai -> tolak di sini.
    h = bukti_hash(ctx.user_data.get("pending_bukti_sisa_fuid"))
    if bukti_sudah_dipakai(h):
        await update.message.reply_text(
            "⛔ BUKTI INI SUDAH PERNAH DIPAKAI.\nFoto struk yang sama tidak bisa dipakai dua kali.\nKirim bukti transfer yang baru.",
            reply_markup=bayar_sisa_kb(u.id))
        ctx.user_data.pop("pending_bukti_sisa", None)
        ctx.user_data.pop("pending_bukti_sisa_fuid", None)
        return BAYARSISA
    tunggakan = get_tunggakan(u.id)
    suf = f"_{h}" if h else ""
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ BENAR", callback_data=f"bukti_sisa_benar_{u.id}_{nominal}{suf}"),
        InlineKeyboardButton("❌ SALAH", callback_data=f"bukti_sisa_salah_{u.id}_{nominal}{suf}"),
    ]])
    try:
        await ctx.bot.send_photo(ADMIN_ID, file_id,
            caption=f"BUKTI BAYAR SISA / TUNGGAKAN\nDari: {u.full_name} (@{u.username}) | ID: {u.id}\n"
                    f"Tunggakan: {rupiah(tunggakan)}\nNominal transfer: {rupiah(nominal)}\n"
                    f"Sisa tunggakan kalau BENAR: {rupiah(max(tunggakan - nominal, 0))}\n\n"
                    f"ID bukti: {h or '-'}\n"
            f"CEK DULU: penerima harus DANA {DANA} / QRIS DSE.\n"
            f"⚠️ Cek juga RRN + tanggal di struk.",
            reply_markup=kb)
    except Exception as e:
        logging.warning("forward bukti sisa: %s", e)
    dibayar = min(nominal, tunggakan)
    sisa = tunggakan - dibayar
    kelebihan = nominal - dibayar
    teks = (f"Bukti bayar sisa diteruskan ke admin untuk dicek.\n"
            f"Kalau BENAR: tunggakan berkurang {rupiah(dibayar)}.")
    teks += f"\nSisa tunggakan: {rupiah(sisa)}." if sisa else "\n🎉 TUNGGAKAN LUNAS — order baru langsung kebuka lagi."
    if kelebihan:
        teks += f"\nKelebihan {rupiah(kelebihan)} masuk saldo."
    await update.message.reply_text(teks, reply_markup=menu_kb(uid=u.id))
    ctx.user_data.pop("pending_bukti_sisa", None)
    ctx.user_data.pop("pending_bukti_sisa_fuid", None)
    return MENU

async def bukti_sisa_cb(update, ctx):
    q = update.callback_query
    u = update.effective_user
    if not is_admin(u.id):
        await q.answer("Hanya admin yang bisa konfirmasi.", show_alert=True)
        return
    m = re.fullmatch(r"bukti_sisa_(benar|salah)_(\d+)_(\d+)(?:_([0-9a-f]{12}))?", q.data or "")
    if not m:
        await q.answer("Data tidak valid.")
        return
    aksi, uid, nominal = m.group(1), int(m.group(2)), int(m.group(3))
    h = m.group(4) or ""
    # v106: sama seperti bukti_cb — cegatan (uid, nominal) cuma buat tombol lama tanpa hash.
    if not h:
        key = f"sisa_{uid}_{nominal}"
        done = ctx.bot_data.setdefault("bukti_done", set())
        if key in done:
            await q.answer("Sudah diproses.")
            return
        done.add(key)
    if aksi == "benar":
        # v105: re-cek sidik jari bukti.
        if bukti_sudah_dipakai(h):
            try:
                await q.edit_message_caption(
                    caption=f"❌ BUKTI BAYAR SISA DITOLAK — SUDAH PERNAH DIPAKAI\nID: {uid}\nNominal: {rupiah(nominal)}\nFoto struk ini sudah pernah dipakai sebelumnya.")
            except Exception:
                pass
            await q.answer("Bukti sudah pernah dipakai.")
            return
        catat_bukti_dipakai(uid, nominal, h, "sisa")
        dibayar, sisa, kelebihan = bayar_tunggakan(uid, nominal)
        try:
            await q.edit_message_caption(
                caption=f"✅ BUKTI BAYAR SISA DITERIMA\nID: {uid}\nDibayar: {rupiah(dibayar)}\nSisa tunggakan: {rupiah(sisa)}"
                        + (f"\nKelebihan masuk saldo: {rupiah(kelebihan)}" if kelebihan else ""))
        except Exception:
            pass
        try:
            teks = f"✅ BAYAR SISA DITERIMA. Tunggakan berkurang {rupiah(dibayar)}."
            teks += f"\nSisa tunggakan: {rupiah(sisa)}." if sisa else "\n🎉 TUNGGAKAN LUNAS! Sekarang kamu bisa REGISTRASI lagi."
            if kelebihan:
                teks += f"\nKelebihan {rupiah(kelebihan)} masuk saldo."
            await ctx.bot.send_message(uid, teks)
        except Exception:
            pass
        await q.answer("Tunggakan dikurangi.")
    else:
        try:
            await q.edit_message_caption(caption=f"❌ BUKTI BAYAR SISA DITOLAK\nID: {uid}\nNominal: {rupiah(nominal)}")
        except Exception:
            pass
        try:
            await ctx.bot.send_message(uid, f"❌ Bukti bayar sisa {rupiah(nominal)} DITOLAK admin. Cek lagi transfernya lalu kirim bukti yang benar.")
        except Exception:
            pass
        await q.answer("Bukti ditolak.")

async def sisa_cmd(update, ctx):
    uid = update.effective_user.id
    tunggakan = get_tunggakan(uid)
    if tunggakan <= 0:
        await update.message.reply_text(f"✅ Tidak ada tunggakan.\nSaldo: {rupiah(get_saldo(uid))}")
        return
    await update.message.reply_text(
        teks_bayar_sisa(uid) + "\n\nOrder baru dikunci sampai tunggakan lunas.",
        reply_markup=rk([["💰 BAYAR SISA"], ["⬅️ KEMBALI", "🏠 MENU"]]))

# ---------- AUTO-DETECT v83: tempel list langsung jadi order ----------
async def auto_list_flow(update, ctx, text):
    lines = [l.strip() for l in (text or "").strip().splitlines() if l.strip()]
    grouped, bad = {}, []
    for l in lines:
        m = re.fullmatch(r"(08\d{8,11})\s+(\d{4})", l)
        p = provider_dari_nomor(m.group(1)) if m else None
        if not m or not p:
            bad.append(l)
            continue
        grouped.setdefault(p, []).append(l)
    if not grouped:
        await update.message.reply_text(
            "🤖 List tidak terbaca. Format: NOMOR SPASI 4 ICCID TERAKHIR, satu nomor per baris.\nContoh:\n0857******* 6479",
            reply_markup=menu_kb(uid=update.effective_user.id))
        return MENU
    items, auto_lists = [], {}
    for p, lst in grouped.items():
        total, _ = total_harga(p, len(lst))
        items.append({"provider": p, "pcs": len(lst), "total": total})
        auto_lists[p] = lst
    ctx.user_data["items"] = items
    ctx.user_data["auto_lists"] = auto_lists
    ctx.user_data["total"] = sum(i["total"] for i in items)
    ctx.user_data["list_index"] = 0  # v111: order baru -> index dari order lama jangan kebawa
    save_draft(update.effective_user.id, ctx)
    uid = update.effective_user.id
    teks = L(uid, "🤖 LIST TERDETEKSI OTOMATIS:\n", "🤖 LIST AUTO-DETECTED:\n") + "\n".join(
        f"{i['provider']} {i['pcs']} PCS = {rupiah(i['total'])}" for i in items)
    teks += f"\nTOTAL: {rupiah(ctx.user_data['total'])}\nSALDO ANDA: {rupiah(get_saldo(uid))}"
    if bad:
        teks += "\n\n⚠️ Baris ini tidak terbaca (dilewati):\n" + "\n".join(bad)
    teks += "\n\nLanjutkan order ini?"
    await update.message.reply_text(teks, reply_markup=auto_kb())
    return AUTOLIST

async def auto_list_msg(update, ctx):
    t = update.message.text.strip()
    if t == "🆘 HUBUNGI ADMIN":
        return await hubungi_admin(update, ctx, "LANGKAH 4 — kirim list (tempel langsung)", auto_kb(), AUTOLIST)
    if t in ("⬅️ KEMBALI", "🏠 MENU", "❌ BATAL"):
        if t == "❌ BATAL":
            clear_draft(update.effective_user.id)
        ctx.user_data.pop("items", None)
        ctx.user_data.pop("auto_lists", None)
        ctx.user_data["total"] = 0
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb(uid=update.effective_user.id))
        return MENU
    if t == "✅ YA, LANJUTKAN":
        total = ctx.user_data.get("total", 0)
        await update.message.reply_text(
            f"REGISTRASI — LANGKAH 3 dari 4\nRINCIAN ORDER:\n{rincian_items(ctx)}\nTOTAL: {rupiah(total)}\nSALDO ANDA: {rupiah(get_saldo(update.effective_user.id))}\n\nSilahkan cek pembayaran:",
            reply_markup=cek_kb())
        return CEK
    if is_list_text(t):
        return await auto_list_flow(update, ctx, t)
    await update.message.reply_text("Pencet ✅ YA, LANJUTKAN untuk lanjut, atau tempel ulang list yang benar.",
                                    reply_markup=auto_kb())
    return AUTOLIST

async def menu_photo(update, ctx):
    # Foto di menu = bukti top up (kalau ada order / items), kalau tidak ada -> arahkan REGISTRASI.
    if ctx.user_data.get("items") or load_draft(update.effective_user.id):
        return await bukti_photo(update, ctx)
    await update.message.reply_text(
        "🤖 Foto diterima. Untuk top up, REGISTRASI dulu supaya bot tau nominal yang harus dibayar.",
        reply_markup=menu_kb(uid=update.effective_user.id))
    return MENU

async def menu_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if is_blokir(update.effective_user.id):
        await update.message.reply_text(
            "⛔ Akun kamu diblokir admin. Hubungi admin untuk buka blokir.")
        return MENU
    # --- v124: pilihan gagal ---
    pl0 = load_pilihan_gagal().get(str(update.effective_user.id))
    if pl0 and pl0.get("mode") in ("sebagian", "perbaiki"):
        if t == "❌ BATAL":
            pl0.pop("mode", None)
            set_pilihan_gagal(update.effective_user.id, pl0)
            await kirim_pesan_pilihan(ctx, update.effective_user.id, pl0)
            await update.message.reply_text("Kembali ke pilihan.",
                                            reply_markup=menu_kb(uid=update.effective_user.id))
            return MENU
        if is_list_text(t):
            if pl0.get("mode") == "perbaiki":
                return await proses_pilihan_perbaiki(update, ctx, update.effective_user.id, pl0,
                                                     bersihkan_tempel_manual(t))
            return await proses_pilihan_sebagian(update, ctx, update.effective_user.id, pl0,
                                                 bersihkan_tempel_manual(t))
    if pl0:
        umur = time.time() - pl0.get("ts", 0)
        if umur > 86400:
            await auto_refund_kedaluwarsa(ctx, update.effective_user.id, pl0)
            return MENU
        if umur > 7200 and time.time() - pl0.get("ingatkan", 0) > 7200:
            pl0["ingatkan"] = time.time()
            set_pilihan_gagal(update.effective_user.id, pl0)
            await kirim_pesan_pilihan(ctx, update.effective_user.id, pl0)
            await update.message.reply_text(
                "⏰ Pengingat: hasil order kamu belum dipilih. "
                "Pilih kirim ulang / sebagian / kembalikan saldo di atas.",
                reply_markup=menu_kb(uid=update.effective_user.id))
            return MENU
    # --- v92: list langsung tanpa REGISTRASI = DITOLAK ---
    if is_list_text(t):
        return await tolak_list_langsung(update, ctx)
    # --- AUTO-DETECT: ketik nama provider / kata menu tanpa pencet tombol ---
    kata = re.sub(r"[^A-Z0-9 ]", " ", t.upper()).strip()
    kata = re.sub(r"\s+", " ", kata)
    alias = {"HARGA": "💰 CEK HARGA", "CEK HARGA": "💰 CEK HARGA", "SALDO": "💳 SALDO SAYA",
             "SALDO SAYA": "💳 SALDO SAYA", "PROMO": "🎁 PROMO", "JAM KERJA": "🕐 JAM KERJA",
             "JAM": "🕐 JAM KERJA", "CARA LIST": "📋 CARA LIST", "LIST": "📋 CARA LIST",
             "BANTUAN": "🆘 BANTUAN", "HELP": "🆘 BANTUAN", "REGISTRASI": "📝 REGISTRASI",
             "MENU": "📂 MENU LENGKAP", "MENU LENGKAP": "📂 MENU LENGKAP",
             "HUBUNGI ADMIN": "🆘 HUBUNGI ADMIN",
             "DAFTAR": "📝 REGISTRASI", "KIRIM ULANG": "🔁 KIRIM ULANG", "BAYAR SISA": "💰 BAYAR SISA"}
    if kata in alias:
        t = alias[kata]
    # v123: hasil order masih menunggu pilihan member -> order baru ditahan sampai pilih.
    if t in ("📝 REGISTRASI", "🔁 KIRIM ULANG"):
        pl = load_pilihan_gagal().get(str(update.effective_user.id))
        if pl:
            await kirim_pesan_pilihan(ctx, update.effective_user.id, pl)
            await update.message.reply_text(
                "Pilih dulu hasil order sebelumnya (kirim ulang / kembalikan saldo), baru buka order baru.",
                reply_markup=menu_kb(uid=update.effective_user.id))
            return MENU
    if t == "🆘 HUBUNGI ADMIN":
        return await hubungi_admin(update, ctx, "MENU UTAMA", menu_kb(uid=update.effective_user.id), MENU)
    if t == "📂 MENU LENGKAP":
        await menu_cmd(update, ctx)
        return MENU
    if t == "🏆 LEADERBOARD":
        await update.message.reply_text(leaderboard_text(), reply_markup=back_kb())
        return MENU
    if t == "🌐 BAHASA":
        lang = get_lang(update.effective_user.id)
        await update.message.reply_text(
            f"Bahasa bot sekarang: {'Indonesia' if lang == 'id' else 'English'}.\nKetik /lang id (Indonesia) atau /lang en (English).",
            reply_markup=back_kb())
        return MENU
    if t == "▶️ LANJUTKAN ORDER":
        uid = update.effective_user.id
        draft = load_draft(uid)
        if not draft or not draft.get("items"):
            await update.message.reply_text("Tidak ada order tertunda.", reply_markup=menu_kb(uid=update.effective_user.id))
            return MENU
        ctx.user_data["items"] = draft["items"]
        ctx.user_data["auto_lists"] = draft.get("auto_lists")
        # Hitung ulang total dari harga terbaru (admin bisa saja ubah harga saat draft jalan).
        for it in ctx.user_data["items"]:
            total_baru, _ = total_harga(it["provider"], it["pcs"], update.effective_user.id)
            it["total"] = total_baru
        ctx.user_data["total"] = sum(i["total"] for i in ctx.user_data["items"])
        ctx.user_data["terpotong"] = draft.get("terpotong", False)
        ctx.user_data["list_index"] = draft.get("list_index", 0)
        save_draft(uid, ctx)
        if draft.get("terpotong"):
            await update.message.reply_text(
                L(uid, "🤖 MELANJUTKAN ORDER TERTUNDA:\n", "🤖 RESUMING PENDING ORDER:\n")
                + f"{rincian_items(ctx)}\nTOTAL: {rupiah(ctx.user_data['total'])}\n\nSilahkan kirim list-nya. Kirim pesan apa saja untuk kirim list yang sudah ditempel, atau tempel ulang list yang benar.",
                reply_markup=back_kb())
            return KIRIM
        await update.message.reply_text(
            L(uid, "🤖 MELANJUTKAN ORDER TERTUNDA:\n", "🤖 RESUMING PENDING ORDER:\n") + f"{rincian_items(ctx)}\nTOTAL: {rupiah(ctx.user_data['total'])}\nSALDO ANDA: {rupiah(get_saldo(uid))}\n\nSilahkan cek pembayaran:",
            reply_markup=cek_kb())
        return CEK
    prov = normal_provider(kata)
    if prov and is_tutup():
        await update.message.reply_text(tutup_text(update.effective_user.id), reply_markup=menu_kb(uid=update.effective_user.id))
        return MENU
    if prov:
        ctx.user_data["provider"] = prov
        _, h = total_harga(prov, 1, update.effective_user.id)
        await update.message.reply_text(
            f"🤖 PROVIDER TERDETEKSI: {prov}\nHARGA: {rupiah(h)} / PCS\n50 PCS KE ATAS: POTONGAN 500 / PCS\n\nBERAPA PCS YANG MAU DIDAFTARKAN?\nKetik angka saja, contoh: 10",
            reply_markup=back_kb())
        return PCS
    if t == "⬅️ KEMBALI" or t == "/start":
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb(uid=update.effective_user.id))
        return MENU
    if t == "📝 REGISTRASI":
        tunggakan = get_tunggakan(update.effective_user.id)
        if tunggakan > 0:
            await update.message.reply_text(
                f"⛔ ORDER BARU DIKUNCI\n\nKamu masih punya tunggakan {rupiah(tunggakan)} dari order sebelumnya.\n"
                "Lunasi dulu lewat tombol 💰 BAYAR SISA di bawah, baru bisa REGISTRASI lagi.",
                reply_markup=rk([["💰 BAYAR SISA"], ["⬅️ KEMBALI", "🏠 MENU"]]))
            return MENU
        if is_tutup():
            await update.message.reply_text(tutup_text(update.effective_user.id), reply_markup=menu_kb(uid=update.effective_user.id))
            return MENU
        # v130: member BARU pertama kali REGISTRASI -> kabari admin, biar bisa dipantau kalau nyangkut.
        try:
            _uid_s = str(update.effective_user.id)
            if _uid_s not in load_riwayat() and not get_orders(update.effective_user.id) \
                    and _uid_s not in load_json_file(MEMBER_BARU_FILE, []):
                _u = update.effective_user
                for _adm in semua_admin():
                    try:
                        await ctx.bot.send_message(
                            _adm,
                            f"👋 MEMBER BARU MULAI REGISTRASI\nDari: {_u.full_name} (@{_u.username or '-'}) | ID: {_u.id}\n"
                            f"Baru pertama kali order. Pantau kalau nyangkut di tengah jalan.")
                    except Exception:
                        pass
                _mb = load_json_file(MEMBER_BARU_FILE, [])
                _mb.append(_uid_s)
                save_json_file(MEMBER_BARU_FILE, _mb)
        except Exception:
            pass
        clear_draft(update.effective_user.id)
        ctx.user_data["items"] = []
        ctx.user_data["total"] = 0
        ctx.user_data["list_index"] = 0  # v111: order baru -> index dari order lama jangan kebawa
        ctx.user_data.pop("provider", None)
        ctx.user_data.pop("pcs", None)
        await update.message.reply_text(teks_pilih_provider(), reply_markup=provider_kb())
        return PROVIDER
    if t == "💰 BAYAR SISA":
        return await bayar_sisa_start(update, ctx)
    if t == "💰 CEK HARGA":
        # v128: tombol PROMO dilebur ke sini, member lihat harga + promo sekali pencet.
        await update.message.reply_text(harga_text() + "\n\n" + promo_text(), reply_markup=back_kb())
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
            "Urutan (4 langkah): 1 pilih provider → 2 ketik PCS → 3 cek pembayaran / top up → 4 kirim list.",
            reply_markup=back_kb())
        return MENU
    if t == "🆘 BANTUAN":
        await update.message.reply_text(
            "BANTUAN:\nAda kendala order / saldo / list? Di tengah REGISTRASI, pencet tombol 🆘 HUBUNGI ADMIN — pesanmu langsung diteruskan ke admin.\n\n"
            "JAM KERJA:\n08:00 - 00:00 WIB\n\n"
            "Ketik BAHASA untuk ganti bahasa, ketik KIRIM ULANG untuk kirim ulang nomor gagal.\n\n"
            "Atau ketik /start untuk ulang dari menu utama.",
            reply_markup=back_kb())
        return MENU
    if t == "🔁 KIRIM ULANG":
        return await ulang_start(update, ctx)
    if t == "💳 SALDO SAYA":
        await update.message.reply_text(f"SALDO ANDA: {rupiah(get_saldo(update.effective_user.id))}\n\nTop up ke DANA {DANA} atau scan QRIS, lalu kirim bukti ke admin.", reply_markup=back_kb())
        return MENU
    await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb(uid=update.effective_user.id))
    return MENU

async def provider_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if is_list_text(t):
        return await tolak_list_langsung(update, ctx)
    if t in ("⬅️ KEMBALI", "🏠 MENU"):
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb(uid=update.effective_user.id))
        return MENU
    chosen = {i["provider"] for i in ctx.user_data.get("items", [])}
    if t == "🆘 HUBUNGI ADMIN":
        return await hubungi_admin(update, ctx, "LANGKAH 1 — pilih provider", provider_kb(exclude=chosen), PROVIDER)
    provider = provider_dari_tombol(t)
    if not provider:
        await update.message.reply_text(teks_pilih_provider(), reply_markup=provider_kb(exclude=chosen))
        return PROVIDER
    if provider in chosen:
        await update.message.reply_text(
            f"PROVIDER {provider} SUDAH DIPILIH.\nPilih provider lain, atau ubah PCS-nya di langkah sebelumnya.",
            reply_markup=provider_kb(exclude=chosen))
        return PROVIDER
    ctx.user_data["provider"] = provider
    _, h = total_harga(provider, 1, update.effective_user.id)
    await update.message.reply_text(
        f"REGISTRASI — LANGKAH 2 dari 4\nPROVIDER: {provider}\nHARGA: {rupiah(h)} / PCS\n50 PCS KE ATAS: POTONGAN 500 / PCS\n\nBERAPA PCS YANG MAU DIDAFTARKAN?\nKetik angka saja, contoh: 10",
        reply_markup=hubungi_kb())
    return PCS

async def pcs_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    txt = update.message.text.strip()
    if txt == "🆘 HUBUNGI ADMIN":
        return await hubungi_admin(update, ctx, "LANGKAH 2 — ketik PCS", hubungi_kb(), PCS)
    if is_list_text(txt):
        return await tolak_list_langsung(update, ctx)
    if txt in ("⬅️ KEMBALI", "🏠 MENU"):
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb(uid=update.effective_user.id))
        return MENU
    if not txt.isdigit() or int(txt) <= 0:
        await update.message.reply_text("Ketik angka PCS saja, contoh: 10")
        return PCS
    pcs = int(txt)
    lim = limit_untuk(update.effective_user.id)
    if lim and pcs > lim:
        await update.message.reply_text(
            f"⛔ Limit order kamu {lim} PCS per order. Ketik PCS {lim} ke bawah, atau hubungi admin.")
        return PCS
    ctx.user_data["pcs"] = pcs
    provider = ctx.user_data["provider"]
    total, h = total_harga(provider, pcs, update.effective_user.id)
    ctx.user_data["total"] = total
    _pr = load_promo()
    promo = (f"\nPROMO AKTIF: POTONGAN {rupiah(_pr['potongan'])} / PCS"
             if pcs >= _pr["min_pcs"] and _pr["potongan"] > 0 else "")
    items = ctx.user_data.setdefault("items", [])
    items.append({"provider": provider, "pcs": pcs, "total": total})
    ctx.user_data["total"] = sum(i["total"] for i in items)
    save_draft(update.effective_user.id, ctx)
    await update.message.reply_text(
        f"REGISTRASI — LANGKAH 2 SELESAI ✅\nDitambahkan: {provider} {pcs} PCS = {rupiah(total)}{promo}\n\nMau tambah provider lain? (OPSIONAL)\nKalau tidak, pencet ➡️ LANJUT BAYAR.",
        reply_markup=tambah_kb())
    return TAMBAH

async def tambah_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if t == "🆘 HUBUNGI ADMIN":
        return await hubungi_admin(update, ctx, "LANGKAH 2 — tambah provider", tambah_kb(), TAMBAH)
    if is_list_text(t):
        return await tolak_list_langsung(update, ctx)
    if t in ("⬅️ KEMBALI", "🏠 MENU"):
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb(uid=update.effective_user.id))
        return MENU
    items = ctx.user_data.get("items", [])
    if t == "✏️ UBAH PCS":
        if not items:
            await update.message.reply_text(teks_pilih_provider(), reply_markup=provider_kb())
            return PROVIDER
        last = items[-1]
        await update.message.reply_text(
            f"UBAH PCS: {last['provider']} (sekarang {last['pcs']} PCS)\n\nKetik PCS baru, contoh: 10",
            reply_markup=hubungi_kb())
        return UBAHPCS
    if t == "🗑️ HAPUS ITEM":
        if items:
            hapus = items.pop()
            ctx.user_data["total"] = sum(i["total"] for i in items)
            save_draft(update.effective_user.id, ctx)
        if not items:
            await update.message.reply_text("Item dihapus. Order kosong, pilih provider lagi:",
                                            reply_markup=provider_kb())
            return PROVIDER
        await update.message.reply_text(
            f"Item {hapus['provider']} {hapus['pcs']} PCS dihapus.\n\nSISA ORDER:\n{rincian_items(ctx)}\nTOTAL: {rupiah(ctx.user_data['total'])}\n\nMau tambah provider lain?",
            reply_markup=tambah_kb())
        return TAMBAH
    if t == "➕ TAMBAH PROVIDER":
        chosen = {i["provider"] for i in items}
        await update.message.reply_text("SILAHKAN PILIH PROVIDER KE-2:\n" + teks_harga_provider(), reply_markup=provider_kb(exclude=chosen))
        return PROVIDER
    if t == "➡️ LANJUT BAYAR":
        total = ctx.user_data.get("total", 0)
        await update.message.reply_text(
            f"REGISTRASI — LANGKAH 3 dari 4\nRINCIAN ORDER:\n{rincian_items(ctx)}\nTOTAL: {rupiah(total)}\nSALDO ANDA: {rupiah(get_saldo(update.effective_user.id))}\n\nSilahkan cek pembayaran:",
            reply_markup=cek_kb())
        return CEK
    await update.message.reply_text("Mau tambah provider lain?", reply_markup=tambah_kb())
    return TAMBAH

async def ubah_pcs_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    txt = update.message.text.strip()
    if txt == "🆘 HUBUNGI ADMIN":
        return await hubungi_admin(update, ctx, "LANGKAH 2 — ubah PCS", hubungi_kb(), UBAHPCS)
    if txt in ("⬅️ KEMBALI", "🏠 MENU"):
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb(uid=update.effective_user.id))
        return MENU
    items = ctx.user_data.get("items", [])
    if not items:
        await update.message.reply_text(teks_pilih_provider(), reply_markup=provider_kb())
        return PROVIDER
    if not txt.isdigit() or int(txt) <= 0:
        await update.message.reply_text("Ketik angka PCS saja, contoh: 10")
        return UBAHPCS
    pcs = int(txt)
    last = items[-1]
    total, _ = total_harga(last["provider"], pcs, update.effective_user.id)
    last["pcs"] = pcs
    last["total"] = total
    ctx.user_data["total"] = sum(i["total"] for i in items)
    save_draft(update.effective_user.id, ctx)
    promo = "\nPROMO AKTIF: POTONGAN 500 / PCS" if pcs >= 50 else ""
    await update.message.reply_text(
        f"PCS diubah: {last['provider']} {pcs} PCS = {rupiah(total)}{promo}\n\nMau tambah provider lain? (OPSIONAL)\nKalau tidak, pencet ➡️ LANJUT BAYAR.",
        reply_markup=tambah_kb())
    return TAMBAH

async def cek_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if t == "🆘 HUBUNGI ADMIN":
        return await hubungi_admin(update, ctx, "LANGKAH 3 — cek pembayaran", cek_kb(), CEK)
    if t in ("⬅️ KEMBALI", "🏠 MENU"):
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb(uid=update.effective_user.id))
        return MENU
    if t != "🧾 CEK PEMBAYARAN":
        await update.message.reply_text("Silahkan tekan tombol di bawah:", reply_markup=cek_kb())
        return CEK
    total = ctx.user_data.get("total", 0)
    saldo = get_saldo(update.effective_user.id)
    # v95: nilai DP LANGSUNG di layar CEK — jangan suruh top up kalau DP sudah cukup.
    if saldo >= total:
        await update.message.reply_text(
            f"REGISTRASI — LANGKAH 3 dari 4\nCEK PEMBAYARAN:\n{rincian_items(ctx)}\nTOTAL: {rupiah(total)}\nSALDO ANDA: {rupiah(saldo)}\n\n"
            "✅ SALDO CUKUP (LUNAS). Boleh kirim list sekarang.",
            reply_markup=kirim_kb())
    elif saldo >= dp_minimal(total):
        await update.message.reply_text(
            f"REGISTRASI — LANGKAH 3 dari 4\nCEK PEMBAYARAN:\n{rincian_items(ctx)}\nTOTAL: {rupiah(total)}\nSALDO ANDA: {rupiah(saldo)}\n"
            f"SISA BAYAR: {rupiah(total - saldo)}\n\n"
            f"✅ DP TERPENUHI ({dp_persen()}% = {rupiah(dp_minimal(total))}). Boleh kirim list sekarang.\n"
            f"⚠️ SISA BAYAR {rupiah(total - saldo)} — lunasi ke admin.",
            reply_markup=kirim_kb())
    else:
        await update.message.reply_text(
            f"REGISTRASI — LANGKAH 3 dari 4\nCEK PEMBAYARAN:\n{rincian_items(ctx)}\nTOTAL: {rupiah(total)}\nSALDO ANDA: {rupiah(saldo)}\n"
            f"KURANG: {rupiah(total - saldo)}\n\n"
            f"⚠️ DP BELUM CUKUP. Minimal DP {dp_persen()}% = {rupiah(dp_minimal(total))}.\nTop up dulu:",
            reply_markup=topup_kb())
    return TOPUP

# ---------- TOP UP SALDO ----------
async def topup_screen(msg, uid, ctx):
    total = ctx.user_data.get("total", 0)
    saldo = get_saldo(uid)
    kurang = total - saldo
    if saldo >= total:
        text = (f"REGISTRASI — LANGKAH 3 dari 4\nTOP UP SALDO:\n{rincian_items(ctx)}\nTOTAL: {rupiah(total)}\n"
                f"SALDO ANDA: {rupiah(saldo)}\n\n✅ SALDO CUKUP, silahkan kirim list (saldo terpotong saat /sukses):")
        kb = kirim_kb()
    elif saldo >= dp_minimal(total):
        # v93: bayar DP minimal 40% saja sudah boleh kirim list. Sisanya dilunasi ke admin.
        text = (f"REGISTRASI — LANGKAH 3 dari 4\nTOP UP SALDO:\n{rincian_items(ctx)}\nTOTAL: {rupiah(total)}\n"
                f"SALDO ANDA: {rupiah(saldo)}\nSISA BAYAR: {rupiah(kurang)}\n\n"
                f"✅ DP TERPENUHI ({dp_persen()}%). Boleh kirim list sekarang.\n"
                f"⚠️ SISA BAYAR {rupiah(kurang)} — lunasi ke admin.")
        kb = kirim_kb()
    else:
        text = (f"REGISTRASI — LANGKAH 3 dari 4\nTOP UP SALDO:\n{rincian_items(ctx)}\nTOTAL: {rupiah(total)}\n"
                f"SALDO ANDA: {rupiah(saldo)}\nKURANG: {rupiah(kurang)}\n\n"
                f"⚠️ SALDO KURANG {rupiah(kurang)}.\n"
                f"Boleh DP minimal {dp_persen()}% = {rupiah(dp_minimal(kurang))}, sisanya dilunasi ke admin.\n\n"
                f"Top up ke DANA {DANA} atau scan QRIS di bawah.\nLalu kirim bukti transfer di sini.")
        kb = bukti_kb()
    await msg.reply_text(text, reply_markup=kb)

async def topup_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    uid = update.effective_user.id
    if t == "🆘 HUBUNGI ADMIN":
        return await hubungi_admin(update, ctx, "LANGKAH 3 — top up", bukti_kb(), TOPUP)
    if t in ("⬅️ KEMBALI", "🏠 MENU"):
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb(uid=update.effective_user.id))
        return MENU
    if t == "📸 KIRIM BUKTI TOP UP":
        await update.message.reply_text("SILAHKAN KIRIM FOTO BUKTI TRANSFER TOP UP DI SINI.\nHanya terima transfer ke DANA {DANA} / QRIS DSE. Bukti transfer ke rekening / barcode lain akan DITOLAK.\nAdmin akan cek dan menambah saldo Anda.",
            reply_markup=back_kb())
        return TOPUP
    if t == "✅ KIRIM LIST":
        total = ctx.user_data.get("total", 0)
        if get_saldo(uid) < dp_minimal(total):
            await topup_screen(update.message, uid, ctx)
            return TOPUP
        if ctx.user_data.get("auto_lists"):
            ctx.user_data["terpotong"] = True
            save_draft(update.effective_user.id, ctx)
            ctx.user_data["list_index"] = 0
            return await kirim_semua_list(update, ctx)
        # Saldo TIDAK dipotong di sini — baru terpotong saat admin /sukses,
        # sesuai jumlah list yang benar-benar dikerjakan per PCS.
        ctx.user_data["terpotong"] = True
        save_draft(update.effective_user.id, ctx)
        ctx.user_data["list_index"] = 0
        first = ctx.user_data["items"][0]
        status_bayar = ("SALDO CUKUP" if get_saldo(uid) >= total
                        else f"DP TERPENUHI — SISA BAYAR {rupiah(total - get_saldo(uid))}, lunasi ke admin")
        await update.message.reply_text(
            f"REGISTRASI — LANGKAH 4 dari 4\n{status_bayar}: {rupiah(get_saldo(uid))}\nPerkiraan total: {rupiah(total)}\nSaldo akan terpotong saat pengerjaan sukses.\n\nSILAHKAN KIRIM LIST {first['provider']} ({first['pcs']} nomor)\n\nFORMAT:\nNOMOR SPASI 4 ICCID TERAKHIR\nContoh:\n0857******* 6479\n\nSatu nomor per baris.",
            reply_markup=hubungi_kb())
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
            save_draft(update.effective_user.id, ctx)
            ctx.user_data["list_index"] = 0
            return await list_msg(update, ctx)
        if ok:
            await update.message.reply_text("Ada nomor yang formatnya salah. Perbaiki dulu, lalu kirim ulang list-nya.")
            return TOPUP
    await update.message.reply_text("Silahkan tekan tombol di bawah:", reply_markup=bukti_kb())
    return TOPUP

def foto_bukti_file(message):
    # Bukti bisa dikirim sebagai foto (kompres) ATAU dokumen (file asli). Balikin (file_id, file_unique_id).
    if getattr(message, "photo", None):
        p = message.photo[-1]
        return p.file_id, p.file_unique_id
    doc = getattr(message, "document", None)
    if doc is not None:
        return doc.file_id, doc.file_unique_id
    return None, None

async def bukti_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    fid, fuid = foto_bukti_file(update.message)
    ctx.user_data["pending_bukti"] = fid
    ctx.user_data["pending_bukti_fuid"] = fuid
    cap = (update.message.caption or "").strip()
    digits = re.sub(r"\D", "", cap)
    if digits and int(digits) >= 1000:
        # Nominal ikut di caption foto -> langsung cek
        return await proses_nominal_bukti(update, ctx, int(digits))
    await update.message.reply_text(
        f"Ketik NOMINAL yang kamu transfer (angka saja, contoh: {ctx.user_data.get('total', 0) - get_saldo(u.id)}).\n"
        f"Harus sama persis dengan yang harus dibayar: {rupiah(max(ctx.user_data.get('total', 0) - get_saldo(u.id), 0))}.",
        reply_markup=hubungi_kb())
    return NOMINAL

async def nominal_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if t == "🆘 HUBUNGI ADMIN":
        return await hubungi_admin(update, ctx, "LANGKAH 3 — kirim bukti top up", hubungi_kb(), NOMINAL)
    if t in ("⬅️ KEMBALI", "🏠 MENU"):
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb(uid=update.effective_user.id))
        return MENU
    digits = re.sub(r"\D", "", t)
    if not digits:
        await update.message.reply_text("Ketik nominal angka saja, contoh: 252000.")
        return NOMINAL
    return await proses_nominal_bukti(update, ctx, int(digits))

async def proses_nominal_bukti(update, ctx, nominal):
    u = update.effective_user
    kurang = ctx.user_data.get("total", 0) - get_saldo(u.id)
    dp = dp_minimal(kurang)
    if nominal < dp:
        # Di bawah DP minimal 40% -> ditolak, suruh genapin ke DP.
        await update.message.reply_text(
            f"⛔ DP KURANG.\nTransfer {rupiah(nominal)}, minimal DP {dp_persen()}% = {rupiah(dp)} dari kekurangan {rupiah(max(kurang, 0))}.\n"
            "Transfer kekurangannya ke rekening resmi, lalu kirim bukti lagi.",
            reply_markup=bukti_kb())
        ctx.user_data.pop("pending_bukti", None)
        ctx.user_data.pop("pending_bukti_fuid", None)
        return TOPUP
    status_bayar = "LUNAS ✅" if nominal >= kurang else f"DP {dp_persen()}%"
    sisa_setelah = max(kurang - nominal, 0)
    file_id = ctx.user_data.get("pending_bukti")
    if not file_id:
        await update.message.reply_text("Foto bukti tidak ditemukan. Kirim ulang foto bukti transfernya.", reply_markup=bukti_kb())
        return TOPUP
    # v105: foto struk yang sama persis sudah pernah dipakai -> tolak di sini, jangan sampai ke admin.
    h = bukti_hash(ctx.user_data.get("pending_bukti_fuid"))
    if bukti_sudah_dipakai(h):
        await update.message.reply_text(
            "⛔ BUKTI INI SUDAH PERNAH DIPAKAI.\nFoto struk yang sama tidak bisa dipakai dua kali.\nKirim bukti transfer yang baru.",
            reply_markup=bukti_kb())
        ctx.user_data.pop("pending_bukti", None)
        ctx.user_data.pop("pending_bukti_fuid", None)
        return TOPUP
    suf = f"_{h}" if h else ""
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ BENAR", callback_data=f"bukti_benar_{u.id}_{nominal}{suf}"),
        InlineKeyboardButton("❌ SALAH", callback_data=f"bukti_salah_{u.id}_{nominal}{suf}"),
    ]])
    try:
        await ctx.bot.send_photo(ADMIN_ID, file_id,
            caption=f"BUKTI TOP UP — {status_bayar}\nDari: {u.full_name} (@{u.username}) | ID: {u.id}\n"
                    f"Order:\n{rincian_items(ctx)}\n"
                    f"Nominal transfer: {rupiah(nominal)}\nKurang: {rupiah(max(kurang, 0))}\n"
                    f"Sisa bayar setelah ini: {rupiah(sisa_setelah)}\n\n"
                    f"ID bukti: {h or '-'}\n"
                    f"CEK DULU SEBELUM PENCET BENAR:\n"
                    f"Penerima harus DANA {DANA} / QRIS DSE.\n"
                    f"Kalau transfer ke rekening / barcode lain, pencet SALAH.\n"
                    f"⚠️ Cek juga RRN + tanggal di struk — struk yang sama persis ditolak otomatis.",
            reply_markup=kb)
    except Exception as e:
        logging.warning("forward bukti: %s", e)
    info_sisa = f" SISA BAYAR {rupiah(sisa_setelah)} — lunasi ke admin." if sisa_setelah else " Sudah LUNAS."
    await update.message.reply_text(f"Bukti {status_bayar} diteruskan ke admin untuk dicek.{info_sisa} Tunggu konfirmasi, lalu tekan CEK SALDO LAGI.",
        reply_markup=bukti_kb())
    return TOPUP

async def sukses_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    # Admin klik tombol di pesan ORDER BARU -> langsung terhubung ke member itu,
    # tanpa ketik /sukses + ID lagi. Member langsung dikabari admin sedang proses.
    q = update.callback_query
    u = update.effective_user
    if not is_admin(u.id):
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
    o = find_order(uid, provider)
    # v132: tombol SUKSES & GAGAL di notif order mendarat di layar detail yang sama.
    await q.edit_message_text(sk_detail_text(uid, provider), reply_markup=sk_detail_kb(uid, provider))

async def bukti_cb(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    u = update.effective_user
    if not is_admin(u.id):
        await q.answer("Hanya admin yang bisa konfirmasi.", show_alert=True)
        return
    m = re.fullmatch(r"bukti_(benar|salah)_(\d+)_(\d+)(?:_([0-9a-f]{12}))?", q.data or "")
    if not m:
        await q.answer("Data tidak valid.")
        return
    aksi, uid, nominal = m.group(1), int(m.group(2)), int(m.group(3))
    h = m.group(4) or ""
    # v106: cegatan duplikat = sidik jari foto (hash). Cegatan (uid, nominal) di memori bikin
    # bukti SAH nominal sama ke-block "Sudah diproses" (screenshot) — cuma dipakai tombol lama tanpa hash.
    if not h:
        key = f"{uid}_{nominal}"
        done = ctx.bot_data.setdefault("bukti_done", set())
        if key in done:
            await q.answer("Sudah diproses.")
            return
        done.add(key)
    if aksi == "benar":
        # v105: re-cek sidik jari bukti — cegah 2 tombol BENAR untuk foto yang sama lolos barengan.
        if bukti_sudah_dipakai(h):
            try:
                await q.edit_message_caption(
                    caption=f"❌ BUKTI DITOLAK — SUDAH PERNAH DIPAKAI\nID: {uid}\nNominal: {rupiah(nominal)}\nFoto struk ini sudah pernah dipakai sebelumnya.")
            except Exception:
                pass
            await q.answer("Bukti sudah pernah dipakai.")
            return
        data = load_saldo()
        data[str(uid)] = data.get(str(uid), 0) + nominal
        save_saldo(data)
        catat_bukti_dipakai(uid, nominal, h, "topup")
        catat_event(uid, "", "topup", "", 0, nominal)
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
def sebab_nomor(line, provider):
    # v118: sebab nomor saja (dipakai deteksi campuran).
    parts = line.strip().split()
    if len(parts) < 2:
        return "FORMAT SALAH — harus NOMOR SPASI 4 ICCID TERAKHIR"
    nomor = parts[0]
    if not re.fullmatch(r"08\d{8,11}", nomor):
        return "NOMOR TIDAK VALID — harus 08xxxxxxxxxx (10-13 digit)"
    if not any(nomor.startswith(p) for p in PREF.get(provider, ())):
        return f"NOMOR TIDAK VALID — prefix bukan {provider}"
    return None

def sebab_iccid(line):
    # v118: sebab ICCID saja (dipakai deteksi campuran).
    parts = line.strip().split()
    if len(parts) < 2:
        return "FORMAT SALAH — harus NOMOR SPASI 4 ICCID TERAKHIR"
    if not re.fullmatch(r"\d{4}", parts[1]):
        return "ICCID TIDAK VALID — harus 4 angka terakhir"
    return None

def sebab_gabungan(line, provider):
    # v118: kalau nomor & ICCID sama-sama cacat, sebut dua-duanya.
    sn, si = sebab_nomor(line, provider), sebab_iccid(line)
    if sn and si:
        return "ICCID + NOMOR TIDAK VALID"
    return sn or si

def cek_nomor_iccid(line, provider):
    sn, si = sebab_nomor(line, provider), sebab_iccid(line)
    if sn:
        return False, si is None, sn
    if si:
        return True, False, si
    return True, True, ""

def sebab_tidak_valid(line, provider):
    _, _, sebab = cek_nomor_iccid(line, provider)
    return sebab or None

def valid_list(text, provider):
    lines = [l.strip() for l in text.strip().splitlines() if l.strip()]
    ok, bad = [], []
    for l in lines:
        sebab = sebab_gabungan(l, provider)
        if sebab:
            bad.append(f"{l} — {sebab}")
        else:
            ok.append(l)
    return ok, bad

@tangkap_error(KIRIM)
async def list_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.message.text.strip() == "🆘 HUBUNGI ADMIN":
        return await hubungi_admin(update, ctx, "LANGKAH 4 — kirim list", hubungi_kb(), KIRIM)
    if update.message.text.strip() == "⬅️ KEMBALI":
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb(uid=update.effective_user.id))
        return MENU
    if ctx.user_data.get("auto_lists"):
        if is_list_text(update.message.text):
            # Tempel ulang = koreksi list, ganti yang lama.
            return await auto_list_flow(update, ctx, update.message.text)
        return await kirim_semua_list(update, ctx)
    items = ctx.user_data.get("items")
    if not items or not ctx.user_data.get("terpotong"):
        await update.message.reply_text("Saldo belum terpotong. Silahkan mulai dari /start dulu.")
        return ConversationHandler.END
    idx = ctx.user_data.get("list_index", 0)
    # v111: list_index dari draft lama bisa basi (order baru / draft setengah jalan) -> jangan IndexError.
    if not isinstance(idx, int) or idx < 0 or idx >= len(items):
        idx = 0
        ctx.user_data["list_index"] = 0
    item = items[idx]
    provider, pcs = item["provider"], item["pcs"]
    ok, bad = valid_list(update.message.text, provider)
    if bad:
        await tolak_dan_hapus(update, ctx, "❌ FORMAT SALAH:\n" + "\n".join(bad))
        return KIRIM
    if len(ok) != pcs:
        await tolak_dan_hapus(update, ctx, f"❌ JUMLAH SALAH — butuh {pcs} nomor, kamu kirim {len(ok)}.")
        return KIRIM
    item["list"] = ok
    idx += 1
    ctx.user_data["list_index"] = idx
    save_draft(update.effective_user.id, ctx)
    if idx < len(items):
        nxt = items[idx]
        await update.message.reply_text(
            f"REGISTRASI — LANGKAH 4 dari 4\n✅ PAKET {idx}/{len(items)} DITERIMA — {provider} {pcs} PCS\n"
            f"📩 Kirim paket {idx + 1}: {nxt['provider']} {nxt['pcs']} nomor (beda).",
            reply_markup=hubungi_kb())
        return KIRIM
    return await kirim_semua_list(update, ctx)


async def kirim_semua_list(update, ctx):
    # Finalisasi: simpan order + kirim gabungan ke admin. Dipakai list normal & list auto-detect.
    u = update.effective_user
    clear_draft(u.id)
    items = ctx.user_data.get("items", [])
    auto_lists = ctx.user_data.get("auto_lists")
    if auto_lists:
        for it in items:
            it["list"] = auto_lists.get(it["provider"], [])
    u = update.effective_user
    bagian = []
    semua_lines = [l for it in items for l in it["list"]]
    # v113: member kirim list yang sama untuk 2 paket -> jangan hapus semua. Paket itu saja yang dikirim ulang.
    for j in range(len(items)):
        for k in range(j + 1, len(items)):
            if items[j].get("list") and items[j]["list"] == items[k]["list"]:
                items[k]["list"] = []
                ctx.user_data["list_index"] = k
                save_draft(u.id, ctx)
                await tolak_dan_hapus(update, ctx,
                    f"❌ LIST KE-{k + 1} SAMA DENGAN LIST KE-{j + 1}\n"
                    f"Kirim {items[k]['pcs']} nomor BERBEDA untuk paket ke-{k + 1}.",
                    reply_markup=back_kb())
                return KIRIM
    dobel = cek_list_duplikat(u.id, semua_lines)
    if dobel:
        # v108: JANGAN tolak buta. "Sudah pernah kamu kirim" = retry riwayat sendiri = KIRIM ULANG yang sah.
        # Yang beneran diblokir cuma: masih di order pending / punya member lain / dobel di list ini / sudah gagal 2x.
        blokir = [(l, a) for l, a in dobel if a != "sudah pernah kamu kirim"]
        for l in semua_lines:
            if get_percobaan(u.id, l) >= 2 and not any(x[0] == l for x in blokir):
                blokir.append((l, "sudah gagal 2x, pakai kartu baru"))
        if blokir:
            for it in items:
                it["list"] = []
            ctx.user_data["list_index"] = 0
            save_draft(u.id, ctx)
            await tolak_dan_hapus(update, ctx,
                "❌ NOMOR BERMASALAH:\n" + "\n".join(f"{l} — {alasan}" for l, alasan in blokir) +
                "\nHapus nomor itu, kirim ulang.",
                reply_markup=back_kb())
            return KIRIM
        # Semua "dobel" ternyata retry riwayat sendiri -> terima sebagai KIRIM ULANG, bukan ditolak.
        return await terima_kirim_ulang_items(update, ctx, items)
    for it in items:
        save_order(u.id, {"provider": it["provider"], "pcs": it["pcs"], "total": it["total"],
                          "name": u.full_name, "list": it["list"]})
        tambah_riwayat(u.id, it["provider"], it["list"])
        catat_event(u.id, u.full_name, "order", it["provider"], it["pcs"], it["total"])
        bagian.append(f"=== {it['provider']} ({it['pcs']} PCS) ===\n" + "\n".join(it["list"]))
    kb_order = InlineKeyboardMarkup([[
        InlineKeyboardButton(f"✅ SUKSES {it['provider']}", callback_data=f"sukses_{u.id}_{it['provider']}"),
        InlineKeyboardButton(f"❌ GAGAL {it['provider']}", callback_data=f"gagal_{u.id}_{it['provider']}"),
    ] for it in items])
    peringatan = ""
    sisa_bayar_order = max(ctx.user_data.get("total", 0) - get_saldo(u.id), 0)
    if sisa_bayar_order > 0:
        peringatan += f"\n\n⚠️ DP SAJA — SISA BAYAR: {rupiah(sisa_bayar_order)}"
    for adm in semua_admin():
        try:
            await ctx.bot.send_message(adm,
                f"ORDER BARU (SALDO)\nDari: {u.full_name} (@{u.username}) | ID: {u.id}\n"
                f"Total: {rupiah(ctx.user_data.get('total', sum(it.get('total', 0) for it in items)))} (terpotong saat /sukses){peringatan}\n\n" + "\n\n".join(bagian),
                reply_markup=kb_order)
        except Exception as e:
            logging.warning("admin notify %s: %s", adm, e)
    # v114: balasan setelah kirim list — 1 pesan, seringkas mungkin.
    if len(items) == 1:
        ringkas = f"{items[0]['provider']} {items[0]['pcs']} PCS"
    else:
        ringkas = f"{sum(it['pcs'] for it in items)} PCS ({len(items)} paket)"
    akhir = f"✅ LIST DITERIMA — {ringkas}\n⏳ Menunggu pengerjaan admin."
    if sisa_bayar_order > 0:
        akhir += f"\n⚠️ SISA BAYAR: {rupiah(sisa_bayar_order)} — lunasi ke admin."
    await update.message.reply_text(akhir)
    return ConversationHandler.END


async def ulang_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "KIRIM ULANG LIST (KARTU NON AKTIF)\n\nKirim list kartu yang NON AKTIF saja, format sama:\n"
        "NOMOR SPASI 4 ICCID TERAKHIR, satu nomor per baris.\n\n"
        "Bot cek: list harus cocok dengan list yang pernah kamu list (salah satu nomor / ICCID sama). "
        "Kalau tidak cocok, list DITOLAK.",
        reply_markup=back_kb())
    return ULANG

# ---------- PENGAJUAN KIRIM ULANG v112: kirim ulang diajukan ke admin dulu ----------
ULANG_PENDING_FILE = "ulang_pending.json"

def load_ulang_pending():
    try:
        with open(ULANG_PENDING_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

def save_ulang_pending(data):
    save_json_file(ULANG_PENDING_FILE, data)

def set_ulang_pending(uid, data):
    d = load_ulang_pending()
    d[str(uid)] = data
    save_ulang_pending(d)

def pop_ulang_pending(uid):
    d = load_ulang_pending()
    p = d.pop(str(uid), None)
    save_ulang_pending(d)
    return p

def _ulang_masih_bermasalah(uid, lines):
    # Yang beneran bermasalah: masih di order pending / sudah gagal 2x. Sisanya layak diajukan.
    pending = {}
    for o in load_orders().get(str(uid), []):
        for l in o.get("list", []):
            p = l.split()
            if p:
                pending.setdefault(re.sub(r"\D", "", p[0]), o.get("provider", ""))
    bermasalah = []
    for l in lines:
        num = norm_nomor(l)
        if num in pending:
            bermasalah.append((l, f"masih ada di order {pending[num]} yang belum diproses"))
        elif get_percobaan(uid, l) >= 2:
            bermasalah.append((l, "sudah gagal 2x, pakai kartu baru"))
    return bermasalah

def _kb_ulang_acc(uid):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ SETUJUI", callback_data=f"ulangacc_setuju_{uid}"),
        InlineKeyboardButton("❌ TOLAK", callback_data=f"ulangacc_tolak_{uid}"),
    ]])

async def _ajukan_ulang_ke_admin(ctx, uid, name, username, items):
    # items: list {provider, lines}. Satu pesan per provider biar jelas.
    for it in items:
        provider, lines = it["provider"], it["lines"]
        teks = (f"📥 PENGAJUAN KIRIM ULANG\nDari: {name} (@{username}) | ID: {uid}\n"
                f"Provider: {provider} | {len(lines)} PCS\nList ini COCOK dengan list sebelumnya (nomor / ICCID sama).\n\n"
                + "\n".join(anotasi_ulang(uid, provider, lines))
                + "\n\nSETUJUI = jadikan order & proses. TOLAK = member diinfokan + list dihapus.")
        for adm in semua_admin():
            try:
                await ctx.bot.send_message(adm, teks, reply_markup=_kb_ulang_acc(uid))
            except Exception as e:
                logging.warning("admin notify pengajuan ulang: %s", e)

async def terima_kirim_ulang(update, ctx, provider, ok_lines):
    # v112: kirim ulang TIDAK langsung diterima — diajukan ke admin, member TUNGGU proses admin.
    uid = update.effective_user.id
    if str(uid) in load_ulang_pending():
        await update.message.reply_text(
            "⏳ Kirim ulang masih menunggu persetujuan admin.",
            reply_markup=menu_kb(uid=uid))
        return False
    bermasalah = _ulang_masih_bermasalah(uid, ok_lines)
    if bermasalah:
        await tolak_dan_hapus(update, ctx,
            "❌ NOMOR BERMASALAH:\n" + "\n".join(f"{l} — {a}" for l, a in bermasalah) +
            "\nHapus nomor itu, kirim ulang.", reply_markup=back_kb())
        return False
    u = update.effective_user
    set_ulang_pending(uid, {"items": [{"provider": provider, "lines": ok_lines}],
                             "name": u.full_name, "username": u.username or "",
                             "msg_id": update.message.message_id if update.message else None,
                             "ts": time.time()})
    await _ajukan_ulang_ke_admin(ctx, uid, u.full_name, u.username or "",
                                 [{"provider": provider, "lines": ok_lines}])
    await update.message.reply_text(
        "✅ KIRIM ULANG DIAJUKAN\n⏳ Tunggu persetujuan admin.",
        reply_markup=menu_kb(uid=uid))
    return True

async def setujui_ulang(ctx, uid, pend):
    # Admin SETUJUI: pengajuan jadi order, admin dapat tombol SUKSES / GAGAL untuk proses.
    pop_ulang_pending(uid)
    for it in pend["items"]:
        provider, lines = it["provider"], it["lines"]
        total, _ = total_harga(provider, len(lines), uid)
        save_order(uid, {"provider": provider, "pcs": len(lines), "total": total,
                          "name": pend.get("name", ""), "list": lines})
        catat_status_nomor(uid, provider, lines, "kirim_ulang")
        catat_event(uid, pend.get("name", ""), "order", provider, len(lines), total)
        for adm in semua_admin():
            try:
                await ctx.bot.send_message(adm,
                    f"✅ KIRIM ULANG DISETUJUI — SILAHKAN PROSES\nDari: {pend.get('name', '')} (@{pend.get('username', '')}) | ID: {uid}\n"
                    f"Provider: {provider} | {len(lines)} PCS\n\n" + "\n".join(anotasi_ulang(uid, provider, lines)),
                    reply_markup=kb_order_ulang(uid, provider))
            except Exception as e:
                logging.warning("admin notify ulang disetujui: %s", e)
    try:
        await ctx.bot.send_message(uid,
            "✅ KIRIM ULANG DISETUJUI\n⏳ Menunggu pengerjaan admin.")
    except Exception as e:
        logging.warning("notify ulang disetujui: %s", e)

async def proses_tolak_ulang(update, ctx, uid, alasan):
    # Admin TOLAK: member diinfokan + alasan, pesan list member dihapus, pesan penolakan hapus otomatis.
    pend = pop_ulang_pending(uid)
    if not pend:
        try:
            await update.message.reply_text("Pengajuan ini sudah diproses / tidak ditemukan.")
        except Exception:
            pass
        return
    if pend.get("msg_id"):
        try:
            await ctx.bot.delete_message(uid, pend["msg_id"])
        except Exception:
            pass
    try:
        m = await ctx.bot.send_message(uid,
            f"❌ KIRIM ULANG DITOLAK\nAlasan: {alasan}\n⏳ Pesan ini terhapus otomatis.")
        asyncio.create_task(_hapus_pesan_nanti(ctx, uid, m.message_id, HAPUS_TOLAK_DELAY))
    except Exception as e:
        logging.warning("notify ulang ditolak: %s", e)
    try:
        await update.message.reply_text(f"Kirim ulang member {uid} ditolak. Alasan: {alasan}")
    except Exception:
        pass

async def ulang_acc_cb(update, ctx):
    # Admin pencet ✅ SETUJUI / ❌ TOLAK di pesan pengajuan kirim ulang.
    q = update.callback_query
    m = re.fullmatch(r"ulangacc_(setuju|tolak)_(\d+)", q.data or "")
    if not m:
        await q.answer("Data tidak valid.")
        return
    aksi, uid = m.group(1), int(m.group(2))
    if not is_admin(update.effective_user.id):
        await q.answer("Hanya admin.", show_alert=True)
        return
    pend = load_ulang_pending().get(str(uid))
    if not pend:
        await q.answer("Pengajuan ini sudah diproses / tidak ditemukan.")
        return
    try:
        await q.edit_message_reply_markup(reply_markup=None)
    except Exception:
        pass
    if aksi == "setuju":
        await setujui_ulang(ctx, uid, pend)
        await q.answer("Kirim ulang disetujui, jadi order.")
        return
    set_pending(update.effective_user.id, {"step": "ulang_tolak_alasan", "uid": uid})
    await q.answer("Tulis alasan penolakan.")
    ringkasan = ", ".join(f"{it['provider']} {len(it['lines'])} PCS" for it in pend["items"])
    await ctx.bot.send_message(update.effective_user.id,
        f"Tulis ALASAN penolakan kirim ulang member {uid} ({ringkasan}).\n"
        "Alasan ini diteruskan ke member.")

async def terima_kirim_ulang_items(update, ctx, items):
    # v112: versi per-item buat kirim_semua_list — sama, diajukan ke admin dulu, bukan langsung diterima.
    u = update.effective_user
    uid = u.id
    if str(uid) in load_ulang_pending():
        await update.message.reply_text(
            "⏳ Kirim ulang masih menunggu persetujuan admin.",
            reply_markup=menu_kb(uid=uid))
        return MENU
    pengajuan = [{"provider": it["provider"], "lines": it["list"]} for it in items]
    semua = [l for it in pengajuan for l in it["lines"]]
    bermasalah = _ulang_masih_bermasalah(uid, semua)
    if bermasalah:
        for it in items:
            it["list"] = []
        ctx.user_data["list_index"] = 0
        save_draft(uid, ctx)
        await tolak_dan_hapus(update, ctx,
            "❌ NOMOR BERMASALAH:\n" + "\n".join(f"{l} — {a}" for l, a in bermasalah) +
            "\nHapus nomor itu, kirim ulang.", reply_markup=back_kb())
        return KIRIM
    set_ulang_pending(uid, {"items": pengajuan, "name": u.full_name, "username": u.username or "",
                             "msg_id": update.message.message_id if update.message else None, "ts": time.time()})
    await _ajukan_ulang_ke_admin(ctx, uid, u.full_name, u.username or "", pengajuan)
    await update.message.reply_text(
        "✅ KIRIM ULANG DIAJUKAN\n⏳ Tunggu persetujuan admin.",
        reply_markup=menu_kb(uid=uid))
    return MENU

@tangkap_error(ULANG)
async def kirim_ulang_msg(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if t in ("⬅️ KEMBALI", "🏠 MENU"):
        await update.message.reply_text("Silahkan pilih menu di bawah:", reply_markup=menu_kb(uid=update.effective_user.id))
        return MENU
    uid = update.effective_user.id
    lines = [l.strip() for l in t.splitlines() if l.strip()]
    ok = [l for l in lines if re.fullmatch(r"08\d{8,11}\s+\d{4}", l)]
    if not ok:
        await tolak_dan_hapus(update, ctx, "❌ FORMAT SALAH — NOMOR SPASI 4 ICCID TERAKHIR.",
            reply_markup=back_kb())
        return ULANG
    provider = cek_list_pernah_dilist(uid, ok)
    if not provider:
        await tolak_dan_hapus(update, ctx,
            "❌ LIST TIDAK COCOK — tidak ada nomor / ICCID yang sama dengan list sebelumnya.",
            reply_markup=back_kb())
        return ULANG
    # v108: terima lewat satu pintu (cek pending + mentok 2x di dalam).
    if await terima_kirim_ulang(update, ctx, provider, ok):
        return ConversationHandler.END
    return ULANG

async def cancel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Dibatalkan. Ketik /start untuk mulai lagi.")
    return ConversationHandler.END

def main():
    async def post_init(app):
        app.bot_data["bg_task"] = asyncio.create_task(background_loop(app))
        await app.bot.set_my_commands(MEMBER_COMMANDS)
        for adm in semua_admin():
            try:
                await app.bot.set_my_commands(ADMIN_COMMANDS, scope=BotCommandScopeChat(adm))
            except Exception as e:
                logging.warning("set admin commands %s: %s", adm, e)
    token = os.getenv("BOT_TOKEN")
    if not token:
        raise SystemExit("BOT_TOKEN belum dipasang di Railway Variables. Tambahkan BOT_TOKEN dari @BotFather lalu Redeploy.")
    app = Application.builder().token(token).persistence(
        PicklePersistence(filepath="bot_persistence.pkl")).post_init(post_init).post_shutdown(post_shutdown).build()
    app.add_error_handler(on_error)
    conv = ConversationHandler(
        entry_points=[CommandHandler("start", start),
                      MessageHandler(filters.Regex("^🔁 KIRIM ULANG$"), ulang_start),
                      MessageHandler(filters.Regex("^💰 BAYAR SISA$"), bayar_sisa_start),
                      # v102: tombol menu dari user fresh (belum ada conversation).
                      MessageHandler(filters.Regex(MENU_ENTRY_RE) & ~filters.COMMAND,
                                     menu_entry),
                      # v92: list langsung tanpa state apa pun (mis. di grup) -> DITOLAK.
                      # Entry point cuma jalan kalau user BELUM punya conversation,
                      # jadi order sah di state KIRIM gak kegangu.
                      MessageHandler(filters.Regex(r"08[\d\s*]{8,20}\d{4}") & ~filters.COMMAND,
                                     tolak_list_langsung),
                      # v106: bukti transfer kirim sebagai dokumen (file) tetap kedetek walau belum ada conversation.
                      MessageHandler((filters.Document.IMAGE | filters.Document.PDF) & ~filters.COMMAND,
                                     menu_photo)],
        states={
            MENU: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), menu_msg),
                   MessageHandler((filters.PHOTO | filters.Document.IMAGE | filters.Document.PDF) & ~PendingSuksesFilter(), menu_photo)],
            PROVIDER: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), provider_msg),
                       MessageHandler((filters.PHOTO | filters.Document.IMAGE | filters.Document.PDF) & ~PendingSuksesFilter(), foto_di_state(PROVIDER))],
            PCS: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), pcs_msg),
                  MessageHandler((filters.PHOTO | filters.Document.IMAGE | filters.Document.PDF) & ~PendingSuksesFilter(), foto_di_state(PCS))],
            CEK: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), cek_msg),
                  MessageHandler((filters.PHOTO | filters.Document.IMAGE | filters.Document.PDF) & ~PendingSuksesFilter(), foto_di_state(CEK))],
            TOPUP: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), topup_msg),
                    MessageHandler((filters.PHOTO | filters.Document.IMAGE | filters.Document.PDF), bukti_photo)],
            NOMINAL: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), nominal_msg),
                      MessageHandler((filters.PHOTO | filters.Document.IMAGE | filters.Document.PDF), bukti_photo)],
            KIRIM: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), list_msg),
                     MessageHandler((filters.PHOTO | filters.Document.IMAGE | filters.Document.PDF) & ~PendingSuksesFilter(), foto_di_state(KIRIM))],
            TAMBAH: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), tambah_msg),
                      MessageHandler((filters.PHOTO | filters.Document.IMAGE | filters.Document.PDF) & ~PendingSuksesFilter(), foto_di_state(TAMBAH))],
            UBAHPCS: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), ubah_pcs_msg),
                       MessageHandler((filters.PHOTO | filters.Document.IMAGE | filters.Document.PDF) & ~PendingSuksesFilter(), foto_di_state(UBAHPCS))],
            ULANG: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), kirim_ulang_msg),
                     MessageHandler((filters.PHOTO | filters.Document.IMAGE | filters.Document.PDF) & ~PendingSuksesFilter(), foto_di_state(ULANG))],
            AUTOLIST: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), auto_list_msg),
                        MessageHandler((filters.PHOTO | filters.Document.IMAGE | filters.Document.PDF) & ~PendingSuksesFilter(), foto_di_state(AUTOLIST))],
            BAYARSISA: [MessageHandler(filters.TEXT & ~filters.COMMAND & ~PendingSuksesFilter(), bayar_sisa_msg),
                        MessageHandler((filters.PHOTO | filters.Document.IMAGE | filters.Document.PDF) & ~PendingSuksesFilter(), bayar_sisa_foto)],
        },
        fallbacks=[CommandHandler("cancel", cancel),
                   MessageHandler(filters.TEXT & ~filters.COMMAND, fallback_jawab)],
        allow_reentry=True, persistent=True, name="main_conv")
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.ChatType.GROUPS, keyword_group))
    app.add_handler(conv)
    app.add_handler(CallbackQueryHandler(ulang_gagal_cb, pattern=r"^ulang_(gagal|tidak)_"))
    app.add_handler(CallbackQueryHandler(pilihan_gagal_cb, pattern=r"^pilihgagal_"))
    app.add_handler(CallbackQueryHandler(ulang_satu_cb, pattern=r"^ulang_satu_"))
    app.add_handler(CallbackQueryHandler(ulang_cek_cb, pattern=r"^ulang_cek_"))
    app.add_handler(CommandHandler("versi", versi))
    app.add_handler(CommandHandler("sisa", sisa_cmd))
    app.add_handler(CommandHandler("tagihan", sisa_cmd))
    app.add_handler(CommandHandler("status", status_cmd))
    app.add_handler(CallbackQueryHandler(bukti_sisa_cb, pattern=r"^bukti_sisa_(benar|salah)_"))
    app.add_handler(CommandHandler("sukses", sukses))
    app.add_handler(CommandHandler("kosongkan", kosongkan))
    app.add_handler(CommandHandler("id", id_cmd))
    app.add_handler(CommandHandler("orderan", orderan))
    app.add_handler(CommandHandler("gagal", gagal))
    app.add_handler(CommandHandler("batal", batal_sukses), group=-1)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & PendingSuksesFilter(), jawab_sukses), group=-1)
    app.add_handler(CallbackQueryHandler(bukti_cb, pattern=r"^bukti_(benar|salah)_"))
    app.add_handler(CallbackQueryHandler(sukses_cb, pattern=r"^(sukses|gagal)_\d+_"))
    app.add_handler(CallbackQueryHandler(ulang_acc_cb, pattern=r"^ulangacc_(setuju|tolak)_"))
    app.add_handler(CommandHandler("tambah", tambah))
    app.add_handler(CommandHandler("setharga", setharga))
    app.add_handler(CommandHandler("laporan", laporan))
    app.add_handler(CommandHandler("leaderboard", leaderboard_cmd))
    app.add_handler(CommandHandler("lang", lang_cmd))
    app.add_handler(CommandHandler("broadcast", broadcast))
    app.add_handler(CommandHandler("backup", backup_cmd))
    app.add_handler(CommandHandler("batalin", batalin))
    app.add_handler(CommandHandler("cari", cari))
    app.add_handler(CommandHandler("tutup", tutup_cmd))
    app.add_handler(CommandHandler("buka", buka_cmd))
    app.add_handler(CommandHandler("export", export_cmd))
    app.add_handler(CommandHandler("tambahadmin", tambahadmin))
    app.add_handler(CommandHandler("hapusadmin", hapusadmin))
    app.add_handler(CommandHandler("listadmin", listadmin))
    app.add_handler(CallbackQueryHandler(batalin_cb, pattern=r"^batalin_\d+$"))
    app.add_handler(CommandHandler("menu", menu_cmd))
    app.add_handler(CommandHandler("bantuan", bantuan_cmd))
    app.add_handler(CommandHandler("antrian", antrian_cmd))
    app.add_handler(CommandHandler("mutasi", mutasi_cmd))
    app.add_handler(CallbackQueryHandler(menu_cb, pattern=r"^(mmenu_|amenu_|menu_back$)"))
    app.add_handler(CommandHandler("saldo", saldo_cmd))
    app.add_handler(CommandHandler("menunggu", menunggu_cmd))
    app.add_handler(CommandHandler("libur", libur_cmd))
    app.add_handler(CommandHandler("setbonus", setbonus_cmd))
    app.add_handler(CommandHandler("setmodal", setmodal_cmd))
    app.add_handler(CommandHandler("untung", untung_cmd))
    app.add_handler(CommandHandler("setpromo", setpromo_cmd))
    app.add_handler(CommandHandler("template", template_cmd))
    app.add_handler(CommandHandler("pindah", pindah_cmd))
    app.add_handler(CommandHandler("setlimit", setlimit_cmd))
    app.add_handler(CommandHandler("catat", catat_cmd))
    app.add_handler(CommandHandler("blokir", blokir_cmd))
    app.add_handler(CommandHandler("logadmin", logadmin_cmd))
    app.add_handler(CommandHandler("proses", proses_cmd))
    app.add_handler(CommandHandler("infogangguan", infogangguan_cmd))
    app.add_handler(CommandHandler("restore", restore_cmd))
    app.add_handler(CommandHandler("setdp", setdp_cmd))
    app.add_handler(CommandHandler("panel", panel_cmd))
    app.add_handler(CommandHandler("pilihuntuk", pilihuntuk_cmd))
    app.add_handler(CommandHandler("riwayatgagal", riwayatgagal_cmd))
    app.add_handler(MessageHandler(filters.ATTACHMENT & ~filters.COMMAND, restore_doc))
    app.add_handler(CallbackQueryHandler(sk_cb, pattern=r"^sk_"))
    app.add_handler(CallbackQueryHandler(gf_cb, pattern=r"^gf_"))
    app.run_polling()

if __name__ == "__main__":
    main()
