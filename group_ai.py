"""AI help desk for BIOMETRIK DSE group chats.

This module only answers member questions. It never reads or changes orders,
balances, payments, provider settings, or the persistent database.
"""
import asyncio
import html
import json
import logging
import os
import re
import urllib.error
import urllib.request

from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import ContextTypes

logger = logging.getLogger("biometrik_dse.group_ai")
# Prefer the documented Meta variable; fall back to the pre-existing Railway variable name.
_API_KEY = (os.getenv("MODEL_API_KEY") or os.getenv("OPENAI_API_KEY") or "").strip()
_MODEL = (os.getenv("GROUP_AI_MODEL") or "muse-spark-1.3").strip()
_GROUP_ID = (os.getenv("PROMO_GROUP_ID") or os.getenv("ID_PROMO_GROUP") or os.getenv("ID_GROUP_PROMO") or "").strip()
_BOT_USERNAME = (os.getenv("BOT_USERNAME") or "BioRegDSEBot").strip().lstrip("@").lower()

# Safe startup diagnostic: report only presence and provider-format status, never the key.
if not _API_KEY:
    logger.warning("Meta Model API key check: missing")
else:
    logger.info("Meta Model API key check: present=%s expected_meta_prefix=%s", True, _API_KEY.startswith("LLM_"))
_LAST_REPLY_BY_USER = {}
_LAST_GROUP_REPLY = 0.0
_LOCK = asyncio.Lock()

_SYSTEM = """Anda adalah AI Asisten resmi BIOMETRIK DSE di grup Telegram.
Jawab dalam bahasa Indonesia yang sopan, singkat, jelas, dan mudah dibaca di ponsel.
Bantu pertanyaan tentang cara memakai PANEL MENU dan PANEL ORDER, format LIST,
top up, bukti pembayaran, saldo, status order, provider, promo, dan antrian.

Aturan fakta dan keamanan:
- Jangan mengarang status transaksi, saldo, harga, promo aktif, waktu proses, posisi antrian,
  hasil pengerjaan, atau penyebab gangguan yang belum dibuktikan.
- Untuk saldo, riwayat, bukti pembayaran, dan detail transaksi, arahkan member memakai
  tombol terkait di PANEL MENU atau chat pribadi bot. Jangan meminta data transaksi di grup.
- LIST, nomor HP, ICCID, bukti transfer, OTP, PIN, password, token, dan API key tidak boleh
  diminta atau diproses di grup. Minta pengguna menghapus data sensitif dan mengirim LIST
  hanya melalui chat pribadi bot setelah memilih provider di PANEL ORDER.
- Format LIST adalah nomor HP diikuti spasi dan 4 digit ICCID, satu entri per baris;
  kirim melalui chat pribadi bot, bukan grup.
- Top up dilakukan melalui chat pribadi bot dan saldo baru bertambah setelah diverifikasi admin.
- AI hanya memberi panduan. AI tidak dapat memperbaiki kode, memeriksa server langsung,
  mengubah menu, menyetujui pembayaran, memproses order, atau mengubah saldo.
- Jika tombol atau layanan benar-benar gagal, sarankan mencoba sekali lagi, menyebutkan
  nama tombol dan pesan error tanpa data pribadi, lalu menghubungi admin melalui tombol
  HUBUNGI ADMIN. Jangan menyuruh mengirim data sensitif.
- Jangan mengklaim sudah memperbaiki atau mengecek sistem.
- Jangan memberi informasi harga atau janji promo kecuali informasinya ada di pesan pengguna
  dan masih jelas konteksnya. Arahkan cek panel promo untuk informasi terbaru.
Berikan jawaban langsung, bukan uraian panjang. Maksimal sekitar 1200 karakter."""

def _looks_sensitive(text: str) -> bool:
    # Phone-like strings, long numeric identifiers, and credential-like content are not sent to AI.
    if re.search(r"(?<!\d)(?:\+?62|0)\d{8,13}(?!\d)", text):
        return True
    if re.search(r"(?<!\d)\d{8,}(?!\d)", text):
        return True
    if re.search(r"(?i)\b(?:otp|pin|password|kata sandi|api[_ -]?key|token)\s*[:=]", text):
        return True
    return False

def _is_question(text: str, username: str) -> bool:
    lowered = text.lower()
    if username and re.search(r"(?<!\w)@" + re.escape(username) + r"\b", lowered):
        return True
    keywords = (
        "kenapa", "mengapa", "bagaimana", "gimana", "cara ", "error", "kendala",
        "masalah", "tidak bisa", "gak bisa", "ga bisa", "belum jalan", "macet",
        "gagal", "rusak", "tolong", "bantu", "help", "tidak berfungsi",
        "tidak muncul", "tidak masuk", "belum diproses", "antrian", "top up",
        "saldo", "order", "promo", "provider", "tombol", "bot "
    )
    return "?" in text or any(word in lowered for word in keywords)

