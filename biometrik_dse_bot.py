#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
BIOMETRIK DSE — Telegram order & balance bot
Install:
    pip install "python-telegram-bot>=21,<22"
Run:
    export BOT_TOKEN="TOKEN_DARI_BOTFATHER"
    export ADMIN_IDS="123456789,987654321"
    python biometrik_dse_bot.py

Catatan:
- Ini template pengelolaan pesanan dan saldo. Tidak terhubung ke sistem operator.
- Deteksi provider berdasarkan prefix hanya perkiraan; hasil perlu pemeriksaan admin.
- Pembayaran pada template ini diverifikasi manual oleh admin (bukan auto-detect bank/QRIS).
- Jangan mengirim/menyimpan NIK, foto KTP, selfie, atau data biometrik melalui bot ini.
"""

import logging
import os
import re
import sqlite3
from datetime import datetime
from decimal import Decimal, InvalidOperation

from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
)
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler, ContextTypes,
    MessageHandler, filters,
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = {
    int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.getenv("DB_PATH", os.path.join(DATA_DIR, "biometrik_dse.sqlite3"))

PRICES = {
    "IM3": 4500,
    "3ID": 4500,
    "SF": 4500,
    "AXIS": 5500,
    "XL": 5500,
}
PROVIDERS = list(PRICES)
TELKOMSEL_LABEL = "TELKOMSEL — KOSONG"

# Prefix mapping is approximate and must not be treated as authoritative.
PREFIXES = {
    "IM3": ("0814", "0815", "0816", "0855", "0856", "0857", "0858"),
    "3ID": ("0895", "0896", "0897", "0898", "0899"),
    "SF": ("0881", "0882", "0883", "0884", "0885", "0886", "0887", "0888", "0889"),
    "AXIS": ("0831", "0832", "0833", "0838"),
    "XL": ("0817", "0818", "0819", "0859", "0877", "0878"),
    "TELKOMSEL": ("0811", "0812", "0813", "0821", "0822", "0823", "0851", "0852", "0853"),
}

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
log = logging.getLogger("biometrik-dse")


def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users(
            user_id INTEGER PRIMARY KEY, username TEXT, balance INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS orders(
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            provider TEXT NOT NULL, numbers TEXT NOT NULL, total_pcs INTEGER NOT NULL,
            unit_price INTEGER NOT NULL, status TEXT NOT NULL,
            created_at TEXT NOT NULL, admin_note TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS results(
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_id INTEGER NOT NULL,
            phone TEXT NOT NULL, status TEXT NOT NULL, reason TEXT DEFAULT ''
        );
        """)
        order_columns = {row["name"] for row in c.execute("PRAGMA table_info(orders)").fetchall()}
        if "iccid_suffixes" not in order_columns:
            c.execute("ALTER TABLE orders ADD COLUMN iccid_suffixes TEXT NOT NULL DEFAULT ''")
        c.executescript("""

        CREATE TABLE IF NOT EXISTS topups(
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            amount INTEGER NOT NULL, status TEXT NOT NULL, proof_file_id TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS ledger(
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            amount INTEGER NOT NULL, kind TEXT NOT NULL, reference TEXT NOT NULL,
            created_at TEXT NOT NULL, UNIQUE(kind, reference)
        );
        """)


def money(n):
    return "Rp" + f"{int(n):,}".replace(",", ".")


def is_admin(uid):
    return uid in ADMIN_IDS


def main_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔎 KIRIM LIST • DETEKSI OTOMATIS", callback_data="auto_register")],
        [InlineKeyboardButton("📋 REGISTRASI MANUAL", callback_data="register")],
        [InlineKeyboardButton("💳 TOP UP SALDO", callback_data="topup"),
         InlineKeyboardButton("💰 CEK SALDO", callback_data="balance")],
        [InlineKeyboardButton("📦 ORDER SAYA", callback_data="history"),
         InlineKeyboardButton("💎 CEK HARGA", callback_data="prices")],
        [InlineKeyboardButton("ℹ️ PANDUAN", callback_data="guide")],
        [InlineKeyboardButton("🛠 MENU ADMIN", callback_data="admin_panel")],
    ])


def back_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("❌ BATALKAN", callback_data="cancel_flow")],
        [InlineKeyboardButton("🏠 MENU UTAMA", callback_data="home")],
    ])


def topup_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Rp10.000", callback_data="topup_preset:10000"),
         InlineKeyboardButton("Rp25.000", callback_data="topup_preset:25000")],
        [InlineKeyboardButton("Rp50.000", callback_data="topup_preset:50000"),
         InlineKeyboardButton("Rp100.000", callback_data="topup_preset:100000")],
        [InlineKeyboardButton("✍️ NOMINAL LAIN", callback_data="topup_custom")],
        [InlineKeyboardButton("🏠 MENU UTAMA", callback_data="home")],
    ])


def admin_panel_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💳 TOP UP MENUNGGU", callback_data="admin_topups")],
        [InlineKeyboardButton("📦 PESANAN AKTIF", callback_data="admin_orders")],
        [InlineKeyboardButton("🏠 MENU UTAMA", callback_data="home")],
    ])


def provider_keyboard():
    rows = []
    for p in PROVIDERS:
        rows.append([InlineKeyboardButton(
            f"{p}  •  {money(PRICES[p])}/PCS", callback_data=f"provider:{p}"
        )])
    rows.append([InlineKeyboardButton("TELKOMSEL • KOSONG", callback_data="unavailable")])
    rows.append([InlineKeyboardButton("⬅️ KEMBALI", callback_data="home")])
    return InlineKeyboardMarkup(rows)


def admin_order_keyboard(order_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ SETUJUI PESANAN", callback_data=f"adm_approve:{order_id}")],
        [InlineKeyboardButton("⚙️ MULAI PROSES", callback_data=f"adm_process:{order_id}")],
        [InlineKeyboardButton("🧾 INPUT HASIL", callback_data=f"adm_result:{order_id}")],
    ])


