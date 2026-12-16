#!/usr/bin/env python3
"""
BOT LIST DSE - V4.4 LIST SAAT PROSES + TOMBOL SUKSES/GAGAL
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
import re
import json
from io import BytesIO
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, ReplyKeyboardMarkup, KeyboardButton
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    ConversationHandler, ContextTypes, filters
)

# OCR bersifat opsional. Pasang Pillow + pytesseract + Tesseract OCR di server.
try:
    from PIL import Image, ImageOps, ImageEnhance
    import pytesseract
    OCR_AVAILABLE = True
except Exception:
    OCR_AVAILABLE = False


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
        for col, declaration in (("success_pcs", "INTEGER NOT NULL DEFAULT 0"),
                                 ("failed_pcs", "INTEGER NOT NULL DEFAULT 0"),
                                 ("result_note", "TEXT"),
                                 ("payment_ocr_text", "TEXT"),
                                 ("payment_ocr_amounts", "TEXT"),
                                 ("payment_method_detected", "TEXT")):
            if col not in columns:
                con.execute(f"ALTER TABLE orders ADD COLUMN {col} {declaration}")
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
            [KeyboardButton("🧾 PEMBAYARAN"), KeyboardButton("📋 FORMAT LIST")],
            [KeyboardButton("💸 CEK SISA BAYAR"), KeyboardButton("📤 PANDUAN PELUNASAN")],
            [KeyboardButton("🆘 ADMIN")],
        ],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Pilih menu LIST DSE…"
    )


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



async def kirim_info_pembayaran(chat_id, context, tambahan=""):
    teks = (
        "💳 *METODE PEMBAYARAN DSE STORE*\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "1. *QRIS* — DSE STORE, Service\n"
        "   NMID: `ID1026648389801`\n"
        "2. *DANA* — `089673476666`\n\n"
        f"{tambahan}"
        "Setelah membayar, kirim bukti melalui chat pribadi bot.\n"
        "Pembayaran hanya dinyatakan diterima setelah admin memeriksa transaksi/mutasi. "
        "OCR hanya membaca teks pada gambar, bukan memverifikasi uang masuk."
    )
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "qris_dse.jpg"), "rb") as foto:
            await context.bot.send_photo(chat_id=chat_id, photo=foto, caption=teks, parse_mode="Markdown")
    except FileNotFoundError:
        await context.bot.send_message(chat_id=chat_id, text=teks, parse_mode="Markdown")
        log.error("qris_dse.jpg tidak ditemukan. Upload gambar QRIS ke folder yang sama dengan file Python.")


async def pembayaran(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await kirim_info_pembayaran(update.effective_chat.id, context)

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



async def order_saya(update: Update, context: ContextTypes.DEFAULT_TYPE):
    with connect_db() as con:
        group_rows = con.execute("SELECT * FROM order_groups WHERE user_id=? ORDER BY id DESC LIMIT 10",
                                 (update.effective_user.id,)).fetchall()
    with connect_db() as con:
        rows = con.execute(
            "SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 10",
            (update.effective_user.id,)
        ).fetchall()
    if not rows and not group_rows:
        await update.message.reply_text("Belum ada order. Pilih 📝 REGISTRASI.")
        return

    parts = ["📦 *ORDER SAYA*"]
    for g in group_rows:
        with connect_db() as con:
            ps = con.execute("SELECT provider,pcs,list_status FROM order_group_providers WHERE group_id=?",
                             (g["id"],)).fetchall()
        detail = " • ".join(f"{x['provider']} {x['pcs']} PCS [{x['list_status']}]" for x in ps)
        parts.append(f"\\n*Gabungan #{g['id']}* — {g['status']}\\n{detail}\\nTotal {rp(g['total'])} • DP {rp(g['dp'])} • Sisa {rp(g['total']-g['dp'])}")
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



def extract_payment_details(ocr_text):
    text = (ocr_text or "").upper()
    methods = []
    for label, patterns in {
        "GOPAY": ["GOPAY", "GOJEK", "GO-PAY"],
        "DANA": ["DANA"],
        "QRIS": ["QRIS"],
        "TRANSFER BANK": ["TRANSFER", "MOBILE BANKING", "M-BANKING", "INTERNET BANKING", "BANK"]
    }.items():
        if any(pattern in text for pattern in patterns):
            methods.append(label)
    amounts = []
    for match in re.finditer(r"(?:RP\s*|IDR\s*)([0-9][0-9.,]*)", text):
        raw = re.sub(r"[^0-9]", "", match.group(1))
        if raw:
            value = int(raw)
            if value not in amounts:
                amounts.append(value)
    success_words = ("BERHASIL", "SUCCESS", "TRANSAKSI SUKSES", "PEMBAYARAN BERHASIL", "TRANSFER BERHASIL", "SUCCESSFUL")
    pending_words = ("PENDING", "DIPROSES", "MENUNGGU", "SEDANG DIPROSES")
    failed_words = ("GAGAL", "FAILED", "DITOLAK", "CANCELLED", "DIBATALKAN", "EXPIRED")
    if any(word in text for word in success_words):
        status = "TEKS MENUNJUKKAN BERHASIL (BELUM TERVERIFIKASI)"
    elif any(word in text for word in pending_words):
        status = "TEKS MENUNJUKKAN TERTUNDA"
    elif any(word in text for word in failed_words):
        status = "TEKS MENUNJUKKAN GAGAL"
    else:
        status = "STATUS TIDAK TERBACA"
    return methods, amounts, status


async def run_receipt_ocr(update, context):
    """OCR bukti foto; hasil hanya petunjuk untuk admin, tidak mengesahkan uang masuk."""
    if not OCR_AVAILABLE:
        return "OCR TIDAK AKTIF: server belum memiliki Pillow/pytesseract/Tesseract."
    try:
        photo = update.message.photo[-1] if update.message.photo else None
        document = update.message.document if update.message.document else None
        if photo:
            tg_file = await context.bot.get_file(photo.file_id)
        elif document and (document.mime_type or "").startswith("image/"):
            tg_file = await context.bot.get_file(document.file_id)
        else:
            return "Bukan file gambar yang dapat dibaca OCR."
        data = BytesIO()
        await tg_file.download_to_memory(out=data)
        data.seek(0)
        image = Image.open(data).convert("RGB")
        image = ImageOps.grayscale(image)
        image = ImageEnhance.Contrast(image).enhance(1.8)
        text = pytesseract.image_to_string(image, lang=os.getenv("OCR_LANG", "eng+ind"))[:6000]
        methods, amounts, status = extract_payment_details(text)
        method_text = ", ".join(methods) if methods else "TIDAK TERDETEKSI"
        amount_text = ", ".join(rp(x) for x in amounts) if amounts else "TIDAK TERDETEKSI"
        preview = " ".join(text.split())[:900] or "Tidak ada teks terbaca."
        return (f"HASIL OCR (BUKAN VERIFIKASI PEMBAYARAN)\n"
                f"Metode terindikasi: {method_text}\nNominal terbaca: {amount_text}\n"
                f"Status dari teks: {status}\nTeks: {preview}")
    except Exception as exc:
        log.exception("OCR bukti pembayaran gagal")
        return f"OCR GAGAL: {type(exc).__name__}. Admin perlu memeriksa bukti secara manual."


async def bukti(update: Update, context: ContextTypes.DEFAULT_TYPE):
    payment_admin_ids = set(ADMIN_IDS) | ({ADMIN_ID} if ADMIN_ID > 0 else set()) | ({OWNER_ID} if OWNER_ID > 0 else set())
    if not payment_admin_ids:
        await update.message.reply_text("Admin belum dikonfigurasi.")
        return
    with connect_db() as con:
        row = con.execute(
            """SELECT id, status, total, dp FROM orders WHERE user_id=?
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
    ocr_report = await run_receipt_ocr(update, context)
    methods, amounts, detected_status = extract_payment_details(ocr_report) if ocr_report.startswith("HASIL OCR") else ([], [], "")
    expected_amount = int(row["dp"] if stage == "MENUNGGU DP" else row["total"] - row["dp"])
    if ocr_report.startswith("HASIL OCR"):
        amount_match = expected_amount in amounts
        amount_check = (f"NOMINAL TERBACA SESUAI TAGIHAN ({rp(expected_amount)})" if amount_match
                        else f"NOMINAL TIDAK COCOK / TIDAK TERBACA; tagihan {rp(expected_amount)}")
        digits_ocr = re.sub(r"\D", "", ocr_report.upper())
        upper_ocr = ocr_report.upper()
        target_hits = []
        if "DANA" in upper_ocr and ("089673476666" in digits_ocr or "89673476666" in digits_ocr):
            target_hits.append("nomor DANA tujuan terindikasi")
        if "QRIS" in upper_ocr and "ID1026648389801" in digits_ocr:
            target_hits.append("NMID QRIS terindikasi")
        target_check = ", ".join(target_hits) if target_hits else "tujuan pembayaran tidak terbaca / tidak cocok"
        ocr_report += (f"\\nPemeriksaan nominal: {amount_check}"
                       f"\\nPemeriksaan tujuan: {target_check}"
                       f"\\nMetode terindikasi: {', '.join(methods) if methods else 'tidak terbaca'}"
                       f"\\nStatus keputusan: WAJIB KONFIRMASI ADMIN. OCR tidak membuktikan uang masuk.")
    else:
        amount_check = "OCR TIDAK TERSEDIA; PERLU PEMERIKSAAN MANUAL"
    with connect_db() as con:
        con.execute("UPDATE orders SET payment_ocr_text=?, payment_ocr_amounts=?, payment_method_detected=? WHERE id=?",
                    (ocr_report[:6000], json.dumps(amounts), ",".join(methods), oid))
        con.execute("INSERT INTO admin_audit(actor_id,action,details,created_at) VALUES(?,?,?,?)",
                    (update.effective_user.id, "KIRIM_BUKTI", f"Order #{oid}; OCR dijalankan; tahap {tahap}", datetime.now().isoformat(timespec="seconds")))
    caption = (f"Bukti pembayaran {tahap} order #{oid}\nUser ID: {update.effective_user.id}\n\n"
               f"Tagihan tahap ini: {rp(expected_amount)}\n"
               f"{ocr_report}\n\n⚠️ Pemeriksaan ini hanya membaca isi gambar dan mencocokkan nominal. Gambar dapat dipalsukan atau digunakan ulang; status pembayaran tetap menunggu konfirmasi admin.")
    try:
        keyboard = admin_order_keyboard(oid, "VERIFIKASI PELUNASAN" if stage == "MENUNGGU PELUNASAN" else "MENUNGGU DP")
        for target_admin_id in sorted(payment_admin_ids):
            if update.message.photo:
                await context.bot.send_photo(target_admin_id, update.message.photo[-1].file_id,
                                              caption=caption, reply_markup=keyboard)
            elif update.message.document:
                await context.bot.send_document(target_admin_id, update.message.document.file_id,
                                                caption=caption, reply_markup=keyboard)
            else:
                await context.bot.send_message(target_admin_id, caption + "\n" + (update.message.text or ""),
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
        normalized_number = normalized
        if normalized_number in seen_numbers:
            await update.message.reply_text(f"⚠️ Nomor duplikat ditemukan pada baris {index}. Periksa kembali list.")
            return True
        seen_numbers.add(normalized_number)

    # Pemeriksaan dibatasi pada format nomor HP, 4 digit ICCID, dan duplikasi.
    # Tidak menebak provider dan tidak mengklaim nomor-ICCID cocok di database operator.
    prefix_summary = (
        f"PEMERIKSAAN FORMAT: {len(lines)} nomor HP valid, "
        f"{len(lines)} ICCID berformat 4 digit, tidak ada nomor duplikat. "
        "Kecocokan nomor dengan ICCID tidak dapat dipastikan tanpa data resmi operator."
    )
    stored = "\n".join(lines)
    with connect_db() as con:
        con.execute("UPDATE orders SET list_text=?, status='VERIFIKASI LIST' WHERE id=?",
                    (stored, row["id"]))

    remaining = row["total"] - row["dp"]
    await update.message.reply_text(
        f"✅ *LIST DITERIMA BOT — MENUNGGU VERIFIKASI ADMIN*\n"
        f"Order: #{row['id']}\nProvider: {row['provider']}\n"
        f"Jumlah: {row['pcs']} PCS\n\n"
        f"List berhasil diterima dan sedang menunggu pemeriksaan admin.\n{prefix_summary}",
        parse_mode="Markdown"
    )
    list_admin_ids = set(ADMIN_IDS) | ({ADMIN_ID} if ADMIN_ID > 0 else set()) | ({OWNER_ID} if OWNER_ID > 0 else set())
    for target_admin_id in sorted(list_admin_ids):
        try:
            await context.bot.send_message(
                target_admin_id,
                f"📋 LIST ORDER #{row['id']} — {row['provider']}\\n"
                f"Jumlah: {row['pcs']} PCS\\nUser ID: {update.effective_user.id}\\n\\n"
                f"{stored}\\n\\nSisa pembayaran: {rp(remaining)}\\nStatus: VERIFIKASI LIST\\n{prefix_summary}",
                reply_markup=admin_order_keyboard(row["id"], "VERIFIKASI LIST")
            )
        except Exception:
            log.exception("Gagal meneruskan list ke admin %s", target_admin_id)
    return True


def admin_order_keyboard(oid, status):
    actions = {
        "MENUNGGU DP": [("🟢 SETUJUI DP", "dp"), ("❌ TOLAK BUKTI DP", "tolak_dp")],
        "VERIFIKASI LIST": [("✅ SETUJUI LIST", "setujui_list"), ("✏️ MINTA PERBAIKAN", "tolak_list")],
        "MENUNGGU PELUNASAN": [],
        "VERIFIKASI PELUNASAN": [("💰 KONFIRMASI LUNAS", "lunas"), ("❌ TOLAK BUKTI", "tolak_lunas")],
        "MENUNGGU LIST": [],
        "LUNAS": [("⚙️ MULAI DIPROSES", "proses")],
        "SEDANG DIPROSES": [("📊 INPUT HASIL PCS", "hasil")],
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
    if role == "OPERATOR" and q.data.split(":", 2)[1] not in {"tolak_dp", "tolak_lunas", "proses", "hasil"}:
        await q.answer("Operator hanya dapat menangani proses dan input hasil. Persetujuan pembayaran khusus ADMIN/OWNER.", show_alert=True)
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
        "proses": ("LUNAS", "SEDANG DIPROSES"),
        "hasil": ("SEDANG DIPROSES", "SEDANG DIPROSES"),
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

    if action == "hasil":
        context.user_data["awaiting_order_result"] = oid
        await q.answer("Masukkan jumlah berhasil dan gagal.")
        await q.message.reply_text(
            f"📊 INPUT HASIL ORDER #{oid}\n"
            "Kirim dua angka dipisahkan spasi: BERHASIL GAGAL\n"
            "Contoh: `14 2` untuk 14 PCS berhasil dan 2 PCS gagal.\n"
            "Jumlah keduanya harus sama dengan total PCS order.",
            parse_mode="Markdown"
        )
        return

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
                           "Silakan lakukan pelunasan melalui QRIS atau DANA. Kirim bukti melalui chat ini.")
        elif action == "tolak_list":
            member_text = (f"✏️ LIST ORDER #{oid} PERLU DIPERBAIKI\n"
                           "Silakan periksa kembali jumlah baris dan format nomor HP + 4 digit ICCID, lalu kirim ulang seluruh list.")
        elif action == "lunas":
            member_text = f"✅ Pelunasan order #{oid} telah dikonfirmasi admin. Order menunggu proses lanjutan."
        elif action == "proses":
            member_text = f"⚙️ Order #{oid} mulai diproses. Bot akan mengirim hasil jumlah PCS berhasil dan gagal setelah admin menyelesaikan pemeriksaan."
        else:
            member_text = f"🔔 Status order #{oid}: *{new_status}*"
        await context.bot.send_message(row["user_id"], member_text, parse_mode="Markdown")
        if action == "setujui_list":
            await kirim_info_pembayaran(
                row["user_id"], context,
                tambahan=(
                    f"🧾 *Pelunasan order:* `#{oid}`\\n"
                    f"💵 *Nominal pelunasan:* {rp(order['total'] - order['dp'])}\\n\\n"
                )
            )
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


async def terima_hasil_order(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Admin mengirim jumlah PCS berhasil dan gagal, misalnya: 14 2."""
    oid = context.user_data.get("awaiting_order_result")
    if not oid:
        return False
    role = admin_role(update.effective_user.id)
    if role not in {"OWNER", "ADMIN", "OPERATOR"}:
        context.user_data.pop("awaiting_order_result", None)
        return False
    raw = (update.message.text or "").strip().split()
    if len(raw) != 2 or not all(x.isdigit() for x in raw):
        await update.message.reply_text("Format salah. Kirim dua angka, contoh: `14 2` (berhasil gagal).", parse_mode="Markdown")
        return True
    success, failed = map(int, raw)
    with connect_db() as con:
        order = con.execute("SELECT user_id, pcs, status FROM orders WHERE id=?", (oid,)).fetchone()
        if not order or order["status"] != "SEDANG DIPROSES":
            context.user_data.pop("awaiting_order_result", None)
            await update.message.reply_text("Order tidak ditemukan atau statusnya bukan SEDANG DIPROSES.")
            return True
        if success + failed != order["pcs"]:
            await update.message.reply_text(
                f"Jumlah belum sesuai. Order #{oid} berisi {order['pcs']} PCS. "
                f"Berhasil + gagal harus berjumlah {order['pcs']}. Coba lagi."
            )
            return True
        con.execute("UPDATE orders SET success_pcs=?, failed_pcs=?, status='SELESAI' WHERE id=?", (success, failed, oid))
        con.execute("INSERT INTO admin_audit(actor_id,action,details,created_at) VALUES(?,?,?,?)",
                    (update.effective_user.id, "INPUT_HASIL", f"Order #{oid}: berhasil {success} PCS, gagal {failed} PCS", datetime.now().isoformat(timespec="seconds")))
    context.user_data.pop("awaiting_order_result", None)
    await update.message.reply_text(f"✅ Hasil order #{oid} tersimpan. Berhasil: {success} PCS • Gagal: {failed} PCS.")
    try:
        await context.bot.send_message(
            order["user_id"],
            f"📊 *HASIL ORDER #{oid}*\n\n"
            f"✅ Berhasil: *{success} PCS*\n"
            f"❌ Gagal: *{failed} PCS*\n"
            f"📦 Total diperiksa: *{success + failed} PCS*\n\n"
            "Status: *SELESAI*",
            parse_mode="Markdown"
        )
    except Exception:
        log.exception("Gagal mengirim hasil order ke member")
    return True



# ===== V4.2: ORDER GABUNGAN (maksimal 3 provider) =====
G_PROVIDER, G_PCS = range(10, 12)

def init_group_tables():
    with connect_db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS order_groups (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL, username TEXT, total INTEGER NOT NULL,
            dp INTEGER NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
            payment_stage TEXT NOT NULL DEFAULT 'DP',
            result_note TEXT
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS order_group_providers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            group_id INTEGER NOT NULL, provider TEXT NOT NULL, pcs INTEGER NOT NULL,
            total INTEGER NOT NULL, list_text TEXT,
            list_status TEXT NOT NULL DEFAULT 'MENUNGGU LIST',
            UNIQUE(group_id, provider),
            FOREIGN KEY(group_id) REFERENCES order_groups(id)
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS group_payment_receipts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, group_id INTEGER NOT NULL,
            stage TEXT NOT NULL, user_id INTEGER NOT NULL, file_id TEXT,
            message_text TEXT, created_at TEXT NOT NULL
        )""")

def group_provider_keyboard(selected=None):
    selected = selected or {}
    rows = []
    names = list(HARGA_PER_PCS)
    for i in range(0, len(names), 2):
        rows.append([InlineKeyboardButton(
            ("☑️ " if p in selected else "＋ ") + p,
            callback_data=f"gp:{p}"
        ) for p in names[i:i+2]])
    rows.append([InlineKeyboardButton("➕ PILIH PROVIDER TAMBAHAN", callback_data="gadd")])
    rows.append([InlineKeyboardButton("➡️ LANJUT JUMLAH PCS", callback_data="gdone")])
    rows.append([InlineKeyboardButton("✖️ BATAL", callback_data="gbatal")])
    return InlineKeyboardMarkup(rows)

def group_admin_keyboard(gid, status):
    rows = []
    if status == "VERIFIKASI DP":
        rows = [[InlineKeyboardButton("🟢 SETUJUI DP", callback_data=f"gadm:dp:{gid}"),
                 InlineKeyboardButton("❌ TOLAK DP", callback_data=f"gadm:tolakdp:{gid}")]]
    elif status == "VERIFIKASI LIST":
        rows = [[InlineKeyboardButton("✅ SETUJUI SEMUA LIST", callback_data=f"gadm:allok:{gid}")]]
        with connect_db() as con:
            providers = con.execute("SELECT id,provider,list_status FROM order_group_providers WHERE group_id=?", (gid,)).fetchall()
        for p in providers:
            if p["list_status"] == "VERIFIKASI":
                rows.append([InlineKeyboardButton(f"✅ SETUJUI {p['provider']}", callback_data=f"gadm:pok:{gid}:{p['id']}"),
                             InlineKeyboardButton(f"✏️ PERBAIKI {p['provider']}", callback_data=f"gadm:fix:{gid}:{p['id']}")])
    elif status == "VERIFIKASI PELUNASAN":
        rows = [[InlineKeyboardButton("💰 KONFIRMASI LUNAS", callback_data=f"gadm:lunas:{gid}"),
                 InlineKeyboardButton("❌ TOLAK BUKTI", callback_data=f"gadm:tolaklunas:{gid}")]]
    elif status == "LUNAS":
        rows = [[InlineKeyboardButton("⚙️ MULAI DIPROSES", callback_data=f"gadm:proses:{gid}")]]
    elif status == "SEDANG DIPROSES":
        rows = [[InlineKeyboardButton("📊 INPUT HASIL PCS", callback_data=f"gadm:hasil:{gid}")]]
    return InlineKeyboardMarkup(rows) if rows else None

def group_process_result_keyboard(gid):
    return InlineKeyboardMarkup([[        InlineKeyboardButton("✅ SEMUA SUKSES", callback_data=f"gadm:sukses:{gid}"),
        InlineKeyboardButton("❌ ADA YANG GAGAL", callback_data=f"gadm:gagal:{gid}")
    ]])

async def group_start(update, context):
    context.user_data.clear()
    context.user_data["g_selected"] = {}
    await update.message.reply_text(
        "📦 *ORDER GABUNGAN*\nPilih 1–3 provider. Tekan beberapa provider, lalu lanjutkan.",
        parse_mode="Markdown", reply_markup=group_provider_keyboard()
    )
    return G_PROVIDER

async def group_choose(update, context):
    q = update.callback_query
    await q.answer()
    selected = context.user_data.setdefault("g_selected", {})
    if q.data == "gbatal":
        context.user_data.clear()
        await q.edit_message_text("Order dibatalkan.")
        return ConversationHandler.END
    if q.data.startswith("gp:"):
        provider = q.data.split(":",1)[1]
        if provider not in HARGA_PER_PCS or HARGA_PER_PCS[provider] <= 0:
            await q.answer("Provider/harga tidak tersedia.", show_alert=True)
            return G_PROVIDER
        if provider in selected:
            selected.pop(provider)
        elif len(selected) < 3:
            selected[provider] = None
        else:
            await q.answer("Maksimal 3 provider per order.", show_alert=True)
            return G_PROVIDER
        await q.edit_message_reply_markup(reply_markup=group_provider_keyboard(selected))
        return G_PROVIDER
    if q.data == "gadd":
        await q.answer("Tekan nama provider lain untuk menambahkannya. Maksimal 3 provider.", show_alert=True)
        await q.edit_message_reply_markup(reply_markup=group_provider_keyboard(selected))
        return G_PROVIDER
    if q.data == "gdone":
        if not selected:
            await q.answer("Pilih minimal satu provider.", show_alert=True)
            return G_PROVIDER
        context.user_data["g_queue"] = list(selected)
        context.user_data["g_index"] = 0
        p = context.user_data["g_queue"][0]
        await q.edit_message_text(f"Masukkan jumlah PCS untuk *{p}* (1–1000):", parse_mode="Markdown")
        return G_PCS

async def group_pcs(update, context):
    try:
        pcs = int((update.message.text or "").strip())
        if not 1 <= pcs <= 1000:
            raise ValueError
    except ValueError:
        await update.message.reply_text("Masukkan angka 1 sampai 1000.")
        return G_PCS
    idx = context.user_data["g_index"]
    provider = context.user_data["g_queue"][idx]
    context.user_data["g_selected"][provider] = pcs
    idx += 1
    context.user_data["g_index"] = idx
    if idx < len(context.user_data["g_queue"]):
        nxt = context.user_data["g_queue"][idx]
        await update.message.reply_text(f"Jumlah {provider}: {pcs} PCS tersimpan.\nMasukkan PCS untuk *{nxt}* (1–1000):", parse_mode="Markdown")
        return G_PCS
    selected = context.user_data["g_selected"]
    total = sum(HARGA_PER_PCS[p] * n for p,n in selected.items())
    dp = (total * 40 + 99)//100
    context.user_data.update(g_total=total, g_dp=dp)
    lines = ["📦 *RINCIAN ORDER GABUNGAN*"]
    for p,n in selected.items():
        lines.append(f"• {p}: {n} PCS × {rp(HARGA_PER_PCS[p])} = {rp(HARGA_PER_PCS[p]*n)}")
    lines += [f"\nTotal: *{rp(total)}*", f"DP 40%: *{rp(dp)}*", f"Sisa 60%: *{rp(total-dp)}*",
              "\nSatu pembayaran untuk seluruh provider. Konfirmasi?"]
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ KONFIRMASI ORDER", callback_data="gconfirm"),
                               InlineKeyboardButton("❌ BATAL", callback_data="gbatal")]])
    await update.message.reply_text("\n".join(lines), parse_mode="Markdown", reply_markup=kb)
    return G_PCS