async def _ask_ai(question: str) -> str:
    if not _API_KEY:
        raise RuntimeError("Layanan AI belum dikonfigurasi oleh admin.")
    payload = {
        "model": _MODEL,
        "instructions": _SYSTEM,
        "input": question[:1400],
        "max_output_tokens": 500,
        "store": False,
    }
    request = urllib.request.Request(
        "https://api.meta.ai/v1/responses",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {_API_KEY}", "Content-Type": "application/json"},
        method="POST",
    )
    def _send():
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                logger.info("Meta Model API request succeeded: HTTP %s model=%s", response.status, _MODEL)
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            # Log the provider's safe error message (never request headers or credentials)
            # so authentication/configuration failures can be diagnosed without exposing the API key.
            try:
                error_data = json.loads(exc.read(2048).decode("utf-8", errors="replace"))
                error_message = str((error_data.get("error") or {}).get("message") or "")
                error_message = re.sub(r"LLM_[A-Za-z0-9_-]{8,}", "[REDACTED_API_KEY]", error_message)
                error_message = error_message[:400]
            except Exception:
                error_message = ""
            logger.warning("Group AI API returned HTTP %s: %s", exc.code, error_message or "no provider message")
            raise RuntimeError("Layanan AI sedang tidak dapat menjawab. Silakan coba lagi nanti.") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError("Koneksi layanan AI sedang bermasalah. Silakan coba lagi nanti.") from exc
    data = await asyncio.to_thread(_send)
    answer = str(data.get("output_text") or "").strip()
    if not answer:
        parts = []
        for item in data.get("output", []):
            if isinstance(item, dict) and item.get("type") == "message":
                for part in item.get("content", []):
                    if isinstance(part, dict) and part.get("type") == "output_text":
                        parts.append(str(part.get("text") or ""))
        answer = "\n".join(parts).strip()
    answer = re.sub(r"<[^>]{1,120}>", "", answer).replace("\x00", "").strip()
    if not answer:
        raise RuntimeError("AI belum menghasilkan jawaban. Silakan coba lagi.")
    return answer[:3500]

async def maybe_answer_group_question(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Answer relevant group questions; leave ordinary conversation and private workflows alone."""
    global _LAST_GROUP_REPLY
    message = update.effective_message
    chat = update.effective_chat
    user = update.effective_user
    if not message or not chat or not user or user.is_bot:
        return False
    if chat.type not in {"group", "supergroup"}:
        return False
    if not _GROUP_ID:
        return False
    try:
        if chat.id != int(_GROUP_ID):
            return False
    except ValueError:
        logger.error("PROMO_GROUP_ID tidak valid; AI grup dinonaktifkan.")
        return False
    text = (message.text or message.caption or "").strip()
    if not text or text.startswith("/"):
        return False
    if len(text) > 1600 or not _is_question(text, _BOT_USERNAME):
        return False
    if _looks_sensitive(text):
        await message.reply_text(
            "🔐 Demi keamanan, jangan kirim nomor HP, LIST/ICCID, OTP, PIN, password, "
            "atau data pembayaran di grup. Hapus pesan yang berisi data tersebut dan "
            "lanjutkan melalui chat pribadi bot."
        )
        return True

    loop = asyncio.get_running_loop()
    now = loop.time()
    async with _LOCK:
        previous_user = _LAST_REPLY_BY_USER.get(user.id, 0.0)
        if now - previous_user < 12 or now - _LAST_GROUP_REPLY < 3:
            return True
        _LAST_REPLY_BY_USER[user.id] = now
        _LAST_GROUP_REPLY = now

    try:
        await context.bot.send_chat_action(chat_id=chat.id, action=ChatAction.TYPING)
        answer = await _ask_ai(text)
        await message.reply_text("🤖 <b>AI ASISTEN BIOMETRIK DSE</b>\n━━━━━━━━━━━━━━━━━━\n" + html.escape(answer),
                                 parse_mode="HTML", disable_web_page_preview=True)
        logger.info("Group AI answer delivered successfully to Telegram group.")
    except Exception as exc:
        logger.warning("Group AI reply failed: %s", type(exc).__name__)
        await message.reply_text(
            "🤖 AI Asisten sedang belum bisa menjawab. Silakan coba kembali beberapa saat lagi "
            "atau tekan HUBUNGI ADMIN di panel grup. Jangan kirim data pribadi di grup."
        )
    return True
