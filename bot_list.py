#!/usr/bin/env python3
"""
BOT LIST DSE - versi ringkas dan lengkap
Python 3.10+ | python-telegram-bot 21.x

Fitur:
- Menu utama, registrasi, pilihan provider, dan hitung DP 40%.
- Riwayat/status order, order tertunda, kirim bukti pembayaran.
- Perintah admin untuk memperbarui status pesanan.
- Penyimpanan pesanan dengan SQLite.

PENTING:
- Isi BOT_TOKEN dan ADMIN_ID di environment variables.
- Atur HARGA_PER_PCS sesuai harga usaha Anda.
- Bot ini bukan API operator dan tidak memverifikasi registrasi SIM/biometrik.
"""

import logging
import os
import sqlite3
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ConversationHandler, ContextTypes, filters
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "0") or 0)  # kompatibilitas versi lama
OWNER_ID = int(os.getenv("OWNER_ID", str(ADMIN_ID)) or 0)
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x}
OPERATOR_IDS = {int(x) for x in os.getenv("OPERATOR_IDS", "").replace(" ", "").split(",") if x}
DB_FILE = os.getenv("DB_FILE", "list_dse.db")

# Ganti angka 0 dengan harga per PCS yang benar.
HARGA_PER_PCS = {
    "SMARTFREN": 4500,
    "INDOSAT": 4500,
    "XL": 5000,
    "AXIS": 5000,
    "TRI": 4500,
}

P_PROVIDER, P_JUMLAH, P_KONFIRMASI = range(3)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
log = logging.getLogger("BOT_LIST_DSE")