async def group_confirm(update, context):
    q = update.callback_query
    await q.answer()
    if q.data == "gbatal":
        context.user_data.clear()
        await q.edit_message_text("Order dibatalkan.")
        return ConversationHandler.END
    d, u = context.user_data, q.from_user
    with connect_db() as con:
        active = con.execute(
            "SELECT id FROM order_groups WHERE user_id=? AND status NOT IN ('SELESAI','DIBATALKAN') ORDER BY id DESC LIMIT 1",
            (u.id,)
        ).fetchone()
    if active:
        await q.edit_message_text(
            f"Masih ada order gabungan aktif #{active['id']}. Selesaikan order tersebut terlebih dahulu atau hubungi admin."
        )
        context.user_data.clear()
        return ConversationHandler.END
    selected = d.get("g_selected", {})
    if not selected or len(selected) > 3 or any(not isinstance(n,int) for n in selected.values()):
        await q.edit_message_text("Data order tidak lengkap. Silakan mulai ulang dengan /start.")
        context.user_data.clear()
        return ConversationHandler.END
    with connect_db() as con:
        cur = con.execute("""INSERT INTO order_groups
            (user_id,username,total,dp,status,created_at,payment_stage)
            VALUES(?,?,?,?,?,?, 'DP')""",
            (u.id,u.username or "",d["g_total"],d["g_dp"],"MENUNGGU DP",datetime.now().isoformat(timespec="seconds")))
        gid = cur.lastrowid
        for p,n in selected.items():
            con.execute("""INSERT INTO order_group_providers
                (group_id,provider,pcs,total,list_status) VALUES(?,?,?,?, 'MENUNGGU LIST')""",
                (gid,p,n,HARGA_PER_PCS[p]*n))
    summary = "\n".join(f"• {p}: {n} PCS" for p,n in selected.items())
    await q.edit_message_text(
        f"✅ *ORDER GABUNGAN #{gid} TERCATAT*\n{summary}\nTotal: {rp(d['g_total'])}\n"
        f"DP 40%: {rp(d['g_dp'])}\nSisa 60%: {rp(d['g_total']-d['g_dp'])}\nStatus: MENUNGGU DP\n\n"
        "Kirim satu bukti pembayaran untuk total DP.",
        parse_mode="Markdown")
    await kirim_info_pembayaran(q.message.chat_id, context,
        tambahan=f"🧾 *Order gabungan:* `#{gid}`\n💰 *DP 40%:* {rp(d['g_dp'])}\n💵 *Sisa:* {rp(d['g_total']-d['g_dp'])}\n\n")
    admin_ids = set(ADMIN_IDS) | ({ADMIN_ID} if ADMIN_ID>0 else set()) | ({OWNER_ID} if OWNER_ID>0 else set())
    note = f"🆕 ORDER GABUNGAN #{gid}\nMember: {u.full_name} ({u.id})\n{summary}\nTotal: {rp(d['g_total'])}\nDP: {rp(d['g_dp'])}\nSisa: {rp(d['g_total']-d['g_dp'])}\nStatus: MENUNGGU DP"
    for aid in sorted(admin_ids):
        try: await context.bot.send_message(aid,note,reply_markup=group_admin_keyboard(gid,"MENUNGGU DP"))
        except Exception: log.exception("Gagal kirim order gabungan ke admin %s", aid)
    context.user_data.clear()
    return ConversationHandler.END

