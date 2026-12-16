import os
import logging
from pathlib import Path

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes

TOKEN = os.environ["BOT_TOKEN"]
POSTER = Path(__file__).with_name("registrasi_poster.png")

logging.basicConfig(
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)

PROVIDERS = {
    "im3": ("IM3", 4500),
    "3id": ("3ID", 4500),
    "smartfren": ("SMARTFREN", 4500),
    "xl_axis": ("XL / AXIS", 5500),
}


def provider_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🟡 𝗜𝗠𝟯 — 𝗥𝗽𝟰.𝟱𝟬𝟬", callback_data="provider:im3")],
        [InlineKeyboardButton("🟣 𝟯𝗜𝗗 — 𝗥𝗽𝟰.𝟱𝟬𝟬", callback_data="provider:3id")],
        [InlineKeyboardButton("🔴 𝗦𝗠𝗔𝗥𝗧𝗙𝗥𝗘𝗡 — 𝗥𝗽𝟰.𝟱𝟬𝟬", callback_data="provider:smartfren")],
        [InlineKeyboardButton("🔵 𝗫𝗟 / 𝗔𝗫𝗜𝗦 — 𝗥𝗽𝟱.𝟱𝟬𝟬", callback_data="provider:xl_axis")],
    ])


def back_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⬅️ 𝗞𝗘𝗠𝗕𝗔𝗟𝗜 𝗞𝗘 𝗗𝗔𝗙𝗧𝗔𝗥", callback_data="back")]
    ])


def welcome_text():
    return """🤖 𝗕𝗜𝗢𝗠𝗘𝗧𝗥𝗜𝗞 𝗗𝗦𝗘
✦ 𝗥𝗘𝗚𝗜𝗦𝗧𝗥𝗔𝗦𝗜 ✦
━━━━━━━━━━━━━━━━━━

✨ 𝗦𝗘𝗟𝗔𝗠𝗔𝗧 𝗗𝗔𝗧𝗔𝗡𝗚 ✨

Silakan pilih provider layanan Anda.

🟡 𝗜𝗠𝟯 — 𝗥𝗽𝟰.𝟱𝟬𝟬
🟣 𝟯𝗜𝗗 — 𝗥𝗽𝟰.𝟱𝟬𝟬
🔴 𝗦𝗠𝗔𝗥𝗧𝗙𝗥𝗘𝗡 — 𝗥𝗽𝟰.𝟱𝟬𝟬
🔵 𝗫𝗟 / 𝗔𝗫𝗜𝗦 — 𝗥𝗽𝟱.𝟱𝟬𝟬

━━━━━━━━━━━━━━━━━━
⚡ 𝗖𝗘𝗣𝗔𝗧 • 𝗠𝗨𝗗𝗔𝗛 • 𝗧𝗘𝗥𝗔𝗧𝗨𝗥 ⚡"""


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = welcome_text()
    message = update.effective_message

    if POSTER.is_file():
        with POSTER.open("rb") as photo:
            await message.reply_photo(
                photo=photo,
                caption=text,
                reply_markup=provider_keyboard(),
            )
    else:
        await message.reply_text(text, reply_markup=provider_keyboard())


async def handle_buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.data == "back":
        await query.message.reply_text(
            welcome_text(),
            reply_markup=provider_keyboard(),
        )
        return

    if not query.data.startswith("provider:"):
        return

    provider_key = query.data.split(":", 1)[1]
    provider = PROVIDERS.get(provider_key)

    if provider is None:
        await query.answer("Provider tidak ditemukan.", show_alert=True)
        return

    name, price = provider
    price_text = f"{price:,}".replace(",", ".")
    response = f"""✅ 𝗣𝗥𝗢𝗩𝗜𝗗𝗘𝗥 𝗗𝗜𝗣𝗜𝗟𝗜𝗛

🏷️ Provider: 𝗗𝗦𝗘 {name}
💰 Harga: 𝗥𝗽{price_text}

━━━━━━━━━━━━━━━━━━
ℹ️ Ini masih menu uji coba.
Belum ada transaksi, pemotongan saldo, atau koneksi ke sistem operator.

Tekan tombol di bawah untuk memilih provider lain."""

    await query.message.reply_text(response, reply_markup=back_keyboard())


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = """☎️ 𝗕𝗔𝗡𝗧𝗨𝗔𝗡

Menu ini masih dalam tahap uji coba.
Silakan hubungi admin bot untuk bantuan."""
    await update.effective_message.reply_text(text)


def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN belum diatur pada Railway Variables.")

    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CallbackQueryHandler(handle_buttons))

    logger.info("BIOMETRIK DSE bot berjalan.")
    app.run_polling()


if __name__ == "__main__":
    main()