def connect_db():
    con = sqlite3.connect(DB_FILE)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with connect_db() as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                username TEXT,
                provider TEXT NOT NULL,
                pcs INTEGER NOT NULL,
                total INTEGER NOT NULL,
                dp INTEGER NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                list_text TEXT
            )
        """)
        # Migrasi aman untuk database lama tanpa menghapus data order.
        columns = {row[1] for row in con.execute("PRAGMA table_info(orders)").fetchall()}
        if "list_text" not in columns:
            con.execute("ALTER TABLE orders ADD COLUMN list_text TEXT")
        con.execute("""CREATE TABLE IF NOT EXISTS admin_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT, actor_id INTEGER NOT NULL,
            action TEXT NOT NULL, details TEXT, created_at TEXT NOT NULL)""")


def rp(amount):
    return "Rp" + f"{int(amount):,}".replace(",", ".")


def menu():
    # Tombol disusun berpasangan agar ringkas dan mudah ditemukan di HP.
    return ReplyKeyboardMarkup(
        [
            [KeyboardButton("📝 REGISTRASI"), KeyboardButton("📦 ORDER SAYA")],
            [KeyboardButton("💰 CEK HARGA"), KeyboardButton("▶️ LANJUT ORDER")],
            [KeyboardButton("💳 SALDO / TOP UP"), KeyboardButton("🧾 PEMBAYARAN")],
            [KeyboardButton("📋 FORMAT LIST"), KeyboardButton("🆘 ADMIN")],
        ],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Pilih menu LIST DSE…"
    )


def provider_menu():
    providers = list(HARGA_PER_PCS)
    rows = []
    for i in range(0, len(providers), 2):
        rows.append([
            InlineKeyboardButton(p, callback_data=f"p:{p}")
            for p in providers[i:i + 2]
        ])
    rows.append([InlineKeyboardButton("✖️ BATAL", callback_data="batal")])
    return InlineKeyboardMarkup(rows)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    welcome = (
        "╔════════════════════╗\n"
        "       💎 *BOT LIST DSE* 💎\n"
        "╚════════════════════╝\n\n"
        "🚀 *PUSAT LAYANAN ORDER MEMBER*\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "👋 Selamat datang, Member!\n"
        "Silakan pilih layanan yang tersedia di bawah ini.\n\n"
        "📝 *Registrasi* — buat order baru\n"
        "▶️ *Lanjut Order* — teruskan order tertunda\n"
        "💰 *Cek Harga* — lihat harga provider\n"
        "💳 *Saldo / Top Up* — informasi saldo\n"
        "📋 *Format List* — panduan format\n"
        "📦 *Order Saya* — riwayat dan status\n"
        "🧾 *Pembayaran* — DP dan sisa pembayaran\n"
        "🆘 *Admin* — bantuan dan konfirmasi\n\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "✨ *ORDER MUDAH • PROSES TERPANTAU* ✨"
    )
    await update.message.reply_text(
        welcome,
        parse_mode="Markdown",
        reply_markup=menu()
    )


async def harga(update: Update, context: ContextTypes.DEFAULT_TYPE):
    lines = [
        "💎 *PRICE LIST LIST DSE*",
        "━━━━━━━━━━━━━━━━━━━━",
        "📌 Harga layanan per PCS:",
        "",
    ]
    for p, price in HARGA_PER_PCS.items():
        lines.append(f"🔹 *{p}*  —  {rp(price)}" if price > 0 else f"🔹 *{p}*  —  Hubungi admin")
    lines += ["", "━━━━━━━━━━━━━━━━━━━━", "ℹ️ Harga dapat berubah. Konfirmasi sebelum order."]
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown")


async def format_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "📋 *PANDUAN FORMAT LIST*\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "Gunakan format yang diberikan admin sesuai provider dan jenis order.\n\n"
        "🔒 Jaga keamanan data. Jangan kirim OTP, PIN, atau data pribadi sensitif ke grup.\n"
        "Jika belum memiliki format, hubungi admin.",
        parse_mode="Markdown"
    )


async def saldo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "💳 *SALDO & TOP UP*\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "Pengecekan saldo dan top up dilakukan melalui admin.\n"
        "Kirim pesan ke admin untuk meminta nominal dan instruksi pembayaran.\n\n"
        "ℹ️ Saldo otomatis belum diaktifkan pada bot ini.",
        parse_mode="Markdown"
    )


async def pembayaran(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🧾 *INFO PEMBAYARAN*\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "💰 DP awal: *40%* dari total order\n"
        "💵 Pelunasan: *60%* dari total order\n\n"
        "1. Lakukan pembayaran sesuai instruksi admin.\n"
        "2. Kirim bukti melalui chat pribadi bot.\n"
        "3. Tunggu verifikasi admin.\n\n"
        "⚠️ Status pembayaran berubah setelah diperiksa admin.",
        parse_mode="Markdown"
    )


async def bantuan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        f"🆘 *PUSAT BANTUAN*\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"ID Member: `{update.effective_user.id}`\n\n"
        "Tuliskan kendala atau pertanyaan Anda di chat pribadi bot.\n"
        "Untuk pembayaran, sertakan bukti transfer dan ID order.\n\n"
        "Admin akan membantu sesuai antrean.",
        parse_mode="Markdown"
    )


async def mulai_registrasi(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text(
        "📝 *PILIH PROVIDER*",
        parse_mode="Markdown",
        reply_markup=provider_menu()
    )
    return P_PROVIDER


async def pilih_provider(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if q.data == "batal":
        await q.edit_message_text("Order dibatalkan. Ketik /start untuk kembali.")
        return ConversationHandler.END

    provider = q.data.removeprefix("p:")
    if provider not in HARGA_PER_PCS:
        await q.edit_message_text("Provider tidak tersedia.")
        return ConversationHandler.END

    if HARGA_PER_PCS[provider] <= 0:
        await q.edit_message_text(
            f"Harga {provider} belum diatur. Hubungi admin untuk informasi harga."
        )
        return ConversationHandler.END

    context.user_data["provider"] = provider
    await q.edit_message_text(
        f"Provider: *{provider}*\nMasukkan jumlah PCS (1–1000):",
        parse_mode="Markdown"
    )
    return P_JUMLAH


async def masukkan_jumlah(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        pcs = int((update.message.text or "").strip())
        if not 1 <= pcs <= 1000:
            raise ValueError
    except ValueError:
        await update.message.reply_text("Masukkan angka 1 sampai 1000.")
        return P_JUMLAH

    provider = context.user_data["provider"]
    total = HARGA_PER_PCS[provider] * pcs
    dp = (total * 40 + 99) // 100
    context.user_data.update(pcs=pcs, total=total, dp=dp)

    buttons = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ KONFIRMASI", callback_data="ya"),
        InlineKeyboardButton("❌ BATAL", callback_data="batal")
    ]])
    await update.message.reply_text(
        "📦 *RINCIAN ORDER*\n"
        f"Provider: {provider}\n"
        f"Jumlah: {pcs} PCS\n"
        f"Total: {rp(total)}\n"
        f"DP 40%: {rp(dp)}\n"
        f"Sisa 60%: {rp(total-dp)}\n\n"
        "Konfirmasi pesanan?",
        parse_mode="Markdown",
        reply_markup=buttons
    )
    return P_KONFIRMASI


async def konfirmasi_order(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if q.data == "batal":
        await q.edit_message_text("Order dibatalkan.")
        context.user_data.clear()
        return ConversationHandler.END

    u = q.from_user
    d = context.user_data
    with connect_db() as con:
        cur = con.execute(
            """INSERT INTO orders
            (user_id, username, provider, pcs, total, dp, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (u.id, u.username or "", d["provider"], d["pcs"], d["total"],
             d["dp"], "MENUNGGU DP", datetime.now().isoformat(timespec="seconds"))
        )
        oid = cur.lastrowid

    await q.edit_message_text(
        f"✅ *ORDER TERCATAT*\n"
        f"ID: `#{oid}`\n"
        f"{d['provider']} • {d['pcs']} PCS\n"
        f"Total: {rp(d['total'])}\n"
        f"DP: {rp(d['dp'])}\n"
        f"Sisa: {rp(d['total']-d['dp'])}\n"
        "Status: MENUNGGU DP\n\n"
        "Kirim bukti pembayaran melalui chat pribadi bot.",
        parse_mode="Markdown"
    )

    if ADMIN_ID:
        try:
            await context.bot.send_message(
                ADMIN_ID,
                f"🆕 ORDER #{oid}\n"
                f"Nama: {u.full_name}\nUser ID: {u.id}\n"
                f"Provider: {d['provider']}\nJumlah: {d['pcs']} PCS\n"
                f"Total: {rp(d['total'])}\nDP: {rp(d['dp'])}\n"
                f"Sisa: {rp(d['total'] - d['dp'])}\nStatus: MENUNGGU DP",
                reply_markup=admin_order_keyboard(oid, "MENUNGGU DP")
            )
        except Exception:
            log.exception("Gagal mengirim notifikasi ke admin")

    context.user_data.clear()
    return ConversationHandler.END