def validate_group_list(text, expected):
    lines = [x.strip() for x in (text or "").splitlines() if x.strip()]
    if len(lines) != expected:
        return None, f"Jumlah baris harus {expected}, diterima {len(lines)}."
    seen=set()
    for i,line in enumerate(lines,1):
        parts=line.split()
        if len(parts)!=2: return None,f"Baris {i}: format harus NOMOR_HP SPASI 4_DIGIT_ICCID."
        number,last4=parts
        normalized=number.replace("+","")
        if not re.fullmatch(r"(?:62|0)8[0-9]{7,11}",normalized):
            return None,f"Baris {i}: format nomor HP tidak valid."
        if not re.fullmatch(r"[0-9]{4}",last4): return None,f"Baris {i}: ICCID harus 4 digit."
        if normalized in seen: return None,f"Baris {i}: nomor duplikat."
        seen.add(normalized)
    return lines,None

async def group_receive_list(update, context):
    user_id=update.effective_user.id
    with connect_db() as con:
        rows=con.execute("""SELECT p.*,g.status FROM order_group_providers p
            JOIN order_groups g ON g.id=p.group_id
            WHERE g.user_id=? AND g.status IN ('MENUNGGU LIST','VERIFIKASI LIST')
            AND p.list_status IN ('MENUNGGU LIST','PERBAIKAN')
            ORDER BY g.id DESC,p.id""",(user_id,)).fetchall()
    if not rows: return False
    # Provider yang menunggu paling awal dipilih; setiap pesan hanya mengisi satu provider.
    row=rows[0]
    lines,error=validate_group_list(update.message.text,row["pcs"])
    if error:
        await update.message.reply_text(f"⚠️ {row['provider']} order gabungan #{row['group_id']}: {error}")
        return True
    stored="\n".join(lines)
    with connect_db() as con:
        con.execute("UPDATE order_group_providers SET list_text=?,list_status='VERIFIKASI' WHERE id=?",(stored,row["id"]))
        pending=con.execute("SELECT COUNT(*) n FROM order_group_providers WHERE group_id=? AND list_status IN ('MENUNGGU LIST','PERBAIKAN')",(row["group_id"],)).fetchone()["n"]
        con.execute("UPDATE order_groups SET status='VERIFIKASI LIST' WHERE id=?",(row["group_id"],))
        allrows=con.execute("SELECT provider,pcs,list_status FROM order_group_providers WHERE group_id=?",(row["group_id"],)).fetchall()
    with connect_db() as con:
        nxt = con.execute(
            """SELECT provider,pcs FROM order_group_providers
            WHERE group_id=? AND list_status IN ('MENUNGGU LIST','PERBAIKAN')
            ORDER BY id LIMIT 1""", (row["group_id"],)
        ).fetchone()
    next_text = (f"\\nBerikutnya kirim list *{nxt['provider']}* sebanyak {nxt['pcs']} baris."
                 if nxt else "\\nSemua list sudah diterima dan menunggu pemeriksaan admin.")
    await update.message.reply_text(
        f"✅ List *{row['provider']}* diterima ({len(lines)} baris).{next_text}\\n"
        "Catatan: bot hanya memeriksa format, bukan kecocokan nomor–ICCID pada sistem operator.",
        parse_mode="Markdown"
    )
    if pending==0:
        admin_ids=set(ADMIN_IDS)|({ADMIN_ID} if ADMIN_ID>0 else set())|({OWNER_ID} if OWNER_ID>0 else set())
        for aid in sorted(admin_ids):
            try:
                with connect_db() as con:
                    group=con.execute("SELECT total,dp FROM order_groups WHERE id=?",(row["group_id"],)).fetchone()
                    details=con.execute("SELECT * FROM order_group_providers WHERE group_id=?",(row["group_id"],)).fetchall()
                body=f"📋 SEMUA LIST MASUK — ORDER GABUNGAN #{row['group_id']}\nUser ID: {user_id}\n"
                for p in details: body+=f"\n[{p['provider']} • {p['pcs']} PCS • {p['list_status']}]\n{p['list_text'] or '(belum ada)'}\n"
                body+=f"\nTotal: {rp(group['total'])}\nSisa pembayaran: {rp(group['total']-group['dp'])}"
                await context.bot.send_message(aid,body,reply_markup=group_admin_keyboard(row["group_id"],"VERIFIKASI LIST"))
            except Exception: log.exception("Gagal kirim list gabungan")
    return True