def admin_topup_keyboard(topup_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ CEK & SETUJUI TOP UP", callback_data=f"adm_topup:{topup_id}")],
        [InlineKeyboardButton("❌ TOLAK TOP UP", callback_data=f"adm_topup_reject:{topup_id}")],
    ])


def admin_send_result_keyboard(order_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📨 KIRIM HASIL KE MEMBER", callback_data=f"adm_sendresult:{order_id}")],
        [InlineKeyboardButton("✏️ UBAH HASIL", callback_data=f"adm_result:{order_id}")],
    ])


def admin_number_result_keyboard(order_id, numbers, statuses=None):
    statuses = statuses or {}
    rows = []
    for phone in numbers:
        status = statuses.get(phone, "MENUNGGU")
        rows.append([
            InlineKeyboardButton(
                f"{'✅' if status == 'SUKSES' else '⬜'} {phone} SUKSES",
                callback_data=f"adm_mark_success:{order_id}:{phone}"
            ),
            InlineKeyboardButton(
                f"{'❌' if status == 'GAGAL' else '⬜'} {phone} GAGAL",
                callback_data=f"adm_mark_fail:{order_id}:{phone}"
            ),
        ])
    rows.append([InlineKeyboardButton("📨 KIRIM HASIL KE MEMBER", callback_data=f"adm_sendresult:{order_id}")])
    return InlineKeyboardMarkup(rows)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user
    with db() as c:
        c.execute(
            "INSERT INTO users(user_id, username) VALUES(?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET username=excluded.username",
            (u.id, u.username or u.full_name),
        )
        row = c.execute("SELECT balance FROM users WHERE user_id=?", (u.id,)).fetchone()
    text = (
        "🤖 <b>BIOMETRIK DSE</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "💜 Selamat datang, <b>{}</b>!\n"
        "Layanan Registrasi & Administrasi\n\n"
        f"💰 Saldo: <b>{money(row['balance'])}</b>\n\n"
        "🏷 <b>DAFTAR HARGA PROVIDER</b>\n"
        "🟡 IM3 — Rp4.500/PCS\n"
        "🟣 3ID — Rp4.500/PCS\n"
        "🔴 SF — Rp4.500/PCS\n"
        "🔵 AXIS — Rp5.500/PCS\n"
        "🔵 XL — Rp5.500/PCS\n"
        "⛔ TELKOMSEL — KOSONG\n\n"
        "👑 <b>PROMO VIP</b>: setiap 50 PCS mendapat potongan Rp500/PCS.\n\n"
        "👇 <b>SILAKAN PILIH PROVIDER</b> dengan menekan tombol di bawah."
    ).format(u.first_name)
    # Kirim poster desain bersama caption dan tombol provider yang benar-benar bisa diklik.
    poster_path = os.path.join(BASE_DIR, "biometrik_dse_menu.png")
    if os.path.isfile(poster_path):
        with open(poster_path, "rb") as poster:
            await update.message.reply_photo(
                photo=poster,
                caption=text,
                parse_mode="HTML",
                reply_markup=provider_keyboard(),
            )
    else:
        await update.message.reply_text(
            text + "\\n\\n(Gambar menu belum ditemukan; letakkan biometrik_dse_menu.png "
            "di folder yang sama dengan file bot.)",
            parse_mode="HTML",
            reply_markup=provider_keyboard(),
        )


async def edit_callback_message(query, text, **kwargs):
    """Edit a photo caption when callback buttons belong to a photo; otherwise edit text."""
    message = query.message
    if message and message.photo:
        return await query.edit_message_caption(caption=text, **kwargs)
    return await query.edit_message_text(text=text, **kwargs)


