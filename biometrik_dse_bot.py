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
        [InlineKeyboardButton("📋 REGISTRASI", callback_data="register")],
        [InlineKeyboardButton("💳 TOP UP SALDO", callback_data="topup"),
         InlineKeyboardButton("💰 CEK SALDO", callback_data="balance")],
        [InlineKeyboardButton("📊 RIWAYAT", callback_data="history")],
        [InlineKeyboardButton("ℹ️ PANDUAN", callback_data="guide")],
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

    if data == "home":
        with db() as c:
            row = c.execute("SELECT balance FROM users WHERE user_id=?", (uid,)).fetchone()
        bal = row["balance"] if row else 0
        await edit_callback_message(q, 
            f"🤖 <b>BIOMETRIK DSE</b>\n━━━━━━━━━━━━━━━━━━\n"
            f"💰 Saldo: <b>{money(bal)}</b>\n\nPilih layanan:",
            parse_mode="HTML", reply_markup=main_keyboard()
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
            parse_mode="HTML"
        )
    elif data == "topup":
        context.user_data["stage"] = "topup_amount"
        await edit_callback_message(q, 
            "💳 <b>TOP UP SALDO BIOMETRIK DSE</b>\n\n"
            "Masukkan nominal top up (minimal Rp10.000), contoh: <code>100000</code>.\n"
            "Setelah itu bot menampilkan QRIS DSE STORE dan nomor DANA.\n"
            "Pembayaran diverifikasi admin setelah bukti dikirim.",
            parse_mode="HTML"
        )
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
            f"💳 <b>INSTRUKSI PEMBAYARAN TOP UP</b>\\n"
            f"━━━━━━━━━━━━━━━━━━\\n"
            f"🧾 ID Top Up: <b>#{tid}</b>\\n"
            f"💰 Nominal: <b>{money(amount)}</b>\\n\\n"
            f"<b>METODE 1 — QRIS</b>\\n"
            f"Scan QRIS DSE STORE pada gambar ini. Masukkan nominal tepat: <b>{money(amount)}</b>.\\n\\n"
            f"<b>METODE 2 — DANA</b>\\n"
            f"Transfer ke nomor: <code>089673476666</code>\\n"
            f"Atas nama penerima sesuai aplikasi DANA. Pastikan nama penerima benar sebelum transfer.\\n\\n"
            f"📸 Setelah membayar, kirim screenshot/foto bukti pembayaran di chat ini.\\n"
            f"Saldo baru ditambahkan setelah admin memeriksa dan menyetujui pembayaran."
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

    if stage == "order_list":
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
                         f"Nominal: {money(topup['amount'])}\\n"
                         f"Periksa transaksi di aplikasi QRIS/DANA. "
                         f"Jika valid, setujui dengan /topup_ok {tid}")
            )
        except Exception:
            log.exception("Cannot forward topup proof to admin")


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.get("stage") != "order_list":
        await update.message.reply_text("Pilih REGISTRASI terlebih dahulu melalui /start.")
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
    provider = context.user_data.get("provider")
    if provider not in PRICES:
        await update.message.reply_text("Provider tidak valid. Mulai lagi dengan /start.")
        context.user_data.clear()
        return
    numbers, invalid = [], []
    seen = set()
    for line in lines:
        if not line.strip():
            continue
        phone = normalize_phone(line)
        if not re.fullmatch(r"08\d{8,11}", phone):
            invalid.append(line.strip())
        elif phone not in seen:
            seen.add(phone)
            numbers.append(phone)
    if not numbers:
        await update.message.reply_text(
            "Tidak ada nomor dengan format valid. Periksa file/pesan lalu kirim ulang."
        )
        return

    mismatches = [(n, detect_provider(n)) for n in numbers if detect_provider(n) != provider]
    total = len(numbers) * PRICES[provider]
    with db() as c:
        cur = c.execute(
            "INSERT INTO orders(user_id, provider, numbers, total_pcs, unit_price, status, created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (uid, provider, "\n".join(numbers), len(numbers), PRICES[provider],
             "MENUNGGU PERSETUJUAN ADMIN", datetime.now().isoformat(timespec="seconds"))
        )
        oid = cur.lastrowid
    context.user_data.clear()
    mismatch_text = "\n".join(f"• {n} → terdeteksi {p}" for n, p in mismatches[:15])
    msg = (
        f"📦 <b>PESANAN #{oid} DITERIMA</b>\n━━━━━━━━━━━━━━━━━━\n"
        f"Provider dipilih: <b>{provider}</b>\n"
        f"Nomor valid: <b>{len(numbers)} PCS</b>\n"
        f"Tarif: <b>{money(PRICES[provider])}/PCS</b>\n"
        f"Estimasi: <b>{money(total)}</b>\n"
        f"Format tidak valid: <b>{len(invalid)}</b>\n"
        f"Prefix berbeda/tidak dikenal: <b>{len(mismatches)}</b>\n\n"
        "Status: 🟡 MENUNGGU ADMIN\n"
        "Saldo belum dipotong. Estimasi bukan tagihan final."
    )
    if mismatch_text:
        msg += "\n\n⚠️ <b>Perlu pemeriksaan provider:</b>\n" + mismatch_text
    await update.message.reply_text(msg, parse_mode="HTML", reply_markup=main_keyboard())
    for aid in ADMIN_IDS:
        try:
            await context.bot.send_message(
                aid,
                f"📥 PESANAN BARU #{oid}\nUser: {uid}\nProvider: {provider}\n"
                f"Jumlah: {len(numbers)} PCS\nEstimasi: {money(total)}\n"
                f"Prefix perlu dicek: {len(mismatches)}\n"
                f"Nomor:\n" + "\n".join(numbers[:50]),
                reply_markup=admin_order_keyboard(oid)
            )
        except Exception:
            log.exception("Cannot notify admin")


