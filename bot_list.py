#!/usr/bin/env python3
"""
BOT LIST DSE - V4.2 PEMBAYARAN TUNTAS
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

    re