async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    data = q.data

    if data == "cancel_flow":
        context.user_data.clear()
        await edit_callback_message(q, "Proses dibatalkan. Pilih menu:", reply_markup=main_keyboard())
    elif data == "admin_panel":
        if not is_admin(uid):
            await q.answer("Menu ini khusus admin.", show_alert=True)
            return
        await edit_callback_message(q, "🛠 <b>MENU ADMIN BIOMETRIK DSE</b>\\nPilih pekerjaan:",
                                    parse_mode="HTML", reply_markup=admin_panel_keyboard())
    elif data == "admin_topups":
        if not is_admin(uid):
            await q.answer("Khusus admin.", show_alert=True)
            return
        with db() as c:
            rows=c.execute("SELECT id,user_id,amount,status FROM topups WHERE status='MENUNGGU PEMBAYARAN' ORDER BY id DESC LIMIT 10").fetchall()
        body="\\n".join(f"#{r['id']} • User {r['user_id']} • {money(r['amount'])}" for r in rows) or "Tidak ada top up menunggu."
        await edit_callback_message(q, "💳 <b>TOP UP MENUNGGU</b>\\n"+body,
                                    parse_mode="HTML", reply_markup=admin_panel_keyboard())
    elif data == "admin_orders":
        if not is_admin(uid):
            await q.answer("Khusus admin.", show_alert=True)
            return
        with db() as c:
            rows=c.execute("SELECT id,user_id,provider,total_pcs,status FROM orders WHERE status NOT IN ('SELESAI','DITOLAK ADMIN') ORDER BY id DESC LIMIT 10").fetchall()
        body="\\n".join(f"#{r['id']} • {r['provider']} • {r['total_pcs']} PCS • {r['status']}" for r in rows) or "Tidak ada pesanan aktif."
        await edit_callback_message(q, "📦 <b>PESANAN AKTIF</b>\\n"+body,
                                    parse_mode="HTML", reply_markup=admin_panel_keyboard())
    elif data.startswith("topup_preset:"):
        amount=int(data.split(":",1)[1])
        if amount not in (10000,25000,50000,100000):
            await q.answer("Nominal tidak tersedia.", show_alert=True); return
        context.user_data["selected_topup_amount"]=amount
        await edit_callback_message(q, f"Konfirmasi top up <b>{money(amount)}</b>?",
            parse_mode="HTML", reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ LANJUTKAN", callback_data="topup_confirm_preset")],
                [InlineKeyboardButton("⬅️ PILIH NOMINAL", callback_data="topup")],
                [InlineKeyboardButton("🏠 MENU UTAMA", callback_data="home")]
            ]))
    elif data == "topup_confirm_preset":
        amount=context.user_data.get("selected_topup_amount")
        if not amount:
            await q.answer("Pilih nominal terlebih dahulu.", show_alert=True); return
        with db() as c:
            cur=c.execute("INSERT INTO topups(user_id,amount,status,created_at) VALUES(?,?,?,?)",
                (uid,amount,"MENUNGGU PEMBAYARAN",datetime.now().isoformat(timespec="seconds")))
            tid=cur.lastrowid
        context.user_data.clear()
        caption=(f"💳 <b>TOP UP BIOMETRIK DSE</b>\\nNominal: <b>{money(amount)}</b>\\n\\n"
                 "Silakan bayar sesuai nominal dan kirim bukti transfer.\\n"
                 "QRIS terlampir atau DANA: <code>089673476666</code>.")
        qr_path=os.path.join(BASE_DIR,"qris_dse_store.jpg")
        if os.path.isfile(qr_path):
            with open(qr_path,"rb") as f:
                await q.message.reply_photo(photo=f,caption=caption,parse_mode="HTML",reply_markup=back_keyboard())
        else:
            await q.message.reply_text(caption,parse_mode="HTML",reply_markup=back_keyboard())
        for aid in ADMIN_IDS:
            await context.bot.send_message(aid,f"💳 TOP UP BARU #{tid}\\nUser: {uid}\\nNominal: {money(amount)}")
        await q.answer("Instruksi pembayaran dikirim.")
    elif data == "topup_custom":
        context.user_data["stage"]="topup_amount"
        await edit_callback_message(q,"Ketik nominal top up (minimal Rp10.000).",reply_markup=back_keyboard())
    elif data == "prices":
        await edit_callback_message(q,
            "🏷 <b>DAFTAR HARGA</b>\\nIM3 — Rp4.500/PCS\\n3ID — Rp4.500/PCS\\nSF — Rp4.500/PCS\\n"
            "AXIS — Rp5.500/PCS\\nXL — Rp5.500/PCS\\nTELKOMSEL — KOSONG\\n"
            "👑 VIP: potongan Rp500/PCS setiap 50 PCS.",
            parse_mode="HTML",reply_markup=main_keyboard())
    elif data == "home":
        with db() as c:
            row = c.execute("SELECT balance FROM users WHERE user_id=?", (uid,)).fetchone()
        bal = row["balance"] if row else 0
        await edit_callback_message(q, 
            f"🤖 <b>BIOMETRIK DSE</b>\n━━━━━━━━━━━━━━━━━━\n"
            f"💰 Saldo: <b>{money(bal)}</b>\n\nPilih layanan:",
            parse_mode="HTML", reply_markup=main_keyboard()
        )
    elif data == "auto_register":
        context.user_data.clear()
        context.user_data["stage"] = "order_list_auto"
        await edit_callback_message(
            q,
            "🔎 <b>DETEKSI PROVIDER OTOMATIS</b>\\n\\n"
            "Kirim daftar dengan format satu nomor per baris, diikuti spasi dan 4 digit terakhir ICCID.\\n"
            "<code>087865834950 2293</code>\\n"
            "<code>089612345678 1234</code>\\n\\n"
            "Bot mengelompokkan nomor berdasarkan prefix dan menghitung tarif tiap provider. "
            "Prefix hanya perkiraan, bukan verifikasi operator aktif.\\n"
            "Ketik /batal untuk membatalkan.",
            parse_mode="HTML", reply_markup=back_keyboard()
        )
    elif data == "register":
        await edit_callback_message(q, 
            "📋 <b>REGISTRASI PESANAN</b>\n\nPilih provider:",
            parse_mode="HTML", reply_markup=provider_keyboard()
        )
    elif data == "unavailable":
        await q.answer("Telkomsel sedang kosong.", show_alert=True)
    elif data.startswith("provider:"):
        p = data.split(":", 1)[1]
        if p not in PRICES:
            return
        context.user_data["stage"] = "order_list"
        context.user_data["provider"] = p
        await edit_callback_message(q, 
            f"🟣 <b>{p} DIPILIH</b>\n"
            f"Tarif: <b>{money(PRICES[p])}/PCS</b>\n\n"
            "Kirim daftar nomor dalam satu pesan, satu nomor per baris, "
            "atau unggah file .txt.\n\n"
            "<i>Bot hanya memeriksa format dan perkiraan prefix. "
            "Provider aktual harus dikonfirmasi.</i>\n\n"
            "Ketik /batal untuk membatalkan.",
            parse_mode="HTML", reply_markup=back_keyboard()
        )
    elif data == "topup":
        await edit_callback_message(q, "💳 <b>PILIH NOMINAL TOP UP</b>\\nPilih nominal melalui tombol.",
                                    parse_mode="HTML", reply_markup=topup_keyboard())
    elif data == "balance":
        with db() as c:
            row = c.execute("SELECT balance FROM users WHERE user_id=?", (uid,)).fetchone()
        await edit_callback_message(q, 
            f"💰 <b>SALDO MEMBER</b>\n\n{money(row['balance'] if row else 0)}",
            parse_mode="HTML", reply_markup=main_keyboard()
        )
    elif data == "history":
        with db() as c:
            rows = c.execute(
                "SELECT id, provider, total_pcs, status FROM orders "
                "WHERE user_id=? ORDER BY id DESC LIMIT 8", (uid,)
            ).fetchall()
        if not rows:
            body = "Belum ada transaksi."
        else:
            body = "\n".join(
                f"#{r['id']} • {r['provider']} • {r['total_pcs']} PCS • {r['status']}"
                for r in rows
            )
        await edit_callback_message(q, 
            "📊 <b>RIWAYAT TRANSAKSI</b>\n\n" + body,
            parse_mode="HTML", reply_markup=main_keyboard()
        )
    elif data == "guide":
        await edit_callback_message(q, 
            "ℹ️ <b>PANDUAN</b>\n\n"
            "1. Pilih REGISTRASI dan provider.\n"
            "2. Kirim nomor satu per baris.\n"
            "3. Tunggu admin menyetujui dan memproses.\n"
            "4. Saldo hanya dipotong untuk hasil sukses yang dicatat admin.\n"
            "5. Nomor gagal/pending tidak dikenai biaya.\n\n"
            "Jangan kirim NIK, foto KTP, selfie, atau data biometrik.",
            parse_mode="HTML", reply_markup=main_keyboard()
        )
    elif data.startswith("adm_"):
        await admin_callback(update, context)