async def order_saya(update: Update, context: ContextTypes.DEFAULT_TYPE):
    with connect_db() as con:
        rows = con.execute(
            "SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 10",
            (update.effective_user.id,)
        ).fetchall()
    if not rows:
        await update.message.reply_text("Belum ada order. Pilih 📝 REGISTRASI.")
        return

    parts = ["📦 *ORDER SAYA*"]
    for r in rows:
        parts.append(
            f"\n*#{r['id']} — {r['provider']}*\n"
            f"{r['pcs']} PCS • Total {rp(r['total'])}\n"
            f"DP {rp(r['dp'])} • Sisa {rp(r['total'] - r['dp'])}\n"
            f"Status: *{r['status']}*"
        )
    await update.message.reply_text("\n".join(parts), parse_mode="Markdown")


async def lanjut_order(update: Update, context: ContextTypes.DEFAULT_TYPE):
    with connect_db() as con:
        rows = con.execute(
            """SELECT id, provider, pcs, status FROM orders
            WHERE user_id=? AND status NOT IN ('SELESAI','DIBATALKAN')
            ORDER BY id DESC LIMIT 5""",
            (update.effective_user.id,)
        ).fetchall()
    if not rows:
        await update.message.reply_text("Tidak ada order tertunda.")
        return
    msg = ["▶️ *ORDER TERTUNDA*"]
    for r in rows:
        msg.append(f"#{r['id']} • {r['provider']} • {r['pcs']} PCS • {r['status']}")
    await update.message.reply_text("\n".join(msg), parse_mode="Markdown")