async def admin_callback(update, context):
    q = update.callback_query
    uid = q.from_user.id
    if not is_admin(uid):
        await q.answer("Khusus admin.", show_alert=True)
        return
    action, oid_s = q.data.split(":", 1)
    oid = int(oid_s)
    with db() as c:
        order = c.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        if not order:
            await q.answer("Pesanan tidak ditemukan.", show_alert=True)
            return
        if action == "adm_approve":
            member = c.execute("SELECT balance FROM users WHERE user_id=?",
                               (order["user_id"],)).fetchone()
            required = order["total_pcs"] * order["unit_price"]
            if not member or member["balance"] < required:
                await q.answer("Saldo member belum cukup untuk estimasi seluruh pesanan.", show_alert=True)
                await q.message.reply_text(
                    f"⚠️ Pesanan #{oid} belum disetujui. Estimasi {money(required)}, "
                    f"saldo member {money(member['balance'] if member else 0)}."
                )
                return
            c.execute("UPDATE orders SET status=? WHERE id=? AND status=?",
                      ("DISETUJUI ADMIN", oid, "MENUNGGU PERSETUJUAN ADMIN"))
            await q.edit_message_text(f"✅ Pesanan #{oid} disetujui. Lanjutkan proses jika siap.")
        elif action == "adm_process":
            c.execute("UPDATE orders SET status=? WHERE id=? AND status IN (?,?)",
                      ("SEDANG DIPROSES", oid, "DISETUJUI ADMIN", "MENUNGGU PERSETUJUAN ADMIN"))
            await q.edit_message_text(
                f"⚙️ Pesanan #{oid} ditandai SEDANG DIPROSES.\n"
                f"Gunakan perintah /hasil {oid} untuk memasukkan hasil."
            )
        elif action == "adm_result":
            context.user_data["admin_result_order"] = oid
            await q.edit_message_text(
                f"🧾 INPUT HASIL PESANAN #{oid}\n\n"
                f"Kirim hasil dengan format:\n"
                f"<code>SUKSES 081234567890\nGAGAL 085123456789 | Nomor tidak valid</code>\n\n"
                f"Satu nomor per baris. Hanya hasil yang benar-benar dikonfirmasi.",
                parse_mode="HTML"
            )