def normalize_phone(s):
    s = re.sub(r"[^\d+]", "", s.strip())
    if s.startswith("+62"):
        s = "0" + s[3:]
    elif s.startswith("62"):
        s = "0" + s[2:]
    return s


def detect_provider(phone):
    for provider, prefixes in PREFIXES.items():
        if phone.startswith(prefixes):
            return provider
    return "TIDAK DIKENAL"


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    stage = context.user_data.get("stage")
    raw = update.message.text.strip()

    if raw == "/batal":
        context.user_data.clear()
        await update.message.reply_text("Proses dibatalkan.", reply_markup=main_keyboard())
        return

    if stage == "topup_amount":
        try:
            amount = int(raw.replace(".", "").replace(",", ""))
            if amount < 10000:
                raise ValueError
        except ValueError:
            await update.message.reply_text("Nominal tidak valid. Minimal Rp10.000. Contoh: 100000")
            return
        with db() as c:
            cur = c.execute(
                "INSERT INTO topups(user_id, amount, status, created_at) VALUES(?,?,?,?)",
                (uid, amount, "MENUNGGU PEMBAYARAN", datetime.now().isoformat(timespec="seconds"))
            )
            tid = cur.lastrowid
        context.user_data["stage"] = "topup_proof"
        context.user_data["topup_id"] = tid
        payment_caption = (
            f"💳 <b>TOP UP BIOMETRIK DSE</b>\\n"
            f"Nominal: <b>{money(amount)}</b>\\n\\n"
            f"Silakan lakukan top up sesuai nominal dan kirim bukti transfer di chat ini.\\n\\n"
            f"QRIS terlampir atau DANA: <code>089673476666</code>."
        )
        qr_path = os.path.join(BASE_DIR, "qris_dse_store.jpg")
        if os.path.isfile(qr_path):
            with open(qr_path, "rb") as qr_file:
                await update.message.reply_photo(
                    photo=qr_file, caption=payment_caption, parse_mode="HTML"
                )
        else:
            await update.message.reply_text(payment_caption, parse_mode="HTML")
        await update.message.reply_text(
            "⬆️ Silakan bayar sesuai nominal, lalu kirim bukti pembayaran berupa foto.",
            reply_markup=main_keyboard()
        )
        for aid in ADMIN_IDS:
            try:
                await context.bot.send_message(
                    aid, f"💳 TOP UP BARU #{tid}\nUser: {uid}\nNominal: {money(amount)}\n"
                    "Verifikasi pembayaran sebelum menyetujui."
                )
            except Exception:
                log.exception("Cannot notify admin")
        return

    if stage == "admin_topup_amount" and is_admin(uid):
        try:
            amount = int(raw.replace(".", "").replace(",", "").replace("Rp", "").strip())
            if amount <= 0:
                raise ValueError
        except ValueError:
            await update.message.reply_text("Nominal tidak valid. Masukkan angka, contoh 50000.")
            return
        tid = context.user_data.get("admin_topup_amount_id")
        with db() as c:
            topup = c.execute("SELECT * FROM topups WHERE id=?", (tid,)).fetchone()
        if not topup or topup["status"] == "DISETUJUI":
            await update.message.reply_text("Top up tidak ditemukan atau sudah disetujui.")
            context.user_data.clear()
            return
        context.user_data["confirm_topup_amount"] = amount
        context.user_data["confirm_topup_id"] = tid
        await update.message.reply_text(
            f"Konfirmasi penambahan saldo member {topup['user_id']} sebesar {money(amount)}?",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("✅ KONFIRMASI TAMBAH SALDO", callback_data=f"adm_credit_confirm:{tid}")
            ]])
        )
        context.user_data.pop("stage", None)
        return

    if stage in ("order_list", "order_list_auto"):
        await create_order_from_lines(update, context, raw.splitlines())
        return

    await update.message.reply_text("Pilih menu terlebih dahulu dengan /start.")