async def group_admin_callback(update, context):
    q=update.callback_query
    role=admin_role(q.from_user.id)
    if role not in {"OWNER","ADMIN","OPERATOR"}:
        await q.answer("Khusus petugas.",show_alert=True); return
    if role=="OPERATOR":
        await q.answer("Persetujuan order khusus ADMIN/OWNER.",show_alert=True); return
    parts=q.data.split(":")
    action=parts[1]; gid=int(parts[2])
    with connect_db() as con:
        group=con.execute("SELECT * FROM order_groups WHERE id=?",(gid,)).fetchone()
        if not group:
            await q.answer("Order tidak ditemukan.",show_alert=True); return
        if action=="dp":
            if group["status"]!="VERIFIKASI DP":
                await q.answer("Status order berubah.",show_alert=True); return
            con.execute("UPDATE order_groups SET status='MENUNGGU LIST' WHERE id=?",(gid,))
            con.execute("UPDATE order_group_providers SET list_status='MENUNGGU LIST' WHERE group_id=?",(gid,))
        elif action=="tolakdp":
            if group["status"]!="VERIFIKASI DP":
                await q.answer("Bukti DP belum menunggu verifikasi.",show_alert=True); return
            con.execute("UPDATE order_groups SET status='MENUNGGU DP' WHERE id=?",(gid,))
        elif action=="allok":
            pending=con.execute("SELECT COUNT(*) n FROM order_group_providers WHERE group_id=? AND list_status NOT IN ('VERIFIKASI','DISETUJUI')",(gid,)).fetchone()["n"]
            if pending:
                await q.answer("Masih ada provider yang belum mengirim ulang list.",show_alert=True); return
            con.execute("UPDATE order_group_providers SET list_status='DISETUJUI' WHERE group_id=? AND list_status='VERIFIKASI'",(gid,))
            con.execute("UPDATE order_groups SET status='MENUNGGU PELUNASAN',payment_stage='PELUNASAN' WHERE id=?",(gid,))
        elif action=="pok":
            pid=int(parts[3])
            p=con.execute("SELECT * FROM order_group_providers WHERE id=? AND group_id=?",(pid,gid)).fetchone()
            if not p or p["list_status"]!="VERIFIKASI":
                await q.answer("Provider tidak dalam status verifikasi.",show_alert=True); return
            con.execute("UPDATE order_group_providers SET list_status='DISETUJUI' WHERE id=?",(pid,))
            remaining=con.execute("SELECT COUNT(*) n FROM order_group_providers WHERE group_id=? AND list_status NOT IN ('DISETUJUI','VERIFIKASI')",(gid,)).fetchone()["n"]
            if remaining==0:
                con.execute("UPDATE order_groups SET status='VERIFIKASI LIST' WHERE id=?",(gid,))
        elif action=="fix":
            pid=int(parts[3])
            p=con.execute("SELECT * FROM order_group_providers WHERE id=? AND group_id=?",(pid,gid)).fetchone()
            if not p or p["list_status"]!="VERIFIKASI":
                await q.answer("Provider tidak dalam status verifikasi.",show_alert=True); return
            con.execute("UPDATE order_group_providers SET list_status='PERBAIKAN',list_text=NULL WHERE id=?",(pid,))
            con.execute("UPDATE order_groups SET status='MENUNGGU LIST' WHERE id=?",(gid,))
            con.execute("INSERT INTO admin_audit(actor_id,action,details,created_at) VALUES(?,?,?,?)",
                (q.from_user.id,"MINTA_PERBAIKAN_PROVIDER",f"Group #{gid}, {p['provider']}",datetime.now().isoformat(timespec="seconds")))
        elif action=="lunas":
            if group["status"]!="VERIFIKASI PELUNASAN":
                await q.answer("Bukti pelunasan belum menunggu verifikasi.",show_alert=True); return
            con.execute("UPDATE order_groups SET status='LUNAS' WHERE id=?",(gid,))
        elif action in {"tolaklunas"}:
            if group["status"]!="VERIFIKASI PELUNASAN":
                await q.answer("Bukti pelunasan belum menunggu verifikasi.",show_alert=True); return
            con.execute("UPDATE order_groups SET status='MENUNGGU PELUNASAN' WHERE id=?",(gid,))
        elif action=="proses":
            if group["status"]!="LUNAS":
                await q.answer("Order belum berstatus LUNAS.",show_alert=True); return
            con.execute("UPDATE order_groups SET status='SEDANG DIPROSES' WHERE id=?",(gid,))
        elif action in {"hasil", "gagal", "sukses"}:
            if group["status"]!="SEDANG DIPROSES":
                await q.answer("Order belum dalam proses.",show_alert=True); return
            if action == "sukses":
                total_pcs=con.execute(
                    "SELECT COALESCE(SUM(pcs),0) n FROM order_group_providers WHERE group_id=?", (gid,)
                ).fetchone()["n"]
                result_note=(f"Berhasil: {total_pcs} PCS; gagal: 0 PCS.\nTidak ada kegagalan yang dilaporkan admin.")
                con.execute("UPDATE order_groups SET status='SELESAI',result_note=? WHERE id=?", (result_note,gid))
        else:
            await q.answer("Aksi tidak dikenal.",show_alert=True); return
        con.execute("INSERT INTO admin_audit(actor_id,action,details,created_at) VALUES(?,?,?,?)",
            (q.from_user.id,action.upper(),f"Group #{gid}",datetime.now().isoformat(timespec="seconds")))
    await q.answer("Status diperbarui.")
    if action=="dp":
        with connect_db() as con:
            ps=con.execute("SELECT provider,pcs FROM order_group_providers WHERE group_id=?",(gid,)).fetchall()
        textmsg=f"✅ DP order gabungan #{gid} disetujui. Kirim list tiap provider secara terpisah:\n"
        textmsg+="\n".join(f"• {p['provider']}: {p['pcs']} baris" for p in ps)
        textmsg+="\nFormat setiap baris: 081234567890 1234"
    elif action=="pok":
        textmsg=f"✅ List {p['provider']} pada order gabungan #{gid} disetujui. Provider lain tetap menunggu pemeriksaan."
    elif action=="fix":
        textmsg=f"✏️ Order gabungan #{gid}: list {p['provider']} perlu diperbaiki. Provider lain yang sudah disetujui tetap tersimpan. Kirim ulang hanya list {p['provider']} ({p['pcs']} baris)."
    elif action=="allok":
        textmsg=f"✅ Semua list order gabungan #{gid} disetujui.\nPelunasan gabungan: {rp(group['total']-group['dp'])}. Silakan bayar satu kali."
    elif action=="lunas":
        textmsg=f"💰 Pelunasan order gabungan #{gid} dikonfirmasi admin. Order siap diproses."
    elif action=="proses":
        textmsg=f"⚙️ Order gabungan #{gid} mulai diproses."
        # Kirim ulang seluruh list yang sudah disetujui kepada admin,
        # lalu tampilkan pilihan hasil di bawah pesan list.
        with connect_db() as con:
            provider_rows=con.execute(
                "SELECT provider,pcs,list_text,list_status FROM order_group_providers WHERE group_id=? ORDER BY id", (gid,)
            ).fetchall()
        list_lines=[f"📋 LIST ORDER GABUNGAN #{gid} — SIAP DIPROSES"]
        for r in provider_rows:
            list_lines.append(f"\n[{r['provider']} • {r['pcs']} PCS • {r['list_status']}]\n{r['list_text'] or '(list kosong)'}")
        list_lines.append("\nPilih hasil pemeriksaan di bawah daftar ini.")
        admin_list_message="\n".join(list_lines)
        admin_ids=set(ADMIN_IDS)|({ADMIN_ID} if ADMIN_ID>0 else set())|({OWNER_ID} if OWNER_ID>0 else set())
        for aid in sorted(admin_ids):
            try:
                await context.bot.send_message(
                    aid, admin_list_message,
                    reply_markup=group_process_result_keyboard(gid)
                )
            except Exception:
                log.exception("Gagal mengirim ulang list untuk proses order #%s ke admin %s", gid, aid)
    elif action in {"hasil", "gagal"}:
        context.user_data["awaiting_group_result"] = gid
        with connect_db() as con:
            total_pcs=con.execute("SELECT COALESCE(SUM(pcs),0) n FROM order_group_providers WHERE group_id=?",(gid,)).fetchone()["n"]
            provider_rows=con.execute(
                "SELECT provider,pcs FROM order_group_providers WHERE group_id=? ORDER BY provider", (gid,)
            ).fetchall()
        provider_help="\n".join(f"• {r['provider']}: maksimal {r['pcs']} gagal" for r in provider_rows)
        await q.answer("Masukkan daftar nomor yang gagal.")
        await q.message.reply_text(
            f"📊 INPUT GAGAL ORDER GABUNGAN #{gid}\nTotal: {total_pcs} PCS.\n\n"
            "Kirim hanya daftar yang GAGAL. Bot menghitung sisanya sebagai berhasil.\n"
            "Format satu baris: PROVIDER | NOMOR | ALASAN\n"
            "Contoh:\nINDOSAT | 081234567890 | SALAH ICCID\n"
            "TRI | 089876543210 | NOMOR TIDAK VALID\n\n"
            "Alasan: SALAH ICCID atau NOMOR TIDAK VALID.\n"
            "Jika ternyata tidak ada yang gagal, kirim: TIDAK ADA\n\n"
            f"Kuota per provider:\n{provider_help}\n\n"
            "Catatan: alasan diisi admin berdasarkan pemeriksaan; bot tidak terhubung ke sistem operator."
        )
        return
    elif action=="sukses":
        with connect_db() as con:
            total_pcs=con.execute("SELECT COALESCE(SUM(pcs),0) n FROM order_group_providers WHERE group_id=?",(gid,)).fetchone()["n"]
        textmsg=(f"📊 HASIL ORDER GABUNGAN #{gid}\n\n✅ Berhasil: {total_pcs} PCS\n"
                 f"❌ Gagal: 0 PCS\n📦 Total: {total_pcs} PCS\nStatus: SELESAI")
        try:
            await context.bot.send_message(group["user_id"], textmsg)
        except Exception:
            log.exception("Gagal mengirim hasil sukses order gabungan #%s", gid)
        await q.edit_message_reply_markup(reply_markup=None)
        return
    elif action=="tolakdp": textmsg=f"⚠️ Bukti DP order #{gid} belum disetujui. Silakan hubungi admin."
    else: textmsg=f"⚠️ Bukti pelunasan order #{gid} belum disetujui. Kirim ulang bukti."
    try:
        await context.bot.send_message(group["user_id"],textmsg)
        if action=="allok":
            await kirim_info_pembayaran(group["user_id"],context,
                tambahan=f"🧾 *Pelunasan gabungan:* `#{gid}`\n💵 *Nominal:* {rp(group['total']-group['dp'])}\n\n")
    except Exception: log.exception("Gagal mengirim notifikasi order gabungan")
    next_status = {
        "dp": "MENUNGGU LIST",
        "tolakdp": "MENUNGGU DP",
        "allok": "MENUNGGU PELUNASAN",
        "pok": "VERIFIKASI LIST",
        "fix": "VERIFIKASI LIST",
        "lunas": "LUNAS",
        "tolaklunas": "MENUNGGU PELUNASAN",
        "proses": "SEDANG DIPROSES",
    }.get(action, group["status"])
    await q.edit_message_reply_markup(reply_markup=group_admin_keyboard(gid, next_status))

