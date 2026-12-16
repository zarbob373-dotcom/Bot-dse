
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    u = update.effective_user

    with db() as c:
        c.execute(
            "INSERT INTO users(user_id, username) VALUES(?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET username=excluded.username",
            (u.id, u.username or u.full_name),
        )
        row = c.execute(
            "SELECT balance FROM users WHERE user_id=?",
            (u.id,)
        ).fetchone()

    text = (
        "✨ <b>SELAMAT DATANG</b> ✨\n\n"
        "<b>SILAHKAN PILIH PROVIDER ANDA</b>"
    )

    poster_path = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "biometrik_dse_menu.png"
    )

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
            text,
            parse_mode="HTML",
            reply_markup=provider_keyboard(),
        )
        