async def handle_payment_proof(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("stage") != "topup_proof":
        await update.message.reply_text("Tidak ada top up yang menunggu bukti. Pilih TOP UP SALDO terlebih dahulu.")
        return
    tid = context.user_data.get("topup_id")
    photo = update.message.photo[-1]
    with db() as c:
        topup = c.execute("SELECT * FROM topups WHERE id=? AND user_id=?",
                          (tid, update.effective_user.id)).fetchone()
        if not topup:
            await update.message.reply_text("Permintaan top up tidak ditemukan. Hubungi admin.")
            return
        c.execute("UPDATE topups SET proof_file_id=?, status=? WHERE id=?",
                  (photo.file_id, "MENUNGGU VERIFIKASI ADMIN", tid))
    context.user_data.pop("stage", None)
    context.user_data.pop("topup_id", None)
    await update.message.reply_text(
        f"📨 Bukti pembayaran top up <b>#{tid}</b> sudah dikirim ke admin.\\n"
        "Saldo belum bertambah sampai pembayaran diverifikasi.",
        parse_mode="HTML", reply_markup=main_keyboard()
    )
    for aid in ADMIN_IDS:
        try:
            await context.bot.send_photo(
                chat_id=aid, photo=photo.file_id,
                caption=(f"💳 BUKTI TOP UP #{tid}\\n"
                         f"User: {update.effective_user.id}\\n"
                         f"Nominal permintaan: {money(topup['amount'])}\\n"
                         f"Periksa transaksi masuk di aplikasi QRIS/DANA. "
                         f"Jika valid, tekan tombol persetujuan."),
                reply_markup=admin_topup_keyboard(tid)
            )
        except Exception:
            log.exception("Cannot forward topup proof to admin")


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("stage") not in ("order_list", "order_list_auto"):
        await update.message.reply_text("Pilih KIRIM LIST atau REGISTRASI terlebih dahulu melalui /start.")
        return
    doc = update.message.document
    if not doc.file_name.lower().endswith(".txt"):
        await update.message.reply_text("Mohon unggah file .txt.")
        return
    f = await context.bot.get_file(doc.file_id)
    content = (await f.download_as_bytearray()).decode("utf-8", errors="ignore")
    await create_order_from_lines(update, context, content.splitlines())


async def create_order_from_lines(update, context, lines):
    uid = update.effective_user.id
    mode = context.user_data.get("stage")
    selected_provider = context.user_data.get("provider")
    auto_mode = mode == "order_list_auto"

    # Format: nomor HP + spasi + tepat 4 digit terakhir ICCID.
    records, invalid, seen = [], [], set()
    for line in lines:
        raw = line.strip()
        if not raw:
            continue
        parts = raw.split()
        if len(parts) != 2 or not re.fullmatch(r"\d{4}", parts[1]):
            invalid.append(raw)
            continue
        phone = normalize_phone(parts[0])
        suffix = parts[1]
        if not re.fullmatch(r"08\d{8,11}", phone):
            invalid.append(raw)
            continue
        if phone in seen:
            invalid.append(raw + " (nomor duplikat)")
            continue
        seen.add(phone)
        records.append((phone, suffix))

    if not records:
        await update.message.reply_text(
            "❌ Belum ada data valid. Gunakan format satu baris:\n"
            "<code>087865834950 2293</code>\n"
            "Nomor HP diikuti spasi dan tepat 4 digit terakhir ICCID.",
            parse_mode="HTML"
        )
        return

    groups, unavailable, unknown = {}, [], []
    for phone, suffix in records:
        detected = detect_provider(phone)
        if detected == "TELKOMSEL":
            unavailable.append((phone, suffix))
        elif detected not in PRICES:
            unknown.append((phone, suffix, detected))
        elif auto_mode:
            groups.setdefault(detected, []).append((phone, suffix))
        elif detected == selected_provider:
            groups.setdefault(selected_provider, []).append((phone, suffix))
        else:
            unknown.append((phone, suffix, f"Prefix terdeteksi {detected}, berbeda dari pilihan {selected_provider}"))

    if not auto_mode and selected_provider not in PRICES:
        await update.message.reply_text("Provider pilihan tidak valid. Mulai lagi dengan /start.")
        context.user_data.clear()
        return

    if not groups:
        context.user_data.clear()
        await update.message.reply_text(
            "Tidak ada nomor dari provider berbayar yang tersedia. "
            "Telkomsel sedang kosong dan prefix tidak dikenal perlu diperiksa manual."
        )
        return

    created = []
    with db() as c:
        for provider, provider_records in groups.items():
            numbers = [phone for phone, _ in provider_records]
            total = len(provider_records) * PRICES[provider]
            cur = c.execute(
                "INSERT INTO orders(user_id, provider, numbers, total_pcs, unit_price, status, created_at, iccid_suffixes) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (uid, provider, "\n".join(numbers), len(provider_records), PRICES[provider],
                 "MENUNGGU PERSETUJUAN ADMIN", datetime.now().isoformat(timespec="seconds"),
                 "\n".join(f"{phone}|{suffix}" for phone, suffix in provider_records))
            )
            created.append((cur.lastrowid, provider, provider_records, total))

    context.user_data.clear()
    report = ["📦 <b>ESTIMASI PESANAN</b>"]
    total_pcs = total_cost = 0
    for oid, provider, provider_records, total in created:
        total_pcs += len(provider_records)
        total_cost += total
        report.append(f"• {provider}: {len(provider_records)} PCS — {money(total)}")
    report.extend([f"Total: <b>{total_pcs} PCS</b>", f"Estimasi transfer: <b>{money(total_cost)}</b>"])
    if unavailable:
        report.append(f"Telkomsel kosong: {len(unavailable)} nomor.")
    if unknown:
        report.append(f"Prefix perlu dicek: {len(unknown)} nomor.")
    if invalid:
        report.append(f"Baris tidak valid: {len(invalid)}.")

    # Buat permintaan top up tepat sebesar estimasi seluruh provider.
    # Pembayaran tetap menunggu pemeriksaan admin; tidak ada saldo yang ditambahkan otomatis.
    with db() as c:
        topup_cur = c.execute(
            "INSERT INTO topups(user_id, amount, status, created_at) VALUES(?,?,?,?)",
            (uid, total_cost, "MENUNGGU PEMBAYARAN", datetime.now().isoformat(timespec="seconds"))
        )
        topup_id = topup_cur.lastrowid

    context.user_data["stage"] = "topup_proof"
    context.user_data["topup_id"] = topup_id

    report.extend([
        "",
        f"Silakan transfer <b>{money(total_cost)}</b> sesuai estimasi.",
        "Setelah transfer, kirim foto bukti dan tulis nominal transfer pada pesan."
    ])
    await update.message.reply_text("\\n".join(report), parse_mode="HTML")

    payment_caption = (
        f"💳 <b>BIOMETRIK DSE</b>\\n"
        f"Silakan transfer: <b>{money(total_cost)}</b>\\n"
        f"QRIS terlampir atau DANA <code>089673476666</code>.\\n\\n"
        f"Kirim foto bukti transfer dan tulis nominalnya."
    )
    qr_path = os.path.join(BASE_DIR, "qris_dse_store.jpg")
    if os.path.isfile(qr_path):
        with open(qr_path, "rb") as qr_file:
            await update.message.reply_photo(photo=qr_file, caption=payment_caption, parse_mode="HTML")
    else:
        await update.message.reply_text(payment_caption, parse_mode="HTML")

    for aid in ADMIN_IDS:
        try:
            await context.bot.send_message(
                aid,
                f"💳 PERMINTAAN PEMBAYARAN PESANAN #{topup_id}\\n"
                f"User: {uid}\\nNominal estimasi: {money(total_cost)}\\n"
                f"Order IDs: {', '.join(str(x[0]) for x in created)}\\n"
                "Tunggu bukti lalu verifikasi transaksi masuk sebelum menyetujui top up."
            )
        except Exception:
            log.exception("Cannot notify admin about order top-up")