async def group_receipt(update, context):
    admins=set(ADMIN_IDS)|({ADMIN_ID} if ADMIN_ID>0 else set())|({OWNER_ID} if OWNER_ID>0 else set())
    with connect_db() as con:
        row=con.execute("""SELECT * FROM order_groups WHERE user_id=?
            AND status IN ('MENUNGGU DP','MENUNGGU PELUNASAN')
            ORDER BY id DESC LIMIT 1""",(update.effective_user.id,)).fetchone()
    if not row:
        with connect_db() as con:
            waiting = con.execute("""SELECT id,status FROM order_groups WHERE user_id=?
                AND status IN ('VERIFIKASI DP','VERIFIKASI PELUNASAN') ORDER BY id DESC LIMIT 1""",
                (update.effective_user.id,)).fetchone()
        if waiting:
            await update.message.reply_text(
                f"⏳ Bukti order gabungan #{waiting['id']} sudah diterima dan masih diperiksa admin. "
                "Jangan kirim ulang kecuali admin meminta bukti baru.")
            return True
        return False
    stage="DP" if row["status"]=="MENUNGGU DP" else "PELUNASAN"
    expected=row["dp"] if stage=="DP" else row["total"]-row["dp"]
    file_id=update.message.photo[-1].file_id if update.message.photo else (update.message.document.file_id if update.message.document else None)
    with connect_db() as con:
        con.execute("INSERT INTO group_payment_receipts(group_id,stage,user_id,file_id,message_text,created_at) VALUES(?,?,?,?,?,?)",
            (row["id"],stage,update.effective_user.id,file_id,update.message.caption or update.message.text or "",datetime.now().isoformat(timespec="seconds")))
        if stage=="DP":
            con.execute("UPDATE order_groups SET status='VERIFIKASI DP' WHERE id=?",(row["id"],))
        else:
            con.execute("UPDATE order_groups SET status='VERIFIKASI PELUNASAN' WHERE id=?",(row["id"],))
    caption=f"Bukti {stage} order gabungan #{row['id']}\nTagihan: {rp(expected)}\n⚠️ Bukti wajib dicocokkan dengan mutasi transaksi oleh admin; bot tidak mengesahkan pembayaran."
    for aid in sorted(admins):
        try:
            kb=group_admin_keyboard(row["id"],"VERIFIKASI DP" if stage=="DP" else "VERIFIKASI PELUNASAN")
            if update.message.photo: await context.bot.send_photo(aid,file_id,caption=caption,reply_markup=kb)
            elif update.message.document: await context.bot.send_document(aid,file_id,caption=caption,reply_markup=kb)
            else: await context.bot.send_message(aid,caption+"\n"+(update.message.text or ""),reply_markup=kb)
        except Exception: log.exception("Gagal meneruskan bukti order gabungan")
    await update.message.reply_text(f"Bukti {stage} order gabungan #{row['id']} diteruskan ke admin. Tagihan {rp(expected)}; tunggu pemeriksaan mutasi.")
    return True

