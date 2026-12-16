import os
import logging
from pathlib import Path

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes

TOKEN = os.environ["BOT_TOKEN"]
POSTER = Path(__file__).with_name("registrasi_poster.png")

PROVIDERS = {
    "im3": ("IM3", 4500),
    "3id": ("3ID", 4500),
    "smartfren": ("SMARTFREN", 4500),
    "xl_axis": ("XL / AXIS", 5500),
}

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
log = logging.getLogger(__name__)


def registration_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🟡 IM3 — Rp4.500", callback_data="provider:im3")],
        [InlineKeyboardButton("🟣 3ID — Rp4.500", callback_data="provider:3id")],
        [InlineKeyboardButton("🔴 SMARTFREN — Rp4.500", callback_data="provider:smartfren")],
        [InlineKeyboardButton("🔵 XL / AXIS — Rp5.500", callback_data="provider:xl_axis")],
        [InlineKeyboardButton("⬅️ MENU UTAMA", callback_data="home")],
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    caption = (
        "🤖 *BIOMETRIK DSE — REGISTRASI*\\n\\n"
        "Silakan pilih provider untuk melihat harga layanan.\\n"
        "Harga yang tampil merupakan harga uji coba sesuai daftar yang diberikan."
    )
    if POSTER.exists():
        with POSTER.open("rb") as photo:
            await update.message.reply_photo(
                photo=photo,
                caption=caption,
                reply_markup=registration_keyboard(),
                parse_mode="Markdown",
            )
    else:
        await update.message.reply_text(
            caption, reply_markup=registration_keyboard(), parse_mode="Markdown"
        )


async def buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.data == "home":
        await query.edit_message_caption(
            caption="🤖 *BIOMETRIK DSE — REGISTRASI*\\n\\nPilih provider:",
            reply_markup=registration_keyboard(),
            parse_mode="Markdown",
        )
        return

    if query.data.startswith("provider:"):
        key = query.data.split(":", 1)[1]
        if key not in PROVIDERS:
            await query.answer("Pilihan tidak dikenal.", show_alert=True)
            return
        name, price = PROVIDERS[key]
        text = (
            f"✅ *Provider dipilih: {name}*\\n"
            f"💵 Harga uji coba: *Rp{price:,}*\\n\\n"
            "Ini masih tahap demo tampilan. Belum ada transaksi, pemotongan saldo, "
            "atau koneksi ke sistem operator.\\n\\n"
            "Tekan KEMBALI untuk memilih provider lain."
        ).replace(",", ".")
        await query.edit_message_caption(
            caption=text,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("⬅️ KEMBALI KE DAFTAR", callback_data="home")]
            ]),
            parse_mode="Markdown",
        )


def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN belum diatur di Environment Variables.")
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(buttons))
    app.run_polling()


if __name__ == "__main__":
    main()
