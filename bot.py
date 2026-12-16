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
Admin tambah saldo: /tambahsaldo USER_ID NOMINAL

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
DB_PATH = os.getenv("DB_PATH", "biometrik_dse.sqlite3")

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
    ])


def admin_result_keyboard(order_id):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("❌ INPUT NOMOR GAGAL", callback_data=f"adm_failed:{order_id}")],
        [InlineKeyboardButton("✅ SELESAI — SISANYA SUKSES", callback_data=f"adm_success:{order_id}")],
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
    poster_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "biometrik_dse_menu.png")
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


async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    data = q.data

    if data == "home":
        with db() as c:
            row = c.execute("SELECT balance FROM users WHERE user_id=?", (uid,)).fetchone()
        bal = row["balance"] if row else 0
        await q.edit_message_text(
            f"🤖 <b>BIOMETRIK DSE</b>\n━━━━━━━━━━━━━━━━━━\n"
            f"💰 Saldo: <b>{money(bal)}</b>\n\nPilih layanan:",
            parse_mode="HTML", reply_markup=main_keyboard()
        )
    elif data == "register":
        await q.edit_message_text(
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
        await q.edit_message_text(
            f"<b><i>✦ PROVIDER {p} DIPILIH ✦</i></b>\n"
            f"<b>💎 TARIF  {money(PRICES[p])} / PCS</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "<b>📥 KIRIM DAFTAR NOMOR</b>\n"
            "<i>Masukkan nomor HP + 4 digit terakhir ICCID.</i>\n\n"
            "<b>CONTOH FORMAT</b>\n"
            "<code>085712345678 1234</code>\n"
            "<code>089512345678 5678</code>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "<b>✓ Satu nomor setiap baris</b>\n"
            "<b>✓ ICCID wajib 4 digit</b>\n"
            "<b>✓ Nomor tidak boleh duplikat</b>\n\n"
            "<b>⚠️ DATA SALAH AKAN DITOLAK</b>\n"
            "<i>Ini pemeriksaan format, bukan verifikasi operator.</i>\n"
            "<i>Ketik /batal untuk membatalkan.</i>",
            parse_mode="HTML"
        )
    elif data == "topup":
        context.user_data["stage"] = "topup_amount"
        await q.edit_message_text(
            "💳 <b>TOP UP SALDO</b>\n\n"
            "Ketik nominal top up dalam angka, contoh: <code>100000</code>.\n"
            "Pembayaran akan menunggu verifikasi admin. "
            "Auto-detect QRIS/payment gateway belum diaktifkan.",
            parse_mode="HTML"
        )
    elif data == "balance":
        with db() as c:
            row = c.execute("SELECT balance FROM users WHERE user_id=?", (uid,)).fetchone()
        await q.edit_message_text(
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
        await q.edit_message_text(
            "📊 <b>RIWAYAT TRANSAKSI</b>\n\n" + body,
            parse_mode="HTML", reply_markup=main_keyboard()
        )
    elif data == "guide":
        await q.edit_message_text(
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
        context.user_data.clear()
        await update.message.reply_text(
            f"🧾 Permintaan top up <b>#{tid}</b> dibuat.\n"
            f"Nominal: <b>{money(amount)}</b>\n\n"
            "Silakan lakukan pembayaran melalui instruksi admin, lalu kirim bukti pembayaran.",
            parse_mode="HTML", reply_markup=main_keyboard()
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
    """Tahap 3: validasi format nomor + 4 digit ICCID.

    ICCID hanya diperiksa bentuknya dan tidak disimpan ke database.
    """
    uid = update.effective_user.id
    provider = context.user_data.get("provider")
    if provider not in PRICES:
        await update.message.reply_text(
            "<b><i>Provider tidak valid. Silakan mulai kembali dengan /start.</i></b>",
            parse_mode="HTML",
        )
        context.user_data.clear()
        return

    numbers = []
    invalid = []
    duplicates = []
    seen = set()

    for line_no, line in enumerate(lines, start=1):
        raw_line = line.strip()
        if not raw_line:
            continue
        # Format yang diterima: nomor HP, spasi, lalu tepat 4 digit ICCID.
        parts = raw_line.split()
        if len(parts) != 2:
            invalid.append((line_no, raw_line))
            continue
        phone = normalize_phone(parts[0])
        iccid_last4 = parts[1]
        if not re.fullmatch(r"08\d{8,11}", phone) or not re.fullmatch(r"\d{4}", iccid_last4):
            invalid.append((line_no, raw_line))
            continue
        if phone in seen:
            duplicates.append((line_no, phone))
            continue
        seen.add(phone)
        numbers.append(phone)

    # Tolak seluruh kiriman jika ada baris salah/duplikat agar member memperbaikinya dahulu.
    if invalid or duplicates:
        details = []
        for line_no, value in invalid[:10]:
            details.append(f"• Baris {line_no}: format salah")
        for line_no, value in duplicates[:10]:
            details.append(f"• Baris {line_no}: nomor duplikat ({value})")
        detail_text = "\n".join(details) or "Periksa kembali daftar Anda."
        await update.message.reply_text(
            "<b>⚠️ DAFTAR BELUM DITERIMA</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "<i>Perbaiki bagian berikut, lalu kirim ulang daftar:</i>\n\n"
            f"{detail_text}\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "<b>FORMAT YANG BENAR</b>\n"
            "<code>08xxxxxxxxxx 1234</code>",
            parse_mode="HTML",
        )
        return

    if not numbers:
        await update.message.reply_text(
            "<b><i>Daftar masih kosong. Kirim nomor dan 4 digit ICCID sesuai format.</i></b>",
            parse_mode="HTML",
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
    mismatch_text = "\n".join(f"• {n} → perkiraan prefix {p}" for n, p in mismatches[:10])
    msg = (
        f"<b><i>✦ RINCIAN PESANAN #{oid} ✦</i></b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"<b><i>Provider: {provider}</i></b>\n"
        f"<b><i>Jumlah: {len(numbers)} PCS</i></b>\n"
        f"<b><i>Tarif: {money(PRICES[provider])}/PCS</i></b>\n"
        f"<b><i>Estimasi: {money(total)}</i></b>\n\n"
        "<b><i>🟡 STATUS: MENUNGGU PEMERIKSAAN ADMIN</i></b>\n"
        "<i>Saldo belum dipotong. Tagihan final dihitung dari hasil sukses.</i>"
    )
    if mismatch_text:
        msg += "\n\n<b><i>⚠️ PERIKSA KEMBALI PREFIX:</i></b>\n" + mismatch_text
    await update.message.reply_text(msg, parse_mode="HTML", reply_markup=main_keyboard())

    for aid in ADMIN_IDS:
        try:
            await context.bot.send_message(
                aid,
                f"📥 PESANAN BARU #{oid}\nUser: {uid}\nProvider: {provider}\n"
                f"Jumlah: {len(numbers)} PCS\nEstimasi: {money(total)}\n"
                f"Prefix perlu diperiksa: {len(mismatches)}\n"
                "Nomor (ICCID tidak disimpan):\n" + "\n".join(numbers[:50]),
                reply_markup=admin_order_keyboard(oid),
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
            c.execute("UPDATE orders SET status=? WHERE id=? AND status=?",
                      ("DISETUJUI ADMIN", oid, "MENUNGGU PERSETUJUAN ADMIN"))
            await q.answer("Pesanan disetujui.")
            await q.edit_message_text(f"✅ Pesanan #{oid} disetujui admin.")
        elif action == "adm_process":
            c.execute("UPDATE orders SET status=? WHERE id=? AND status IN (?,?)",
                      ("SEDANG DIPROSES", oid, "DISETUJUI ADMIN", "MENUNGGU PERSETUJUAN ADMIN"))
            numbers = order["numbers"].splitlines()
            listing = "\n".join(f"{i+1}. {n}" for i, n in enumerate(numbers))
            await q.answer("Daftar pesanan dikirim.")
            await q.message.reply_text(
                f"📋 DAFTAR PESANAN #{oid} — {order['provider']}\n"
                f"Total: {len(numbers)} PCS\n\n{listing}\n\n"
                "Pilih INPUT NOMOR GAGAL untuk memasukkan nomor gagal saja. "
                "Nomor lain otomatis dihitung sukses setelah admin menekan SELESAI.",
                reply_markup=admin_result_keyboard(oid)
            )
            try:
                await context.bot.send_message(
                    order["user_id"],
                    f"⏳ ORDERAN ANDA #{oid} SEDANG DIPROSES. Mohon menunggu hasil dari admin."
                )
            except Exception:
                log.exception("Cannot notify member about processing")
            await q.edit_message_text(f"⚙️ Pesanan #{oid} sedang diproses. Daftar dan tombol hasil sudah dikirim.")
        elif action == "adm_failed":
            context.user_data["admin_result_order"] = oid
            context.user_data["admin_result_mode"] = "failed"
            await q.answer("Silakan input nomor gagal.")
            await q.message.reply_text(
                f"❌ INPUT NOMOR GAGAL PESANAN #{oid}\n\n"
                "Kirim HANYA nomor yang gagal, satu per baris, dengan alasan setelah tanda |.\n"
                "Contoh:\n<code>081234567890 | Salah ICCID\n085123456789 | Nomor tidak valid</code>\n\n"
                "Nomor yang tidak dimasukkan ke daftar gagal akan dianggap SUKSES saat admin menekan tombol SELESAI.",
                parse_mode="HTML"
            )
        elif action == "adm_success":
            await finalize_order_results(update, context, oid, [])


async def admin_result_text(update, context):
    uid = update.effective_user.id
    oid = context.user_data.get("admin_result_order")
    if not oid or not is_admin(uid):
        return False
    failed = []
    with db() as c:
        order = c.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
    if not order:
        await update.message.reply_text("Pesanan tidak ditemukan.")
        context.user_data.pop("admin_result_order", None)
        return True
    allowed = set(order["numbers"].splitlines())
    for line in update.message.text.splitlines():
        if not line.strip():
            continue
        parts = line.split("|", 1)
        phone = normalize_phone(parts[0].strip())
        reason = parts[1].strip() if len(parts) > 1 else "Alasan belum diisi"
        if phone not in allowed:
            await update.message.reply_text(f"Nomor {phone} tidak ada dalam pesanan #{oid}; baris ini dilewati.")
            continue
        failed.append((phone, reason))
    if not failed:
        await update.message.reply_text("Tidak ada nomor gagal yang valid. Kirim ulang nomor gagal dengan format: nomor | alasan.")
        return True
    with db() as c:
        for phone, reason in failed:
            c.execute(
                "INSERT OR IGNORE INTO results(order_id, phone, status, reason) VALUES(?,?,?,?)",
                (oid, phone, "GAGAL", reason)
            )
    context.user_data.pop("admin_result_order", None)
    await update.message.reply_text(
        f"✅ {len(failed)} nomor gagal tersimpan untuk pesanan #{oid}.\n"
        "Nomor lainnya belum difinalisasi. Tekan tombol di bawah setelah pemeriksaan selesai.",
        reply_markup=admin_result_keyboard(oid)
    )
    return True


async def finalize_order_results(update, context, oid, unused):
    with db() as c:
        order = c.execute("SELECT * FROM orders WHERE id=?", (oid,)).fetchone()
        if not order:
            await update.callback_query.answer("Pesanan tidak ditemukan.", show_alert=True)
            return
        if order["status"] == "SELESAI":
            await update.callback_query.answer("Hasil pesanan ini sudah difinalisasi.", show_alert=True)
            return
        numbers = order["numbers"].splitlines()
        existing = c.execute("SELECT phone FROM results WHERE order_id=? AND status='GAGAL'", (oid,)).fetchall()
        failed_phones = {r["phone"] for r in existing}
        for phone in numbers:
            if phone not in failed_phones:
                c.execute(
                    "INSERT OR IGNORE INTO results(order_id, phone, status, reason) VALUES(?,?,?,?)",
                    (oid, phone, "SUKSES", "")
                )
        success_count = len(numbers) - len(failed_phones)
        failed_count = len(failed_phones)
        charge = success_count * order["unit_price"]
        ref = f"order-{oid}"
        existing_charge = c.execute("SELECT 1 FROM ledger WHERE kind='ORDER_CHARGE' AND reference=?", (ref,)).fetchone()
        if not existing_charge and charge:
            member = c.execute("SELECT balance FROM users WHERE user_id=?", (order["user_id"],)).fetchone()
            if not member or member["balance"] < charge:
                await update.callback_query.answer("Saldo tidak cukup; hasil belum difinalisasi.", show_alert=True)
                await update.callback_query.message.reply_text(
                    f"⚠️ Saldo member tidak cukup untuk tagihan sukses {money(charge)}. Tambahkan saldo dahulu, lalu tekan SELESAI kembali."
                )
                return
            c.execute(
                "INSERT INTO ledger(user_id, amount, kind, reference, created_at) VALUES(?,?,?,?,?)",
                (order["user_id"], -charge, "ORDER_CHARGE", ref, datetime.now().isoformat(timespec="seconds"))
            )
            c.execute("UPDATE users SET balance=balance-? WHERE user_id=?", (charge, order["user_id"]))
        c.execute("UPDATE orders SET status=? WHERE id=?", ("SELESAI", oid))
        failures = c.execute("SELECT phone, reason FROM results WHERE order_id=? AND status='GAGAL' ORDER BY phone", (oid,)).fetchall()
        member = c.execute("SELECT balance FROM users WHERE user_id=?", (order["user_id"],)).fetchone()
        remaining = member["balance"] if member else 0
    report = (
        f"📊 <b>HASIL PESANAN #{oid}</b>\n"
        f"✅ Sukses: <b>{success_count} PCS</b>\n"
        f"❌ Gagal: <b>{failed_count} PCS</b>\n"
        f"💸 Potongan untuk sukses: <b>{money(charge)}</b>\n"
        f"💰 Sisa saldo: <b>{money(remaining)}</b>\n\n"
        "Saldo untuk nomor gagal tidak dipotong. Terima kasih telah menggunakan BIOMETRIK DSE."
    )
    if failures:
        report += "\n\n❌ <b>DAFTAR NOMOR GAGAL &amp; PENYEBAB:</b>\n" + "\n".join(
            f"• {r['phone']} — {r['reason']}" for r in failures
        )
    await update.callback_query.answer("Hasil berhasil difinalisasi.")
    await update.callback_query.message.reply_text(report, parse_mode="HTML")
    try:
        await context.bot.send_message(order["user_id"], report, parse_mode="HTML")
    except Exception:
        log.exception("Cannot send result to member")


async def add_balance_command(update, context):
    if not is_admin(update.effective_user.id):
        await update.message.reply_text("Khusus admin.")
        return
    if len(context.args) != 2:
        await update.message.reply_text("Format: /tambahsaldo USER_ID NOMINAL\nContoh: /tambahsaldo 123456789 100000")
        return
    try:
        member_id, amount = int(context.args[0]), int(context.args[1].replace(".", "").replace(",", ""))
        if member_id <= 0 or amount <= 0:
            raise ValueError
    except ValueError:
        await update.message.reply_text("USER_ID atau nominal tidak valid.")
        return
    ref = f"admin-topup-{member_id}-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    with db() as c:
        c.execute("INSERT OR IGNORE INTO users(user_id, username, balance) VALUES(?,?,0)", (member_id, str(member_id)))
        c.execute("INSERT INTO ledger(user_id, amount, kind, reference, created_at) VALUES(?,?,?,?,?)",
                  (member_id, amount, "ADMIN_TOPUP", ref, datetime.now().isoformat(timespec="seconds")))
        c.execute("UPDATE users SET balance=balance+? WHERE user_id=?", (amount, member_id))
        row = c.execute("SELECT balance FROM users WHERE user_id=?", (member_id,)).fetchone()
    await update.message.reply_text(f"✅ Saldo member {member_id} ditambahkan {money(amount)}. Saldo sekarang {money(row['balance'])}.")
    try:
        await context.bot.send_message(member_id,
            f"💰 <b>SALDO BERHASIL DITAMBAHKAN</b>\nNominal: <b>{money(amount)}</b>\nSaldo sekarang: <b>{money(row['balance'])}</b>\n\nTerima kasih telah menggunakan BIOMETRIK DSE.",
            parse_mode="HTML")
    except Exception:
        log.exception("Cannot notify member about balance top-up")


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
    app.add_handler(CommandHandler("tambahsaldo", add_balance_command))
    app.add_handler(CommandHandler("topup_ok", admin_commands))
    app.add_handler(CallbackQueryHandler(menu_callback))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_router))
    log.info("BIOMETRIK DSE bot started.")
    app.run_polling()


if __name__ == "__main__":
    main()