async def group_payment_status(update, context):
    """Tampilkan status tagihan dari order aktif, bukan order lama yang sudah selesai."""
    active_statuses = (
        'MENUNGGU DP','VERIFIKASI DP','MENUNGGU LIST','VERIFIKASI LIST',
        'MENUNGGU PELUNASAN','VERIFIKASI PELUNASAN','LUNAS','SEDANG DIPROSES'
    )
    marks = ','.join('?' for _ in active_statuses)
    with connect_db() as con:
        g = con.execute(
            f"SELECT * FROM order_groups WHERE user_id=? AND status IN ({marks}) ORDER BY id DESC LIMIT 1",
            (update.effective_user.id, *active_statuses)
        ).fetchone()
        if not g:
            g = con.execute("SELECT * FROM order_groups WHERE user_id=? ORDER BY id DESC LIMIT 1",
                            (update.effective_user.id,)).fetchone()
    if not g:
        await update.message.reply_text("Belum ada order gabungan. Silakan pilih 📝 REGISTRASI.", reply_markup=menu())
        return
    total, dp = int(g['total']), int(g['dp'])
    sisa = max(0, total - dp)
    status = g['status']
    head = (f"📦 ORDER GABUNGAN #{g['id']}\nStatus: {status}\n"
            f"Total order: {rp(total)}\nDP: {rp(dp)}\n")
    if status == "MENUNGGU DP":
        msg = head + f"DP yang harus dibayar: {rp(dp)}\nSisa setelah DP: {rp(sisa)}\n\nKirim bukti DP sesuai nominal."
        kb = None
    elif status == "VERIFIKASI DP":
        msg = head + f"Bukti DP {rp(dp)} sudah diterima dan menunggu pemeriksaan admin.\nSisa setelah DP: {rp(sisa)}\nBelum perlu mengirim bukti lagi."
        kb = None
    elif status in {"MENUNGGU LIST", "VERIFIKASI LIST"}:
        msg = head + f"Sisa setelah DP: {rp(sisa)}\nPelunasan belum dibuka. Selesaikan pengiriman dan persetujuan seluruh list terlebih dahulu."
        kb = None
    elif status == "MENUNGGU PELUNASAN":
        msg = head + f"💸 SISA YANG HARUS DIBAYAR: {rp(sisa)}\n\nBayar satu kali untuk seluruh order gabungan, lalu kirim bukti melalui panduan pelunasan."
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("📤 CARA KIRIM BUKTI PELUNASAN", callback_data=f"gpay:guide:{g['id']}")]])
    elif status == "VERIFIKASI PELUNASAN":
        msg = head + f"Bukti pelunasan: {rp(sisa)} sudah diterima dan menunggu verifikasi mutasi oleh admin.\nPembayaran belum dinyatakan lunas."
        kb = None
    elif status in {"LUNAS", "SEDANG DIPROSES", "SELESAI"}:
        msg = head + f"Sisa tagihan: {rp(0)}\nStatus pembayaran: LUNAS."
        kb = None
    else:
        msg = head + f"Sisa setelah DP: {rp(sisa)}\nSilakan hubungi admin untuk tindak lanjut status order ini."
        kb = None
    await update.message.reply_text(msg, reply_markup=kb)

