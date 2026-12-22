"""Safe boot and mocked integration checks for the isolated Railway AI staging sandbox."""
import asyncio
import inspect
import json
import os
import sqlite3
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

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

# Create the schema only on this sandbox's empty test volume.
bot.init_db()

# Verify copy persistence without touching any production database.
bot.set_setting("ai_copy_group_menu", "STAGING COPY PERSISTENCE TEST")
if bot.get_ai_copy_text("group_menu") != "STAGING COPY PERSISTENCE TEST":
    raise AssertionError("AI copy setting did not persist in the staging database.")
bot.set_setting("ai_copy_group_menu", "")

# Mock urllib so this test cannot make a real OpenAI request or incur API usage.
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

with bot.db_connect() as connection:
    db_check = connection.execute("PRAGMA quick_check").fetchone()[0]
if db_check != "ok":
    raise AssertionError(f"SQLite quick_check failed: {db_check}")

print(
    "PASS: module import; four AI slots; staging SQLite persistence; "
    "mocked Responses API request; store=false; SQLite quick_check.",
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
