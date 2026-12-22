"""Select the safe mock harness or a real Telegram staging bot."""
import os
import sqlite3
import sys
from pathlib import Path

from dotenv import load_dotenv

base_dir = Path(__file__).resolve().parent
load_dotenv(base_dir / ".env", override=False)

staging_mode = os.getenv("STAGING_MODE", "").strip() == "1"
bot_token = os.getenv("BOT_TOKEN", "").strip()

if not staging_mode or not bot_token:
    print(
        "Safe staging checks active. Set STAGING_MODE=1 and a dedicated BotFather test BOT_TOKEN in this sandbox's private .env to run Telegram staging.",
        flush=True,
    )
    os.execv(sys.executable, [sys.executable, str(base_dir / "staging_healthcheck.py")])

data_dir = Path(
    os.getenv("RAILWAY_VOLUME_MOUNT_PATH")
    or os.getenv("DSE_DATA_DIR")
    or "/data"
)
if not data_dir.is_dir():
    raise RuntimeError("Staging data volume is not mounted; refusing to start.")

database = data_dir / "biometrik_dse.sqlite3"
if not database.exists():
    with sqlite3.connect(database):
        pass

print(
    "Starting isolated Telegram staging bot. Use only a test group and test accounts.",
    flush=True,
)
os.execv(sys.executable, [sys.executable, str(base_dir / "bot.py")])