async def admin_result_text(update, context):
    uid = update.effective_user.id
    oid = context.user_data.get("admin_result_order")
    if not oid or not is_admin(uid):
        return False
    entries = []
    for line in update.message.text.splitlines():
        if line.upper().startswith("SUKSES "):
            phone = normalize_phone(line.split(maxsplit=1)[1])
            entries.append((phone, "SUKSES", ""))
        elif line.upper().startswith("GAGAL "):
            payload = line.split(maxsplit=1)[1]
            parts = payload.split("|", 1)
            phone = normalize_phone(parts[0])
            reason = parts[1].strip() if len(parts) > 1 else "Alasan belum diisi"
            entries.append((phone, "GAGAL", reason))
    if not entries:
        await update.message.reply_text("Format tidak terbaca. Periksa contoh format yang diberikan.")
        return True

    charged = 0
    with db() as c:
        order = c.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        if not order:
            await update.message.reply_text("Pesanan tidak ditemukan.")
            context.user_data.pop("admin_result_order", None)
            return True
        allowed = set(order["numbers"].splitlines())
        for phone, status, reason in entries:
            if phone not in allowed:
                continue
            c.execute(
                "INSERT OR IGNORE INTO results(order_id, phone, status, reason) VALUES(?,?,?,?)",
                (oid, phone, status, reason)
            )
        success_count = c.execute(
            "SELECT COUNT(*) n FROM results WHERE order_id=? AND status='SUKSES'", (oid,)
        ).fetchone()["n"]
        failed_count = c.execute(
            "SELECT COUNT(*) n FROM results WHERE order_id=? AND status='GAGAL'", (oid,)
        ).fetchone()["n"]
        charge = success_count * order["unit_price"]
        # Charge once only, after all result entries have been entered.
        ref = f"order-{oid}"
        existing = c.execute("SELECT 1 FROM ledger WHERE kind='ORDER_CHARGE' AND reference=?", (ref,)).fetchone()
        if not existing and success_count:
            member = c.execute("SELECT balance FROM users WHERE user_id=?",
                               (order["user_id"],)).fetchone()
            if member and member["balance"] >= charge:
                c.execute(
                    "INSERT INTO ledger(user_id, amount, kind, reference, created_at) VALUES(?,?,?,?,?)",
                    (order["user_id"], -charge, "ORDER_CHARGE", ref, datetime.now().isoformat(timespec="seconds"))
                )
                c.execute("UPDATE users SET balance=balance-? WHERE user_id=?", (charge, order["user_id"]))
            else:
                c.execute("UPDATE orders SET status=? WHERE id=?",
                          ("HASIL DICATAT — SALDO KURANG", oid))
                await update.message.reply_text(
                    f"⚠️ Hasil tersimpan, tetapi saldo tidak cukup untuk memotong {money(charge)}. "
                    "Hubungi admin untuk penyelesaian saldo."
                )
                context.user_data.pop("admin_result_order", None)
                return True
        c.execute("UPDATE orders SET status=? WHERE id=?", ("HASIL DICATAT", oid))
        failures = c.execute(
            "SELECT phone, reason FROM results WHERE order_id=? AND status='GAGAL'", (oid,)
        ).fetchall()
    context.user_data.pop("admin_result_order", None)
    report = (
        f"📊 HASIL PESANAN #{oid}\n"
        f"✅ Sukses: {success_count} PCS\n"
        f"❌ Gagal: {failed_count} PCS\n"
        f"💸 Tagihan sukses: {money(charge)}\n"
        "Saldo dipotong hanya untuk hasil sukses."
    )
    if failures:
        report += "\n\nDaftar gagal:\n" + "\n".join(
            f"• {r['phone']} — {r['reason']}" for r in failures
        )
    await update.message.reply_text("Admin: hasil disimpan.\n\n" + report)
    try:
        await context.bot.send_message(order["user_id"], report)
    except Exception:
        log.exception("Cannot send result to member")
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