async def group_payment_guide(update, context):
    """Panduan pelunasan terpisah dari tombol pemeriksaan sisa tagihan."""
    with connect_db() as con:
        g = con.execute("""SELECT * FROM order_groups WHERE user_id=?
            AND status='MENUNGGU PELUNASAN' ORDER BY id DESC LIMIT 1""",
            (update.effective_user.id,)).fetchone()
    if not g:
        await update.message.reply_text(
            "Belum ada order yang siap dilunasi. Tekan 💸 CEK SISA BAYAR untuk melihat status tagihan.",
            reply_markup=menu())
        return
    amount = max(0, int(g['total']) - int(g['dp']))
    await update.message.reply_text(
        f"📤 PANDUAN PELUNASAN ORDER #{g['id']}\nNominal tepat: {rp(amount)}\n\n"
        "1. Buka menu 🧾 PEMBAYARAN untuk melihat QRIS/DANA.\n"
        "2. Bayar sesuai nominal di atas.\n"
        "3. Kirim foto/screenshot bukti pembayaran langsung ke chat bot ini.\n"
        "4. Tunggu admin mencocokkan transaksi dengan mutasi.\n\n"
        "⚠️ Bot tidak mengesahkan pembayaran otomatis. Jangan kirim OTP atau PIN.",
        reply_markup=menu())


async def group_payment_callback(update, context):
    q = update.callback_query
    try:
        _, action, gid_text = q.data.split(":", 2)
        gid = int(gid_text)
    except Exception:
        await q.answer("Tombol tidak valid.", show_alert=True)
        return
    with connect_db() as con:
        g = con.execute("SELECT * FROM order_groups WHERE id=? AND user_id=?",
                        (gid, q.from_user.id)).fetchone()
    if not g:
        await q.answer("Order tidak ditemukan.", show_alert=True)
        return
    if action == "guide" and g["status"] == "MENUNGGU PELUNASAN":
        amount = max(0, int(g["total"]) - int(g["dp"]))
        await q.answer()
        await q.message.reply_text(
            f"📤 PANDUAN PELUNASAN ORDER #{gid}\nNominal tepat: {rp(amount)}\n\n"
            "1. Buka menu 🧾 PEMBAYARAN untuk melihat QRIS/DANA.\n"
            "2. Bayar sesuai nominal.\n"
            "3. Kirim foto/screenshot bukti di chat bot ini.\n"
            "4. Tunggu admin mencocokkan mutasi transaksi.\n\n"
            "Bot tidak mengesahkan pembayaran otomatis. Jangan kirim OTP atau PIN."
        )
    else:
        await q.answer("Order belum masuk tahap pelunasan atau statusnya sudah berubah.", show_alert=True)


async def group_my_orders(update, context):
    with connect_db() as con:
        rows=con.execute("SELECT * FROM order_groups WHERE user_id=? ORDER BY id DESC LIMIT 10",(update.effective_user.id,)).fetchall()
    if not rows: return False
    out=["📦 *ORDER GABUNGAN SAYA*"]
    for g in rows:
        with connect_db() as con:
            ps=con.execute("SELECT provider,pcs,list_status FROM order_group_providers WHERE group_id=?",(g["id"],)).fetchall()
        out.append(f"\n*#{g['id']}* • {g['status']}\nTotal {rp(g['total'])} • DP {rp(g['dp'])} • Sisa {rp(g['total']-g['dp'])}\n"+
                   "\n".join(f"• {p['provider']} {p['pcs']} PCS — {p['list_status']}" for p in ps))
    await update.message.reply_text("\n".join(out),parse_mode="Markdown")
    return True
# ===== akhir V4.2 =====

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
            body = "\n".join(f"#{r['id']} • {r['provider']} • {r['pcs']} PCS • {rp(r['total'])} • {r['status']}" for r in rows) or "Belum ada order lama."
            grouped = con.execute("SELECT id,total,dp,status FROM order_groups ORDER BY id DESC LIMIT 10").fetchall()
            if grouped:
                body += "\n\n📦 ORDER GABUNGAN\n" + "\n".join(
                    f"Gabungan #{g['id']} • {rp(g['total'])} • DP {rp(g['dp'])} • {g['status']}" for g in grouped
                )
        elif section == "finance":
            row = con.execute("SELECT COUNT(*) n, COALESCE(SUM(total),0) total, COALESCE(SUM(dp),0) dp FROM orders WHERE status!='DIBATALKAN'").fetchone()
            grouped = con.execute("SELECT COUNT(*) n, COALESCE(SUM(total),0) total, COALESCE(SUM(dp),0) dp FROM order_groups WHERE status!='DIBATALKAN'").fetchone()
            title = "💰 RINGKASAN KEUANGAN"
            body = (f"Order lama: {row['n']} • {rp(row['total'])}\n"
                    f"Order gabungan: {grouped['n']} • {rp(grouped['total'])}\n"
                    f"Total nilai order: {rp(row['total']+grouped['total'])}\n"
                    f"DP terjadwal: {rp(row['dp']+grouped['dp'])}\n"
                    "Catatan: nilai ini bukan verifikasi mutasi bank.")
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
    """Legacy command disabled to prevent bypassing the validated order workflow."""
    if admin_role(update.effective_user.id) not in {"OWNER", "ADMIN"}:
        await update.message.reply_text("Perintah khusus OWNER/ADMIN.")
        return
    await update.message.reply_text(
        "Perintah /approve versi lama dinonaktifkan demi keamanan alur order. "
        "Gunakan tombol persetujuan pada notifikasi order di panel admin."
    )