async def admin_callback(update, context):
    q = update.callback_query
    uid = q.from_user.id
    if not is_admin(uid):
        await q.answer("Khusus admin.", show_alert=True)
        return
    action, id_s = q.data.split(":", 1)
    item_id = int(id_s)

    if action in ("adm_topup", "adm_topup_reject"):
        with db() as c:
            topup = c.execute("SELECT * FROM topups WHERE id=?", (item_id,)).fetchone()
            if not topup:
                await q.answer("Top up tidak ditemukan.", show_alert=True)
                return
            if action == "adm_topup_reject":
                if topup["status"] == "DISETUJUI":
                    await q.answer("Top up sudah disetujui.", show_alert=True)
                    return
                c.execute("UPDATE topups SET status=? WHERE id=?",
                          ("DITOLAK ADMIN", item_id))
                await q.edit_message_caption(
                    caption=f"❌ TOP UP #{item_id} ditolak admin.",
                    reply_markup=None
                )
                await context.bot.send_message(
                    topup["user_id"],
                    f"❌ Top up #{item_id} belum disetujui. Silakan hubungi admin."
                )
                return

            if topup["status"] == "DISETUJUI":
                await q.answer("Top up ini sudah disetujui.", show_alert=True)
                return
            context.user_data["admin_topup_amount_id"] = item_id
            context.user_data["stage"] = "admin_topup_amount"
            await q.answer()
            await q.message.reply_text(
                f"Masukkan nominal saldo yang benar-benar diterima untuk top up #{item_id}.\\n"
                f"Nominal permintaan member: {money(topup['amount'])}.\\n"
                "Ketik angka saja, contoh: 50000. Periksa transaksi asli sebelum melanjutkan.",
                reply_markup=back_keyboard()
            )
            return

    if action == "adm_credit_confirm":
        with db() as c:
            topup = c.execute("SELECT * FROM topups WHERE id=?", (item_id,)).fetchone()
            if not topup:
                await q.answer("Top up tidak ditemukan.", show_alert=True)
                return
            amount = context.user_data.get("confirm_topup_amount")
            pending_id = context.user_data.get("confirm_topup_id")
            if not amount or pending_id != item_id:
                await q.answer("Nominal konfirmasi tidak ditemukan. Ulangi persetujuan.", show_alert=True)
                return
            if topup["status"] == "DISETUJUI":
                await q.answer("Sudah pernah dikreditkan.", show_alert=True)
                return
            ref = f"topup-{item_id}"
            exists = c.execute(
                "SELECT 1 FROM ledger WHERE kind='TOPUP_CREDIT' AND reference=?", (ref,)
            ).fetchone()
            if exists:
                await q.answer("Saldo top up ini sudah pernah ditambahkan.", show_alert=True)
                return
            c.execute(
                "INSERT INTO ledger(user_id, amount, kind, reference, created_at) VALUES(?,?,?,?,?)",
                (topup["user_id"], amount, "TOPUP_CREDIT", ref, datetime.now().isoformat(timespec="seconds"))
            )
            c.execute("UPDATE users SET balance=balance+? WHERE user_id=?",
                      (amount, topup["user_id"]))
            c.execute("UPDATE topups SET amount=?, status=? WHERE id=?",
                      (amount, "DISETUJUI", item_id))
            balance = c.execute("SELECT balance FROM users WHERE user_id=?",
                                (topup["user_id"],)).fetchone()["balance"]
        context.user_data.pop("confirm_topup_amount", None)
        context.user_data.pop("confirm_topup_id", None)
        await q.edit_message_text(f"✅ Top up #{item_id} disetujui. Saldo ditambah {money(amount)}.")
        await context.bot.send_message(
            topup["user_id"],
            f"✅ Pembayaran terverifikasi. Saldo bertambah {money(amount)}.\\n"
            f"Saldo sekarang: {money(balance)}.\\n\\n"
            "📦 ORDERAN ANDA SEDANG DIPROSES. Mohon menunggu hasil dari admin."
        )
        with db() as c:
            pending_orders = c.execute(
                "SELECT * FROM orders WHERE user_id=? AND status='MENUNGGU PERSETUJUAN ADMIN' ORDER BY id DESC LIMIT 10",
                (topup["user_id"],)
            ).fetchall()
        for order in pending_orders:
            admin_text = (
                f"📥 <b>PESANAN MENUNGGU PERSETUJUAN</b>\\n"
                f"Order: #{order['id']}\\nMember: {topup['user_id']}\\n"
                f"Provider: {order['provider']}\\nPCS: {order['total_pcs']}\\n"
                f"Tarif: {money(order['unit_price'])}/PCS\\n"
                f"Estimasi: {money(order['total_pcs'] * order['unit_price'])}\\n"
                "Pembayaran top up sudah diverifikasi admin."
            )
            for aid in ADMIN_IDS:
                await context.bot.send_message(
                    aid, admin_text, parse_mode="HTML",
                    reply_markup=admin_order_keyboard(order["id"])
                )
        return

    if action in ("adm_mark_success", "adm_mark_fail"):
        parts = q.data.split(":", 2)
        oid = int(parts[1])
        phone = parts[2]
        status = "SUKSES" if action == "adm_mark_success" else "GAGAL"
        with db() as c:
            order = c.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            if not order or phone not in set(order["numbers"].splitlines()):
                await q.answer("Nomor/pesanan tidak ditemukan.", show_alert=True)
                return
            reason = "Tidak berhasil diproses" if status == "GAGAL" else ""
            updated = c.execute(
                "UPDATE results SET status=?, reason=? WHERE order_id=? AND phone=?",
                (status, reason, oid, phone)
            ).rowcount
            if not updated:
                c.execute(
                    "INSERT INTO results(order_id,phone,status,reason) VALUES(?,?,?,?)",
                    (oid, phone, status, reason)
                )
            rows = c.execute("SELECT phone,status FROM results WHERE order_id=?", (oid,)).fetchall()
        statuses = {r["phone"]: r["status"] for r in rows}
        numbers = order["numbers"].splitlines()
        success_count = sum(1 for n in numbers if statuses.get(n) == "SUKSES")
        fail_count = sum(1 for n in numbers if statuses.get(n) == "GAGAL")
        pending_count = len(numbers) - success_count - fail_count
        await q.answer(f"{phone}: {status}")
        await q.edit_message_text(
            f"🧾 <b>HASIL PESANAN #{oid}</b>\\n"
            f"✅ Sukses: {success_count} | ❌ Gagal: {fail_count} | ⏳ Belum dipilih: {pending_count}\\n\\n"
            "Tekan tombol pada setiap nomor. Nomor gagal tidak akan dipotong saldonya.",
            parse_mode="HTML",
            reply_markup=admin_number_result_keyboard(oid, numbers, statuses)
        )
        return

    if action == "adm_sendresult":
        oid = item_id
        with db() as c:
            order = c.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
            if not order:
                await q.answer("Pesanan tidak ditemukan.", show_alert=True)
                return
            already = c.execute(
                "SELECT 1 FROM ledger WHERE kind='ORDER_CHARGE' AND reference=?",
                (f"order-{oid}",)
            ).fetchone()
            if already:
                await q.answer("Hasil pesanan sudah dikirim dan saldo sudah dipotong.", show_alert=True)
                return
            results = c.execute(
                "SELECT phone,status,reason FROM results WHERE order_id=? ORDER BY id", (oid,)
            ).fetchall()
            success_count = sum(1 for r in results if r["status"] == "SUKSES")
            failed = [r for r in results if r["status"] == "GAGAL"]
            expected_numbers = set(order["numbers"].splitlines())
            result_map = {r["phone"]: r["status"] for r in results}
            if set(result_map) != expected_numbers or any(
                result_map.get(phone) not in ("SUKSES", "GAGAL") for phone in expected_numbers
            ):
                await q.answer("Pilih SUKSES atau GAGAL untuk setiap nomor.", show_alert=True)
                return
            charge = success_count * order["unit_price"]
            member = c.execute("SELECT balance FROM users WHERE user_id=?",
                               (order["user_id"],)).fetchone()
            if not member or member["balance"] < charge:
                await q.answer("Saldo member tidak cukup.", show_alert=True)
                return
            if charge:
                c.execute(
                    "INSERT INTO ledger(user_id, amount, kind, reference, created_at) VALUES(?,?,?,?,?)",
                    (order["user_id"], -charge, "ORDER_CHARGE", f"order-{oid}",
                     datetime.now().isoformat(timespec="seconds"))
                )
                c.execute("UPDATE users SET balance=balance-? WHERE user_id=?",
                          (charge, order["user_id"]))
            c.execute("UPDATE orders SET status=? WHERE id=?", ("SELESAI", oid))
            balance = c.execute("SELECT balance FROM users WHERE user_id=?",
                                (order["user_id"],)).fetchone()["balance"]

        failed_total = len(failed) * order["unit_price"]
        report = (
            f"📋 <b>HASIL PESANAN BIOMETRIK DSE</b>\\n"
            f"✅ Sukses: {success_count} PCS\\n"
            f"❌ Gagal: {len(failed)} PCS\\n"
            f"💰 Saldo terpotong untuk sukses: {money(charge)}\\n"
            f"💳 Saldo gagal tidak dipotong: {money(failed_total)}\\n"
            f"💳 Sisa saldo: {money(balance)}"
        )
        if failed:
            report += "\\n\\n<b>DAFTAR NOMOR GAGAL</b>\\n" + "\\n".join(
                f"• {r['phone']} — {r['reason'] or 'Tidak berhasil diproses'}" for r in failed
            )
            report += "\\n\\nSaldo untuk nomor gagal tidak terpotong dan tetap berada di saldo Anda."
        report += "\\n\\nTerima kasih telah berlangganan BIOMETRIK DSE. 🙏"
        await q.edit_message_text(f"📨 Hasil #{oid} dikirim. Potongan saldo: {money(charge)}.")
        await context.bot.send_message(order["user_id"], report, parse_mode="HTML")
        return

    # Existing order actions.
    oid = item_id
    with db() as c:
        order = c.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        if not order:
            await q.answer("Pesanan tidak ditemukan.", show_alert=True)
            return
        if action == "adm_approve":
            c.execute("UPDATE orders SET status=? WHERE id=? AND status IN (?,?)",
                      ("DISETUJUI ADMIN", oid, "MENUNGGU PERSETUJUAN ADMIN", "MENUNGGU TOP UP"))
            await q.edit_message_text(f"✅ Pesanan #{oid} disetujui.")
        elif action == "adm_process":
            c.execute("UPDATE orders SET status=? WHERE id=? AND status IN (?,?)",
                      ("SEDANG DIPROSES", oid, "DISETUJUI ADMIN", "MENUNGGU PERSETUJUAN ADMIN"))
            await q.edit_message_text(
                f"⚙️ Pesanan #{oid} sedang diproses. Setelah siap, klik INPUT HASIL."
            )
        elif action == "adm_result":
            numbers = order["numbers"].splitlines()
            with db() as c:
                c.execute("DELETE FROM results WHERE order_id=?", (oid,))
                for phone in numbers:
                    c.execute(
                        "INSERT INTO results(order_id,phone,status,reason) VALUES(?,?,?,?)",
                        (oid, phone, "MENUNGGU", "")
                    )
            await q.edit_message_text(
                f"🧾 <b>PILIH HASIL PESANAN #{oid}</b>\\n"
                "Admin cukup menekan tombol SUKSES atau GAGAL pada setiap nomor.\\n"
                "Nomor GAGAL tidak akan dikenakan potongan saldo.",
                parse_mode="HTML",
                reply_markup=admin_number_result_keyboard(oid, numbers)
            )


