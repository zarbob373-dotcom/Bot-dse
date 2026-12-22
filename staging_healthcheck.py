"""Safe integration checks for the isolated Railway AI staging sandbox."""
import asyncio
import inspect
import json
import os
import sqlite3
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

data_dir = Path(os.getenv("RAILWAY_VOLUME_MOUNT_PATH") or "/data")
if not data_dir.is_dir():
    raise RuntimeError("The isolated staging volume is not mounted.")

database = data_dir / "biometrik_dse.sqlite3"
if not database.exists():
    with sqlite3.connect(database):
        pass

import bot  # noqa: E402

expected_slots = {"group_menu", "group_order", "member_welcome", "admin_welcome"}
if set(bot.AI_COPY_SLOTS) != expected_slots:
    raise AssertionError(f"Unexpected AI text slots: {sorted(bot.AI_COPY_SLOTS)}")
if not inspect.iscoroutinefunction(bot.generate_ai_copy):
    raise AssertionError("generate_ai_copy must remain asynchronous.")

# Initialize tables only in this sandbox's isolated SQLite file.
bot.init_db()

# Verify the AI copy is saved and read from the staging database.
bot.set_setting("ai_copy_group_menu", "STAGING COPY PERSISTENCE TEST")
if bot.get_ai_copy_text("group_menu") != "STAGING COPY PERSISTENCE TEST":
    raise AssertionError("AI copy setting did not persist in the staging database.")
bot.set_setting("ai_copy_group_menu", "")

# Mock the HTTP layer: no real OpenAI request and no billable API usage.
class FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return json.dumps({"output_text": "STAGING AI DRAFT TEST"}).encode("utf-8")


request_seen = {}
def fake_urlopen(request, timeout):
    request_seen["url"] = request.full_url
    request_seen["timeout"] = timeout
    request_seen["authorization"] = request.get_header("Authorization")
    request_seen["body"] = json.loads(request.data.decode("utf-8"))
    return FakeResponse()


real_urlopen = urllib.request.urlopen
real_api_key = bot.OPENAI_API_KEY
try:
    urllib.request.urlopen = fake_urlopen
    bot.OPENAI_API_KEY = "staging-dummy-key"
    generated = asyncio.run(bot.generate_ai_copy("group_menu", "buat lebih rapi"))
finally:
    urllib.request.urlopen = real_urlopen
    bot.OPENAI_API_KEY = real_api_key

if generated != "STAGING AI DRAFT TEST":
    raise AssertionError("Mocked AI response was not parsed correctly.")
if request_seen.get("url") != "https://api.openai.com/v1/responses":
    raise AssertionError("AI request did not target the Responses API endpoint.")
if request_seen["authorization"] != "Bearer staging-dummy-key":
    raise AssertionError("The Authorization header was not applied correctly.")
if request_seen["body"].get("store") is not False:
    raise AssertionError("The Responses API request must set store=false.")
if request_seen["body"].get("max_output_tokens") != 450:
    raise AssertionError("The AI output token limit changed unexpectedly.")

# Exercise the admin-only save/reset callbacks with fake Telegram objects.
class FakeMessage:
    def __init__(self):
        self.chat = SimpleNamespace(type="private")
        self.edited_text = None
        self.reply_text_value = None

    async def edit_text(self, text, **_kwargs):
        self.edited_text = text

    async def reply_text(self, text, **_kwargs):
        self.reply_text_value = text


class FakeQuery:
    def __init__(self, user_id, data):
        self.from_user = SimpleNamespace(id=user_id)
        self.data = data
        self.message = FakeMessage()
        self.answers = []

    async def answer(self, *args, **kwargs):
        self.answers.append((args, kwargs))


async def run_callback(user_id, data, user_data):
    query = FakeQuery(user_id, data)
    update = SimpleNamespace(callback_query=query)
    context = SimpleNamespace(user_data=user_data)
    await bot.admin_menu_callback(update, context)
    return query, context


previous_admin_ids = bot.ADMIN_IDS
try:
    bot.ADMIN_IDS = {111111}
    bot.set_setting("ai_copy_group_menu", "BEFORE ADMIN SAVE")
    unauthorized_query, _ = asyncio.run(
        run_callback(
            222222,
            "admin:ai_design_save",
            {"ai_design_draft": {"slot": "group_menu", "text": "UNAUTHORIZED CHANGE"}},
        )
    )
    if bot.get_ai_copy_text("group_menu") != "BEFORE ADMIN SAVE":
        raise AssertionError("A non-admin callback changed the saved copy.")
    if not unauthorized_query.answers or unauthorized_query.answers[0][1].get("show_alert") is not True:
        raise AssertionError("A non-admin callback was not rejected.")

    draft_context = {
        "ai_design_draft": {"slot": "group_menu", "text": "APPROVED STAGING COPY"},
        "ai_design_slot": "group_menu",
        "awaiting_ai_design_prompt": False,
    }
    save_query, saved_context = asyncio.run(
        run_callback(111111, "admin:ai_design_save", draft_context)
    )
    if bot.get_ai_copy_text("group_menu") != "APPROVED STAGING COPY":
        raise AssertionError("Admin save callback did not persist the approved text.")
    if "TEKS BERHASIL DISIMPAN" not in (save_query.message.edited_text or ""):
        raise AssertionError("Admin save callback did not show its success response.")
    if any(key in saved_context.user_data for key in ("ai_design_draft", "ai_design_slot", "awaiting_ai_design_prompt")):
        raise AssertionError("Admin save callback did not clear the draft state.")

    reset_query, _ = asyncio.run(
        run_callback(111111, "admin:ai_design_reset_group_menu", {})
    )
    if bot.get_ai_copy_text("group_menu") != bot.AI_COPY_SLOTS["group_menu"]["default"]:
        raise AssertionError("Admin reset callback did not restore the default copy.")
    if "dikembalikan" not in (reset_query.message.edited_text or ""):
        raise AssertionError("Admin reset callback did not show its confirmation.")
finally:
    bot.ADMIN_IDS = previous_admin_ids
    bot.set_setting("ai_copy_group_menu", "")

with bot.db_connect() as connection:
    db_check = connection.execute("PRAGMA quick_check").fetchone()[0]
if db_check != "ok":
    raise AssertionError(f"SQLite quick_check failed: {db_check}")

print(
    "PASS: module import; four AI slots; SQLite persistence; mocked Responses API; "
    "store=false; admin-only save; reset-to-default; SQLite quick_check.",
    flush=True,
)


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/health":
            self.send_error(404)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")

    def log_message(self, _format, *_args):
        return


HTTPServer(("0.0.0.0", 8080), HealthHandler).serve_forever()
