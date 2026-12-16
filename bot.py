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
    rows.append([InlineKeyboardButton("❌ Batal", callback_data="provider:cancel")])
    return InlineKeyboardMarkup(rows)


def add_provider_keyboard(selected: list[str]) -> InlineKeyboardMarkup:
    rows = []
    for key, (label, price) in PROVIDERS.items():
        if key not in selected:
            rows.append([InlineKeyboardButton(f"{label} — {price}", callback_data=f"provider:{key}")])
    rows.append([InlineKeyboardButton("✅ Selesai memilih", callback_data="provider:done")])
    rows.append([InlineKeyboardButton("❌ Batal", callback_data="provider:cancel")])
    return InlineKeyboardMarkup(rows)


def selected_provider_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ Tambah Provider", callback_data="provider:add")],
        [InlineKeyboardButton("✅ Selesai memilih", callback_data="provider:done")],
        [InlineKeyboardButton("❌ Batal", callback_data="provider:cancel")],
    ])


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
    if query is None or not query.data or query.message is None:
        return

    await query.answer()
    action = query.data.split(":", 1)[1]
    selected = context.user_data.setdefault("selected_providers", [])

    if action == "cancel":
        context.user_data.pop("selected_providers", None)
        await query.message.reply_text(
            "❌ <b>PROSES DIBATALKAN</b>\n\n"
            "Pilihan provider telah dihapus. Ketik /start jika ingin memulai kembali.",
            parse_mode=ParseMode.HTML,
        )
        return

    if action == "add":
        await query.message.reply_text(
            "➕ <b>TAMBAH PROVIDER</b>\n\n"
            "Silakan pilih provider tambahan. Provider yang sudah dipilih tidak ditampilkan lagi.",
            parse_mode=ParseMode.HTML,
            reply_markup=add_provider_keyboard(selected),
        )
        return

    if action == "done":
        if not selected:
            await query.message.reply_text("Belum ada provider yang dipilih. Silakan pilih provider terlebih dahulu.")
            return
        summary = "\n".join(
            f"• {PROVIDERS[key][0]} — {PROVIDERS[key][1]}/PCS" for key in selected
        )
        await query.message.reply_text(
            "🎉 <b>PILIHAN PROVIDER SELESAI</b>\n\n"
            f"{summary}\n\n"
            "Pilihan provider Anda sudah dicatat oleh bot.",
            parse_mode=ParseMode.HTML,
        )
        context.user_data.pop("selected_providers", None)
        return

    provider = PROVIDERS.get(action)
    if provider is None:
        await query.message.reply_text("Pilihan provider tidak dikenali. Silakan ketik /start.")
        return

    if action in selected:
        await query.message.reply_text(
            f"ℹ️ {provider[0]} sudah ada dalam daftar pilihan Anda.",
            reply_markup=selected_provider_keyboard(),
        )
        return

    selected.append(action)
    label, price = provider
    chosen = "\n".join(f"• {PROVIDERS[key][0]} — {PROVIDERS[key][1]}/PCS" for key in selected)
    await query.message.reply_text(
        f"✅ <b>{label} BERHASIL DIPILIH</b>\n"
        f"💳 Tarif: <b>{price}/PCS</b>\n\n"
        "<b>DAFTAR PROVIDER ANDA:</b>\n"
        f"{chosen}\n\n"
        "Anda dapat menambahkan provider lain atau menyelesaikan pilihan.",
        parse_mode=ParseMode.HTML,
        reply_markup=selected_provider_keyboard(),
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
