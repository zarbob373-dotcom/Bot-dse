"""BIOMETRIK DSE - Tahap 1: menu utama dan pilihan provider.

Bot ini hanya menampilkan menu dan menerima pilihan provider.
Belum ada koneksi API operator atau proses registrasi otomatis.
"""

import logging
import os
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes

BASE_DIR = Path(__file__).resolve().parent
POSTER_PATH = BASE_DIR / "biometrik_dse_menu.png"
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()

PROVIDERS = {
    "im3": ("🟡 IM3", "Rp4.500"),
    "3id": ("🟣 3ID", "Rp4.500"),
    "smartfren": ("🔴 SMARTFREN", "Rp4.500"),
    "xl_axis": ("🔵 XL / AXIS", "Rp5.500"),
}

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("biometrik_dse")


def provider_keyboard() -> InlineKeyboardMarkup:
    rows = []
    for key, (label, price) in PROVIDERS.items():
        rows.append([InlineKeyboardButton(f"{label} — {price}", callback_data=f"provider:{key}")])
    return InlineKeyboardMarkup(rows)


WELCOME_TEXT = (
    "✨ <b>SELAMAT DATANG</b> ✨\n\n"
    "<b>SILAKAN PILIH PROVIDER ANDA</b>\n"
    "Tekan salah satu tombol provider di bawah ini."
)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    keyboard = provider_keyboard()
    if update.effective_message is None:
        return

    if POSTER_PATH.is_file():
        with POSTER_PATH.open("rb") as poster:
            await update.effective_message.reply_photo(
                photo=poster,
                caption=WELCOME_TEXT,
                parse_mode=ParseMode.HTML,
                reply_markup=keyboard,
            )
    else:
        # Fallback aman: jangan tampilkan pesan error/path internal kepada member.
        await update.effective_message.reply_text(
            WELCOME_TEXT,
            parse_mode=ParseMode.HTML,
            reply_markup=keyboard,
        )


async def provider_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None or not query.data:
        return

    await query.answer()
    _, provider_key = query.data.split(":", 1)
    provider = PROVIDERS.get(provider_key)
    if provider is None:
        await query.message.reply_text("Pilihan provider tidak dikenali. Silakan ketik /start.")
        return

    label, price = provider
    await query.message.reply_text(
        f"✅ <b>{label} DIPILIH</b>\n"
        f"💳 Tarif: <b>{price}/PCS</b>\n\n"
        "Menu pilihan provider sudah aktif. Tahap berikutnya akan menambahkan instruksi input data.",
        parse_mode=ParseMode.HTML,
    )


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_message:
        await update.effective_message.reply_text(
            "Gunakan /start untuk membuka menu utama BIOMETRIK DSE."
        )


def main() -> None:
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN belum diatur pada Environment Variables.")

    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CallbackQueryHandler(provider_selected, pattern=r"^provider:"))

    logger.info("BIOMETRIK DSE berjalan. Tahap 1: menu utama.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
    