async def batal(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()
    await update.message.reply_text("Proses dibatalkan. Ketik /start.")
    return ConversationHandler.END



async def group_result_input(update, context):
    """Admin menginput hanya baris gagal; jumlah berhasil dihitung dari total dikurangi gagal."""
    gid=context.user_data.get("awaiting_group_result")
    if not gid:
        return False
    if admin_role(update.effective_user.id) not in {"OWNER","ADMIN","OPERATOR"}:
        context.user_data.pop("awaiting_group_result",None)
        return False

    raw=(update.message.text or "").strip()
    failed_rows=[]
    if raw.upper() not in {"TIDAK ADA", "TIDAK ADA YANG GAGAL", "0"}:
        allowed_reasons={"SALAH ICCID", "NOMOR TIDAK VALID"}
        seen=set()
        for line_no,line in enumerate(raw.splitlines(), start=1):
            parts=[x.strip() for x in line.split("|")]
            if len(parts)!=3:
                await update.message.reply_text(
                    f"Baris {line_no} belum sesuai. Gunakan: PROVIDER | NOMOR | ALASAN."
                )
                return True
            provider,number,reason=parts
            provider=provider.upper()
            reason=reason.upper()
            digits=re.sub(r"\D", "", number)
            if not provider or not digits or not (6 <= len(digits) <= 16):
                await update.message.reply_text(
                    f"Baris {line_no}: provider atau format nomor tidak terbaca. Periksa lalu kirim ulang."
                )
                return True
            if reason not in allowed_reasons:
                await update.message.reply_text(
                    f"Baris {line_no}: alasan harus SALAH ICCID atau NOMOR TIDAK VALID."
                )
                return True
            key=(provider,digits)
            if key in seen:
                await update.message.reply_text(f"Baris {line_no}: nomor duplikat untuk provider {provider}.")
                return True
            seen.add(key)
            failed_rows.append((provider, number, reason))

    with connect_db() as con:
        group=con.execute("SELECT user_id,status FROM order_groups WHERE id=?",(gid,)).fetchone()
        providers=con.execute(
            "SELECT provider,pcs FROM order_group_providers WHERE group_id=?", (gid,)
        ).fetchall()
        if not group or group["status"]!="SEDANG DIPROSES":
            context.user_data.pop("awaiting_group_result",None)
            await update.message.reply_text("Order tidak ditemukan atau statusnya sudah berubah.")
            return True
        quotas={r["provider"].upper(): int(r["pcs"]) for r in providers}
        counts={}
        for provider,number,reason in failed_rows:
            if provider not in quotas:
                await update.message.reply_text(f"Provider {provider} tidak ada dalam order #{gid}.")
                return True
            counts[provider]=counts.get(provider,0)+1
        for provider,count in counts.items():
            if count>quotas[provider]:
                await update.message.reply_text(
                    f"Jumlah gagal {provider} ({count}) melebihi jumlah order ({quotas[provider]})."
                )
                return True
        total=sum(quotas.values())
        failed=len(failed_rows)
        success=total-failed
        failed_detail="\n".join(
            f"• {provider} — {number}: {reason}" for provider,number,reason in failed_rows
        ) if failed_rows else "Tidak ada data gagal yang dilaporkan admin."
        result_note=(
            f"Berhasil (sisa hitungan): {success} PCS; gagal: {failed} PCS.\n"
            f"Daftar gagal:\n{failed_detail}"
        )
        con.execute("UPDATE order_groups SET status='SELESAI',result_note=? WHERE id=?",(result_note,gid))
        con.execute(
            "INSERT INTO admin_audit(actor_id,action,details,created_at) VALUES(?,?,?,?)",
            (update.effective_user.id,"HASIL_ORDER_GABUNGAN_GAGAL_SAJA",
             f"#{gid}: total {total}; dihitung berhasil {success}; gagal {failed}",
             datetime.now().isoformat(timespec="seconds"))
        )

    context.user_data.pop("awaiting_group_result",None)
    await update.message.reply_text(
        f"✅ Hasil order gabungan #{gid} tersimpan.\n"
        f"Gagal yang diinput: {failed} PCS.\n"
        f"Berhasil (total dikurangi gagal): {success} PCS."
    )
    member_message=(
        f"📊 HASIL ORDER GABUNGAN #{gid}\n\n"
        f"✅ Berhasil (hasil hitungan): {success} PCS\n"
        f"❌ Gagal: {failed} PCS\n"
        f"📦 Total: {total} PCS\n\n"
        f"DAFTAR GAGAL:\n{failed_detail}\n\n"
        "Catatan: jumlah berhasil adalah sisa hitungan dari total setelah dikurangi daftar gagal admin, "
        "bukan hasil deteksi otomatis operator. Alasan gagal dicatat sesuai pilihan admin.\nStatus: SELESAI"
    )
    await context.bot.send_message(group["user_id"],member_message)
    return True

async def group_text_router(update, context):
    if await group_result_input(update, context):
        return
    if await group_receive_list(update, context):
        return
    await menu_text(update, context)

async def group_or_legacy_receipt(update, context):
    if await group_receipt(update, context):
        return
    await bukti(update, context)

async def menu_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if await terima_hasil_order(update, context):
        return
    if await terima_list(update, context):
        return
    t = (update.message.text or "").strip()
    actions = {
        "💰 CEK HARGA": harga,
        "📋 FORMAT LIST": format_list,
        "📦 ORDER SAYA": order_saya,
        "▶️ LANJUT ORDER": lanjut_order,
        "🧾 PEMBAYARAN": pembayaran,
        "💸 CEK SISA BAYAR": group_payment_status,
        "📤 PANDUAN PELUNASAN": group_payment_guide,
        "🆘 ADMIN": bantuan,
    }
    if t in actions:
        await actions[t](update, context)
    else:
        await update.message.reply_text("Pilih tombol menu atau ketik /start.", reply_markup=menu())


def main():
    if not BOT_TOKEN:
        raise SystemExit("Isi BOT_TOKEN pada Environment Variables.")
    if ADMIN_ID <= 0 and OWNER_ID <= 0:
        raise SystemExit("Isi OWNER_ID atau ADMIN_ID dengan Telegram User ID pemilik bot.")
    init_db()
    init_group_tables()
    if not OCR_AVAILABLE:
        log.warning("OCR tidak aktif. Pasang Pillow, pytesseract, dan Tesseract OCR di server.")
    else:
        log.info("OCR tersedia; pemeriksaan otomatis hanya membaca gambar dan mencocokkan nominal. Konfirmasi admin tetap wajib.")

    app = Application.builder().token(BOT_TOKEN).build()
    registration = ConversationHandler(
        entry_points=[MessageHandler(filters.Regex(r"^📝 REGISTRASI$"), group_start)],
        states={
            G_PROVIDER: [CallbackQueryHandler(group_choose, pattern=r"^(gp:|gdone$|gadd$|gbatal$)")],
            G_PCS: [
                CallbackQueryHandler(group_confirm, pattern=r"^(gconfirm|gbatal)$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, group_pcs)
            ],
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
    app.add_handler(CallbackQueryHandler(group_admin_callback, pattern=r"^gadm:"))
    app.add_handler(CallbackQueryHandler(group_payment_callback, pattern=r"^gpay:"))
    app.add_handler(CallbackQueryHandler(proses_approve_callback, pattern=r"^adm:(dp|lunas|proses|hasil|batal|tolak_dp|tolak_lunas|setujui_list|tolak_list):\d+$"))
    app.add_handler(CommandHandler("cancel", batal))
    app.add_handler(registration)
    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.ALL, group_or_legacy_receipt))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, group_text_router))

    log.info("BOT LIST DSE aktif.")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
