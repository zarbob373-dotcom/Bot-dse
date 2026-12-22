"""Safe boot checks for the isolated Railway AI staging sandbox."""
import inspect
import os
import sqlite3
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

print(
    "AI staging import OK; four approved text slots; isolated SQLite file present.",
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