async def bukti(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not ADMIN_ID:
        await update.message.reply_text("Admin belum dikonfigurasi.")
        return
    with connect_db() as con:
        row = con.execute(
            """SELECT id, status FROM orders WHERE user_id=?
            AND status IN ('MENUNGGU DP','MENUNGGU PELUNASAN')
            ORDER BY id DESC LIMIT 1""",
            (update.effective_user.id,)
        ).fetchone()
    if not row:
        await update.message.reply_text("Tidak ada pembayaran yang sedang menunggu bukti.")
        return

    oid, stage = row["id"], row["status"]
    tahap = "DP" if stage == "MENUNGGU DP" else "PELUNASAN"
    if stage == "MENUNGGU PELUNASAN":
        with connect_db() as con:
            con.execute("UPDATE orders SET status='VERIFIKASI PELUNASAN' WHERE id=?", (oid,))
    caption = f"Bukti pembayaran {tahap} order #{oid}\nUser ID: {update.effective_user.id}"
    try:
        keyboard = admin_order_keyboard(oid, stage)
        if update.message.photo:
            await context.bot.send_photo(ADMIN_ID, update.message.photo[-1].file_id,
                                          caption=caption, reply_markup=keyboard)
        elif update.message.document:
            await context.bot.send_document(ADMIN_ID, update.message.document.file_id,
                                            caption=caption, reply_markup=keyboard)
        else:
            await context.bot.send_message(ADMIN_ID, caption + "\n" + (update.message.text or ""),
                                           reply_markup=keyboard)
        await update.message.reply_text(f"📨 Bukti {tahap} order #{oid} diteruskan ke admin. Tunggu verifikasi.")
    except Exception:
        log.exception("Gagal meneruskan bukti")
        await update.message.reply_text("Bukti gagal dikirim. Silakan coba lagi.")


async def terima_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Terima list hanya setelah DP disetujui; validasi format dan jumlah baris."""
    text = (update.message.text or "").strip()
    with connect_db() as con:
        row = con.execute(
            """SELECT id, pcs, total, dp, provider FROM orders
            WHERE user_id=? AND status='MENUNGGU LIST' ORDER BY id DESC LIMIT 1""",
            (update.effective_user.id,)
        ).fetchone()
    if not row:
        return False

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) != row["pcs"]:
        await update.message.reply_text(
            f"⚠️ Jumlah data belum sesuai. Order #{row['id']} membutuhkan {row['pcs']} baris, "
            f"tetapi diterima {len(lines)} baris. Kirim ulang seluruh list."
        )
        return True

    import re
    seen_numbers = set()
    for index, line in enumerate(lines, 1):
        parts = line.split()
        if len(parts) != 2:
            await update.message.reply_text(
                f"⚠️ Format baris {index} salah. Gunakan: NOMOR_HP SPASI 4_DIGIT_ICCID."
            )
            return True
        number, last4 = parts
        normalized = number.replace("+", "")
        if not re.fullmatch(r"(?:62|0)8[0-9]{7,11}", normalized):
            await update.message.reply_text(f"⚠️ Nomor pada baris {index} tidak sesuai format nomor seluler Indonesia.")
            return True
        if not re.fullmatch(r"[0-9]{4}", last4):
            await update.message.reply_text(f"⚠️ ICCID baris {index} harus tepat 4 angka terakhir.")
            return True
        if number in seen_numbers:
            await update.message.reply_text(f"⚠️ Nomor duplikat ditemukan pada baris {index}. Periksa kembali list.")
            return True
        seen_numbers.add(number)

    stored = "\n".join(lines)
    with connect_db() as con:
        con.execute("UPDATE orders SET list_text=?, status='VERIFIKASI LIST' WHERE id=?",
                    (stored, row["id"]))

    remaining = row["total"] - row["dp"]
    await update.message.reply_text(
        f"✅ *LIST DITERIMA BOT — MENUNGGU VERIFIKASI ADMIN*\n"
        f"Order: #{row['id']}\nProvider: {row['provider']}\n"
        f"Jumlah: {row['pcs']} PCS\n\n"
        "List berhasil diterima dan sedang menunggu pemeriksaan admin. Bot hanya memeriksa format dan jumlah baris, bukan kecocokan data ke operator.",
        parse_mode="Markdown"
    )
    if ADMIN_ID:
        try:
            await context.bot.send_message(
                ADMIN_ID,
                f"📋 LIST ORDER #{row['id']} — {row['provider']}\n"
                f"Jumlah: {row['pcs']} PCS\nUser ID: {update.effective_user.id}\n\n"
                f"{stored}\n\nSisa pembayaran: {rp(remaining)}\nStatus: VERIFIKASI LIST",
                reply_markup=admin_order_keyboard(row["id"], "MENUNGGU PELUNASAN")
            )
        except Exception:
            log.exception("Gagal meneruskan list ke admin")
    return True


def admin_order_keyboard(oid, status):
    actions = {
        "MENUNGGU DP": [("🟢 SETUJUI DP", "dp"), ("❌ TOLAK BUKTI DP", "tolak_dp")],
        "VERIFIKASI LIST": [("✅ SETUJUI LIST", "setujui_list"), ("✏️ MINTA PERBAIKAN", "tolak_list")],
        "MENUNGGU PELUNASAN": [],
        "VERIFIKASI PELUNASAN": [("💰 KONFIRMASI LUNAS", "lunas"), ("❌ TOLAK BUKTI", "tolak_lunas")],
        "MENUNGGU LIST": [],
        "LUNAS": [("✅ SELESAIKAN ORDER", "selesai")],
    }
    buttons = [InlineKeyboardButton(label, callback_data=f"adm:{action}:{oid}")
               for label, action in actions.get(status, [])]
    if status not in {"SELESAI", "DIBATALKAN"}:
        buttons.append(InlineKeyboardButton("🔴 BATALKAN ORDER", callback_data=f"adm:batal:{oid}"))
    return InlineKeyboardMarkup([[button] for button in buttons]) if buttons else None


async def proses_approve_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    role = admin_role(q.from_user.id)
    if role not in {"OWNER", "ADMIN", "OPERATOR"}:
        await q.answer("Tombol ini khusus petugas.", show_alert=True)
        return
    if role == "OPERATOR" and q.data.split(":", 2)[1] not in {"tolak_dp", "tolak_lunas"}:
        await q.answer("Operator hanya dapat menandai bukti perlu diperiksa ulang. Persetujuan pembayaran khusus ADMIN/OWNER.", show_alert=True)
        return

    try:
        _, action, raw_id = q.data.split(":", 2)
        oid = int(raw_id)
    except (ValueError, AttributeError):
        await q.answer("Data tombol tidak valid.", show_alert=True)
        return

    statuses = {
        "dp": ("MENUNGGU DP", "MENUNGGU LIST"),
        "lunas": (("MENUNGGU PELUNASAN", "VERIFIKASI PELUNASAN"), "LUNAS"),
        "selesai": ("LUNAS", "SELESAI"),
        "batal": (None, "DIBATALKAN"),
        "tolak_dp": ("MENUNGGU DP", "MENUNGGU DP"),
        "tolak_lunas": ("VERIFIKASI PELUNASAN", "MENUNGGU PELUNASAN"),
        "setujui_list": ("VERIFIKASI LIST", "MENUNGGU PELUNASAN"),
        "tolak_list": ("VERIFIKASI LIST", "MENUNGGU LIST"),
    }
    if action not in statuses:
        await q.answer("Tindakan tidak dikenal.", show_alert=True)
        return

    expected, new_status = statuses[action]
    with connect_db() as con:
        row = con.execute("SELECT user_id, status FROM orders WHERE id=?", (oid,)).fetchone()
        if not row:
            await q.answer("Order tidak ditemukan.", show_alert=True)
            return
        if row["status"] in {"SELESAI", "DIBATALKAN"}:
            await q.answer(f"Order sudah {row['status']}.", show_alert=True)
            return
        allowed = expected if isinstance(expected, tuple) else (expected,)
        if expected is not None and row["status"] not in allowed:
            await q.answer(f"Status order sekarang: {row['status']}.", show_alert=True)
            return
        con.execute("UPDATE orders SET status=? WHERE id=?", (new_status, oid))
        con.execute("INSERT INTO admin_audit(actor_id,action,details,created_at) VALUES(?,?,?,?)",
                    (q.from_user.id, action.upper(), f"Order #{oid}: {row['status']} -> {new_status}", datetime.now().isoformat(timespec="seconds")))

    await q.answer("Status order diperbarui.")
    try:
        if action == "dp":
            with connect_db() as con:
                order = con.execute("SELECT pcs, provider, total, dp FROM orders WHERE id=?", (oid,)).fetchone()
            member_text = (
                f"✅ *DP ORDER #{oid} DISETUJUI*\n\n"
                f"Provider: {order['provider']}\nJumlah: {order['pcs']} PCS\n"
                f"Total: {rp(order['total'])}\nDP diterima: {rp(order['dp'])}\n"
                f"Sisa pembayaran: *{rp(order['total'] - order['dp'])}*\n\n"
                "📋 Silakan kirim list nomor HP dan 4 digit terakhir ICCID.\n"
                f"Kirim tepat {order['pcs']} baris dengan format:\n"
                "`081234567890 1234`\n\n"
                "Satu baris untuk satu nomor. Kirim seluruh list dalam satu pesan."
            )
        elif action == "tolak_dp":
            member_text = f"⚠️ Bukti DP order #{oid} belum dapat disetujui. Silakan hubungi admin dan kirim bukti yang benar."
        elif action == "tolak_lunas":
            member_text = f"⚠️ Bukti pelunasan order #{oid} belum dapat disetujui. Silakan periksa bukti dan kirim ulang."
        elif action == "setujui_list":
            with connect_db() as con:
                order = con.execute("SELECT total, dp FROM orders WHERE id=?", (oid,)).fetchone()
            member_text = (f"✅ LIST ORDER #{oid} DISETUJUI ADMIN\n\n"
                           f"Sisa pembayaran: *{rp(order['total'] - order['dp'])}*\n"
                           "Silakan lakukan pelunasan, lalu kirim bukti pembayaran melalui chat ini.")
        elif action == "tolak_list":
            member_text = (f"✏️ LIST ORDER #{oid} PERLU DIPERBAIKI\n"
                           "Silakan periksa kembali jumlah baris dan format nomor HP + 4 digit ICCID, lalu kirim ulang seluruh list.")
        elif action == "lunas":
            member_text = f"✅ Pelunasan order #{oid} telah dikonfirmasi admin. Order menunggu proses lanjutan."
        else:
            member_text = f"🔔 Status order #{oid}: *{new_status}*"
        await context.bot.send_message(row["user_id"], member_text, parse_mode="Markdown")
    except Exception:
        log.exception("Gagal memberi notifikasi status ke member")

    original = q.message.caption or q.message.text or f"ORDER #{oid}"
    await q.edit_message_reply_markup(reply_markup=admin_order_keyboard(oid, new_status))
    if action in {"tolak_dp", "tolak_lunas", "tolak_list"}:
        await q.message.reply_text(f"Bukti order #{oid} ditolak. Status: {new_status}.",
                                   reply_markup=admin_order_keyboard(oid, new_status))
    elif action == "setujui_list":
        await q.message.reply_text(f"Order #{oid}: list disetujui. Member diminta melunasi.")
    elif action == "tolak_list":
        await q.message.reply_text(f"Order #{oid}: list perlu diperbaiki dan dikirim ulang.", reply_markup=admin_order_keyboard(oid, new_status))
    elif action == "dp":
        await q.message.reply_text(
            f"Order #{oid}: DP disetujui. Menunggu member mengirim list nomor dan 4 digit ICCID."
        )
    elif new_status in {"SELESAI", "DIBATALKAN"}:
        await q.message.reply_text(f"Order #{oid}: {new_status}.")
    else:
        await q.message.reply_text(f"Order #{oid}: {new_status}.", reply_markup=admin_order_keyboard(oid, new_status))


def admin_role(user_id):
    if user_id == OWNER_ID and OWNER_ID > 0:
        return "OWNER"
    if user_id in ADMIN_IDS or user_id == ADMIN_ID and ADMIN_ID > 0:
        return "ADMIN"
    if user_id in OPERATOR_IDS:
        return "OPERATOR"
    return None


def admin_panel_keyboard(role):
    rows = [
        [InlineKeyboardButton("📥 ORDER MASUK", callback_data="panel:orders"), InlineKeyboardButton("⏳ ORDER TERTUNDA", callback_data="panel:pending")],
        [InlineKeyboardButton("💰 KEUANGAN", callback_data="panel:finance"), InlineKeyboardButton("📋 CEK LIST", callback_data="panel:lists")],
        [InlineKeyboardButton("👥 MEMBER", callback_data="panel:members"), InlineKeyboardButton("📜 LOG AKTIVITAS", callback_data="panel:logs")],
    ]
    if role == "OWNER":
        rows += [[InlineKeyboardButton("💲 PENGATURAN HARGA", callback_data="panel:prices"), InlineKeyboardButton("👮 KELOLA AKSES", callback_data="panel:access")],
                 [InlineKeyboardButton("💾 INFO BACKUP", callback_data="panel:backup")]]
    return InlineKeyboardMarkup(rows)


async def admin_panel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    role = admin_role(update.effective_user.id)
    if not role:
        await update.message.reply_text("Akses ditolak. Menu ini khusus petugas.")
        return
    await update.message.reply_text(f"🛠️ *ADMIN MASTER PANEL*\nAkses: *{role}*\nPilih bagian yang ingin dibuka.", parse_mode="Markdown", reply_markup=admin_panel_keyboard(role))


async def panel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    role = admin_role(q.from_user.id)
    if not role:
        await q.answer("Akses ditolak.", show_alert=True)
        return
    section = q.data.split(":", 1)[1]
    if section in {"prices", "access", "backup"} and role != "OWNER":
        await q.answer("Khusus OWNER.", show_alert=True)
        return
    with connect_db() as con:
        if section in {"orders", "pending", "lists"}:
            if section == "orders":
                rows = con.execute("SELECT id, provider, pcs, status, total FROM orders ORDER BY id DESC LIMIT 15").fetchall()
                title = "📥 15 ORDER TERBARU"
            elif section == "lists":
                rows = con.execute("SELECT id, provider, pcs, status, total FROM orders WHERE list_text IS NOT NULL ORDER BY id DESC LIMIT 15").fetchall()
                title = "📋 ORDER DENGAN LIST"
            else:
                rows = con.execute("SELECT id, provider, pcs, status, total FROM orders WHERE status NOT IN ('SELESAI','DIBATALKAN') ORDER BY id DESC LIMIT 15").fetchall()
                title = "⏳ ORDER TERTUNDA"
            body = "\n".join(f"#{r['id']} • {r['provider']} • {r['pcs']} PCS • {rp(r['total'])} • {r['status']}" for r in rows) or "Belum ada data."
        elif section == "finance":
            row = con.execute("SELECT COUNT(*) n, COALESCE(SUM(total),0) total, COALESCE(SUM(dp),0) dp FROM orders WHERE status!='DIBATALKAN'").fetchone()
            title = "💰 RINGKASAN KEUANGAN"
            body = f"Jumlah order: {row['n']}\nNilai total order: {rp(row['total'])}\nDP yang tercatat: {rp(row['dp'])}\nCatatan: angka ini nilai order tercatat, bukan verifikasi mutasi bank."
        elif section == "members":
            rows = con.execute("SELECT user_id, MAX(username) username, COUNT(*) n FROM orders GROUP BY user_id ORDER BY n DESC LIMIT 15").fetchall()
            title = "👥 MEMBER BERDASARKAN ORDER"
            body = "\n".join(f"{r['username'] or '(tanpa username)'} • ID {r['user_id']} • {r['n']} order" for r in rows) or "Belum ada member."
        elif section == "logs":
            rows = con.execute("SELECT actor_id, action, details, created_at FROM admin_audit ORDER BY id DESC LIMIT 15").fetchall()
            title = "📜 AKTIVITAS PETUGAS"
            body = "\n".join(f"{r['created_at']} • {r['actor_id']} • {r['action']} • {r['details'] or ''}" for r in rows) or "Belum ada log."
        elif section == "prices":
            title = "💲 DAFTAR HARGA"
            body = "\n".join(f"{name}: {rp(price)} / PCS" for name, price in HARGA_PER_PCS.items()) + "\n\nUbah nilai HARGA_PER_PCS pada konfigurasi/deployment lalu restart bot."
        elif section == "access":
            title = "👮 PENGATURAN AKSES"
            body = f"OWNER_ID: {OWNER_ID}\nADMIN_IDS: {', '.join(map(str, sorted(ADMIN_IDS))) or '-'}\nOPERATOR_IDS: {', '.join(map(str, sorted(OPERATOR_IDS))) or '-'}\n\nAtur melalui environment variables dan restart bot."
        else:
            title = "💾 BACKUP DATABASE"
            body = f"Database aktif: {DB_FILE}\nBuat salinan file database secara berkala dari hosting. Fitur backup otomatis belum diaktifkan."
    await q.answer()
    await q.message.reply_text(f"*{title}*\n\n{body}", parse_mode="Markdown", reply_markup=admin_panel_keyboard(role))


async def approve(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Perintah lama tetap didukung untuk admin."""
    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Perintah khusus admin.")
        return
    if len(context.args) != 2 or context.args[1] not in {"dp", "lunas", "selesai", "batal"}:
        await update.message.reply_text("Format lama: /approve ID dp|lunas|selesai|batal. Gunakan tombol pada notifikasi order.")
        return
    try:
        oid = int(context.args[0])
    except ValueError:
        await update.message.reply_text("ID harus berupa angka.")
        return
    action = context.args[1]
    statuses = {"dp": "DP DIKONFIRMASI", "lunas": "LUNAS", "selesai": "SELESAI", "batal": "DIBATALKAN"}
    with connect_db() as con:
        row = con.execute("SELECT user_id FROM orders WHERE id=?", (oid,)).fetchone()
        if not row:
            await update.message.reply_text("Order tidak ditemukan.")
            return
        con.execute("UPDATE orders SET status=? WHERE id=?", (statuses[action], oid))
    try:
        await context.bot.send_message(row["user_id"], f"🔔 Status order #{oid}: *{statuses[action]}*", parse_mode="Markdown")
    except Exception:
        log.exception("Gagal memberi notifikasi status ke member")
    await update.message.reply_text(f"Order #{oid} diperbarui: {statuses[action]}.")


async def batal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text("Proses dibatalkan. Ketik /start.")
    return ConversationHandler.END


async def menu_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await terima_list(update, context):
        return
    t = (update.message.text or "").strip()
    actions = {
        "💰 CEK HARGA": harga,
        "💳 SALDO / TOP UP": saldo,
        "📋 FORMAT LIST": format_list,
        "📦 ORDER SAYA": order_saya,
        "▶️ LANJUT ORDER": lanjut_order,
        "🧾 PEMBAYARAN": pembayaran,
        "🆘 ADMIN": bantuan,
    }
    if t == "📝 REGISTRASI":
        await mulai_registrasi(update, context)
    elif t in actions:
        await actions[t](update, context)
    else:
        await update.message.reply_text("Pilih tombol menu atau ketik /start.", reply_markup=menu())


def main():
    if not BOT_TOKEN:
        raise SystemExit("Isi BOT_TOKEN pada Environment Variables.")
    if ADMIN_ID <= 0 and OWNER_ID <= 0:
        raise SystemExit("Isi OWNER_ID atau ADMIN_ID dengan Telegram User ID pemilik bot.")
    init_db()

    app = Application.builder().token(BOT_TOKEN).build()
    registration = ConversationHandler(
        entry_points=[MessageHandler(filters.Regex(r"^📝 REGISTRASI$"), mulai_registrasi)],
        states={
            P_PROVIDER: [CallbackQueryHandler(pilih_provider, pattern=r"^(p:|batal$)")],
            P_JUMLAH: [MessageHandler(filters.TEXT & ~filters.COMMAND, masukkan_jumlah)],
            P_KONFIRMASI: [CallbackQueryHandler(konfirmasi_order, pattern=r"^(ya|batal)$")],
        },
        fallbacks=[CommandHandler("cancel", batal)],
        allow_reentry=True,
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("harga", harga))
    app.add_handler(CommandHandler("status", order_saya))
    app.add_handler(CommandHandler("approve", approve))
    app.add_handler(CommandHandler("admin", admin_panel))
    app.add_handler(CallbackQueryHandler(panel_callback, pattern=r"^panel:(orders|pending|finance|lists|members|logs|prices|access|backup)$"))
    app.add_handler(CallbackQueryHandler(proses_approve_callback, pattern=r"^adm:(dp|lunas|selesai|batal|tolak_dp|tolak_lunas|setujui_list|tolak_list):\d+$"))
    app.add_handler(CommandHandler("cancel", batal))
    app.add_handler(registration)
    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.ALL, bukti))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, menu_text))

    log.info("BOT LIST DSE aktif.")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
