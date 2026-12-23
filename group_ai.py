"""BIOMETRIK DSE group AI. Answers questions only; never changes orders, balances or payments."""
import asyncio, json, logging, os, re, time, urllib.request

logger = logging.getLogger("biometrik_dse.group_ai")
MODEL_API_KEY = os.getenv("MODEL_API_KEY", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip() or (MODEL_API_KEY if MODEL_API_KEY.startswith("AIza") else "")
GEMINI_MODEL = (os.getenv("GEMINI_MODEL") or "gemini-3.8-flash").strip()
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL = (os.getenv("OPENAI_MODEL") or "gpt-6-luna").strip()
BOT_USERNAME = os.getenv("BOT_USERNAME", "BioRegDSEBot").strip().lstrip("@")
PROMO_GROUP_ID = (os.getenv("PROMO_GROUP_ID") or os.getenv("ID_PROMO_GROUP") or os.getenv("ID_GROUP_PROMO") or "").strip()
AI_ENABLED = os.getenv("GROUP_AI_ENABLED", "1").strip().lower() not in ("0", "false", "no")
COOLDOWN = max(5, int(os.getenv("GROUP_AI_COOLDOWN", "20")))
_last, _last_group_reply, _lock = {}, 0.0, asyncio.Lock()
logger.info("Group AI config: enabled=%s provider=%s model=%s group_id_configured=%s", AI_ENABLED, "Gemini" if GEMINI_API_KEY else ("OpenAI" if OPENAI_API_KEY else "none"), GEMINI_MODEL if GEMINI_API_KEY else OPENAI_MODEL, bool(PROMO_GROUP_ID))

SYSTEM = """Kamu CS grup Telegram BIOMETRIK DSE. Jawab bahasa Indonesia santai, singkat, jelas, maksimal 6 baris pendek.
Fakta:
- Registrasi biometrik provider: IM3/Indosat, TRI/3ID, XL, AXIS, SMARTFREN. Telkomsel tidak dilayani.
- Order lewat PANEL ORDER di grup, pilih NORMAL/VIP lalu provider; LIST dikirim di chat pribadi bot, JANGAN di grup.
- Format LIST: nomor HP + spasi + 4 digit terakhir ICCID. Jangan minta data asli di grup.
- Jam kerja 08.00-00.00 WIB.
- Top up lewat chat pribadi bot; saldo bertambah setelah diverifikasi admin.
Aturan:
- Jangan menyebut angka harga/promo dari ingatan; arahkan cek PANEL ORDER / INFO & PROMO.
- Jangan mengaku bisa cek saldo, status order, atau memproses pembayaran.
- Jangan meminta nomor HP, LIST, NIK, KTP, OTP, PIN, password, API key, token, atau bukti pembayaran.
- Untuk pertanyaan di luar BIOMETRIK DSE, arahkan kembali ke layanan.
- Jika tidak tahu, katakan tidak tahu dan arahkan ke admin. Jangan mengarang.
- AI hanya memberi panduan; tidak mengubah data, saldo, order, pembayaran, atau pengaturan bot."""

def _is_for_ai(msg, text):
    low = text.lower().strip()
    if low.startswith(("/", "ai:", "ai ", "tanya ", "tanya:")):
        return low.startswith(("ai:", "ai ", "tanya ", "tanya:"))
    if BOT_USERNAME and ("@" + BOT_USERNAME.lower()) in low:
        return True
    reply = msg.reply_to_message
    return bool(reply and reply.from_user and reply.from_user.is_bot)

def _clean_question(text):
    t = re.sub(r"@" + re.escape(BOT_USERNAME), "", text, flags=re.I).strip()
    return re.sub(r"^(ai|tanya)\s*[: ]\s*", "", t, flags=re.I).strip()[:800]

def _contains_sensitive(text):
    return bool(
        re.search(r"(?<!\d)(?:\+?62|0)\d{8,13}(?!\d)", text)
        or re.search(r"(?<!\d)\d{8,}(?!\d)", text)
        or re.search(r"(?i)\b(?:otp|pin|password|kata sandi|api[_ -]?key|token)\s*[:=]", text)
        or re.search(r"(?i)\b(?:sk-[A-Za-z0-9_-]{12,}|AIza[A-Za-z0-9_-]{20,})", text)
    )

def _post(url, body, headers):
    req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers}, method="POST")
    with urllib.request.urlopen(req, timeout=35) as response:
        return json.loads(response.read().decode("utf-8"))