async def admin_result_text(update, context):
    uid = update.effective_user.id
    oid = context.user_data.get("admin_result_order")
    if not oid or not is_admin(uid):
        return False
    entries = []
    for line in update.message.text.splitlines():
        line = line.strip()
        if line.upper().startswith("SUKSES "):
            phone = normalize_phone(line.split(maxsplit=1)[1])
            entries.append((phone, "SUKSES", ""))
        elif line.upper().startswith("GAGAL "):
            payload = line.split(maxsplit=1)[1]
            parts = payload.split("|", 1)
            phone = normalize_phone(parts[0])
            reason = parts[1].strip() if len(parts) > 1 else ""
            if not reason:
                await update.message.reply_text(f"Alasan gagal wajib diisi: {phone}")
                return True
            entries.append((phone, "GAGAL", reason))

    if not entries:
        await update.message.reply_text("Format tidak terbaca. Gunakan SUKSES nomor atau GAGAL nomor | alasan.")
        return True

    with db() as c:
        order = c.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        if not order:
            await update.message.reply_text("Pesanan tidak ditemukan.")
            context.user_data.pop("admin_result_order", None)
            return True
        allowed = set(order["numbers"].splitlines())
        submitted = [e[0] for e in entries]
        if len(submitted) != len(set(submitted)):
            await update.message.reply_text("Ada nomor duplikat dalam hasil. Periksa ulang.")
            return True
        unknown = set(submitted) - allowed
        missing = allowed - set(submitted)
        if unknown or missing:
            msg = []
            if unknown:
                msg.append("Nomor tidak ada di pesanan: " + ", ".join(sorted(unknown)))
            if missing:
                msg.append("Nomor belum diberi hasil: " + ", ".join(sorted(missing)))
            await update.message.reply_text("\\n".join(msg))
            return True

        c.execute("DELETE FROM results WHERE order_id=?", (oid,))
        for phone, status, reason in entries:
            c.execute(
                "INSERT INTO results(order_id, phone, status, reason) VALUES(?,?,?,?)",
                (oid, phone, status, reason)
            )
        success_count = sum(1 for _, status, _ in entries if status == "SUKSES")
        failed = [(p, r) for p, status, r in entries if status == "GAGAL"]
        charge = success_count * order["unit_price"]
        member = c.execute("SELECT balance FROM users WHERE user_id=?",
                           (order["user_id"],)).fetchone()
        balance = member["balance"] if member else 0

    context.user_data.pop("admin_result_order", None)
    preview = (
        f"🧾 <b>PERIKSA HASIL PESANAN #{oid}</b>\\n"
        f"✅ Sukses: {success_count} PCS\\n"
        f"❌ Gagal: {len(failed)} PCS\\n"
        f"💸 Potongan jika dikirim: {money(charge)}\\n"
        f"💳 Saldo member saat ini: {money(balance)}"
    )
    if failed:
        preview += "\\n\\n<b>DAFTAR GAGAL</b>\\n" + "\\n".join(
            f"• {p} — {reason}" for p, reason in failed
        )
    preview += "\\n\\nPeriksa data. Klik KIRIM HASIL KE MEMBER untuk mengirim dan memotong saldo sukses."
    await update.message.reply_text(
        preview, parse_mode="HTML", reply_markup=admin_send_result_keyboard(oid)
    )
    return True


async def admin_commands(update, context):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Khusus admin.")
        return
    if not context.args:
        await update.message.reply_text("Gunakan /hasil ID_PESANAN")
        return
    try:
        oid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("ID tidak valid.")
        return
    context.user_data["admin_result_order"] = oid
    await update.message.reply_text(
        f"Input hasil pesanan #{oid} dengan format:\n"
        "SUKSES 081234567890\nGAGAL 085123456789 | ICCID tidak cocok"
    )


async def text_router(update, context):
    if await admin_result_text(update, context):
        return
    await handle_text(update, context)


def main():
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN belum diatur. Isi environment variable BOT_TOKEN.")
    if not ADMIN_IDS:
        raise SystemExit("ADMIN_IDS belum diatur. Isi ID Telegram admin.")
    init_db()
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("hasil", admin_commands))
    app.add_handler(CommandHandler("topup_ok", admin_commands))
    app.add_handler(CallbackQueryHandler(menu_callback))
    app.add_handler(MessageHandler(filters.PHOTO, handle_payment_proof))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_router))
    log.info("BIOMETRIK DSE bot started.")
    app.run_polling()


if __name__ == "__main__":
    main()