def _ask_gemini(q):
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
    body = {"systemInstruction": {"parts": [{"text": SYSTEM}]},
            "contents": [{"parts": [{"text": q}]}],
            "generationConfig": {"maxOutputTokens": 400, "temperature": 0.4}}
    data = _post(url, body, {"x-goog-api-key": GEMINI_API_KEY})
    return "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"]).strip()

def _ask_openai(q):
    body = {"model": OPENAI_MODEL, "instructions": SYSTEM, "input": q,
            "max_output_tokens": 400, "store": False}
    data = _post("https://api.openai.com/v1/responses", body,
                 {"Authorization": f"Bearer {OPENAI_API_KEY}"})
    answer = data.get("output_text") or ""
    if not answer:
        for item in data.get("output", []):
            for part in item.get("content", []):
                if part.get("type") == "output_text":
                    answer += part.get("text", "")
    return answer.strip()

async def maybe_answer_group_question(update, context) -> bool:
    global _last_group_reply
    if not AI_ENABLED:
        return False
    msg, user, chat = update.effective_message, update.effective_user, update.effective_chat
    if not msg or not user or not chat or user.is_bot or chat.type not in ("group", "supergroup"):
        return False
    # Restrict AI replies to the configured BIOMETRIK DSE group only.
    if not PROMO_GROUP_ID:
        logger.warning("PROMO_GROUP_ID kosong; AI grup dinonaktifkan.")
        return False
    try:
        if chat.id != int(PROMO_GROUP_ID):
            return False
    except ValueError:
        logger.error("PROMO_GROUP_ID tidak valid; AI grup dinonaktifkan.")
        return False

    text = (msg.text or msg.caption or "").strip()
    if not text or not _is_for_ai(msg, text):
        return False
    q = _clean_question(text)
    if len(q) < 3:
        await msg.reply_text("🤖 Tanya apa boss? Contoh: ai format list gimana?")
        return True
    if _contains_sensitive(q):
        await msg.reply_text("🔐 Jangan kirim nomor HP, LIST/ICCID, NIK, OTP, PIN, password, token, API key, atau bukti pembayaran di grup. Hapus data tersebut dan lanjutkan melalui chat pribadi bot.")
        return True

    now = time.monotonic()
    async with _lock:
        if now - _last.get(user.id, -9999) < COOLDOWN:
            await msg.reply_text(f"⏳ Sabar sebentar, tanya lagi {COOLDOWN} detik lagi ya.")
            return True
        if now - _last_group_reply < 3:
            return True
        _last[user.id], _last_group_reply = now, now

    if not GEMINI_API_KEY and not OPENAI_API_KEY:
        await msg.reply_text("⚠️ AI belum terhubung. Admin perlu memasang API key di Railway.")
        return True
    try:
        try:
            await context.bot.send_chat_action(chat.id, "typing")
        except Exception:
            pass
        if GEMINI_API_KEY:
            try:
                answer = await asyncio.to_thread(_ask_gemini, q)
            except Exception:
                logger.exception("Gemini gagal; mencoba OpenAI sebagai cadangan.")
                if not OPENAI_API_KEY:
                    raise
                answer = await asyncio.to_thread(_ask_openai, q)
        else:
            answer = await asyncio.to_thread(_ask_openai, q)
        await msg.reply_text("🤖 " + (answer or "Maaf, saya belum bisa jawab itu. Tanya admin ya.")[:1500])
    except Exception:
        logger.exception("Group AI gagal.")
        await msg.reply_text("❌ AI lagi gangguan, coba lagi sebentar atau tanya admin ya.")
    return True
