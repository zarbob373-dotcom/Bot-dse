"""BIOMETRIK DSE - notifikasi animasi promo di grup.

Deep-link provider membuka chat pribadi dan menampilkan tutorial teks MASUKKAN LIST.
GIF notifikasi promo looping tampil di grup sampai diganti pemberitahuan berikutnya.
Pesan promo dasar dan khusus tetap dihapus setelah 10 menit sesuai jadwal.
Pemeriksaan prefix hanya indikasi awal, bukan verifikasi operator resmi.
"""

import asyncio
import io
import logging
import os
import re
import json
import html
import uuid
from pathlib import Path
from datetime import datetime as dt_datetime, time as dt_time
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont
try:
    import pytesseract
except ImportError:
    pytesseract = None

from telegram import (InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup, ReplyKeyboardRemove, Update)
from telegram.constants import ChatAction, ParseMode
from telegram.error import BadRequest, NetworkError, RetryAfter
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, TypeHandler, filters

BASE_DIR = Path(__file__).resolve().parent
try:
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR / ".env")
except ImportError:
    pass

# Load .env before importing group AI so its API key is read after environment setup.
from group_ai import maybe_answer_group_question
POSTER_PATH = BASE_DIR / "biometrik_dse_menu_gold.jpg"  # poster menu/provider tema hitam-emas
VIP_POSTER_PATH = BASE_DIR / "promo_vip_dse.png"  # poster resmi promo VIP dari repository
PROMO_GROUP_ID = (os.getenv("PROMO_GROUP_ID") or os.getenv("ID_PROMO_GROUP") or os.getenv("ID_GROUP_PROMO") or "").strip()
QRIS_PATH = BASE_DIR / "qris_dse_store.jpg"
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
BOT_USERNAME = os.getenv("BOT_USERNAME", "BioRegDSEBot").strip().lstrip("@")
DANA_NUMBER = "089673476666"
SPECIAL_PROMO_TEXT = (os.getenv("SPECIAL_PROMO_TEXT") or "⚡ PROMO KHUSUS BIOMETRIK DSE\n\nCek menu INFO & PROMO di chat pribadi bot untuk melihat informasi promo terbaru.").strip()
ADMIN_IDS = {int(x.strip()) for x in (os.getenv("ADMIN_IDS") or os.getenv("ID_ADMIN") or "").split(",") if x.strip().isdigit()}
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_MODEL = (os.getenv("OPENAI_MODEL") or "gpt-6-luna").strip()
AI_COPY_SLOTS = {
    "group_menu": {"label": "PANEL MENU DI GRUP", "default": "🟦 PANEL MENU BIOMETRIK DSE\n━━━━━━━━━━━━━━━━━━\nPilih layanan member di bawah ini. Data pribadi dibuka melalui chat pribadi bot."},
    "group_order": {"label": "PANEL ORDER DI GRUP", "default": "🟨 PANEL ORDER BIOMETRIK DSE\n━━━━━━━━━━━━━━━━━━\nPilih NORMAL, VIP, atau PROMO. Harga provider tampil pada pilihan berikutnya.\n\n📋 Format LIST: nomor HP + spasi + 4 digit ICCID. Kirim data hanya di chat pribadi bot."},
    "member_welcome": {"label": "PESAN PEMBUKA MEMBER", "default": "🤖 BIOMETRIK DSE\n━━━━━━━━━━━━━━━━━━\nUntuk memesan, pilih provider melalui PANEL ORDER di grup BIOMETRIK DSE. Setelah memilih NORMAL/VIP dan provider, chat ini akan meminta LIST Anda.\n\n🔐 Jangan kirim nomor telepon atau LIST di grup. Jangan bagikan PIN, kata sandi, atau OTP."},
    "admin_welcome": {"label": "PESAN PEMBUKA ADMIN", "default": "⚙️ MENU UTAMA ADMIN — BIOMETRIK DSE\n━━━━━━━━━━━━━━━━━━\nMenu admin tersedia di bagian bawah kolom chat. Pilih panel yang ingin dibuka."},
}

# In production, fail closed when the persistent volume is missing.
# Never silently create a temporary database: that can make existing balances look empty.
RAILWAY_RUNTIME = bool(os.getenv("RAILWAY_ENVIRONMENT_ID") or os.getenv("RAILWAY_PROJECT_ID"))
if RAILWAY_RUNTIME:
    DB_DIR = Path(os.getenv("RAILWAY_VOLUME_MOUNT_PATH") or os.getenv("DSE_DATA_DIR") or "/data")
    if not DB_DIR.is_dir():
        raise RuntimeError(
            f"Persistent data volume is not mounted at {DB_DIR}; refusing to start on temporary storage."
        )
else:
    DB_DIR = Path(os.getenv("DSE_DATA_DIR") or "/data")
    if not DB_DIR.exists():
        DB_DIR = BASE_DIR
    DB_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DB_DIR / "biometrik_dse.sqlite3"
if RAILWAY_RUNTIME and not DB_PATH.is_file():
    raise RuntimeError(
        f"Persistent SQLite database is missing at {DB_PATH}; refusing to initialize a blank production database."
    )


def db_connect(timeout: int = 30):
    """Open SQLite with a consistent lock wait to tolerate brief concurrent writes."""
    import sqlite3
    conn = sqlite3.connect(DB_PATH, timeout=timeout)
    conn.execute("PRAGMA busy_timeout=30000")
    return conn
PENDING_STAGE6 = {}
PENDING_STAGE8_ORDERS = {}  # payment proof awaiting admin decision; keyed by member Telegram ID
PENDING_STAGE8_COLLECTING = set()
PENDING_STAGE8_ADMIN_INPUT = {}  # admin_id -> member_id awaiting combined result list
STAGE8_SENDING = set()  # prevent duplicate recap delivery / double debit
STAGE5_PROCESS_NOTIFIED = set()  # member IDs already notified for processing
PENDING_STAGE8_DRAFTS = {}  # member_id -> validated result draft, persisted in SQLite
HEALTH_ALERT_LAST_SENT = {}  # category -> monotonic timestamp; throttles group alerts
GROUP_SUCCESS_RECAP_LOCK = asyncio.Lock()  # serialize cumulative group recap GIF sends
GROUP_QUEUE_STATUS_LOCK = asyncio.Lock()  # serialize group queue GIF refreshes


def init_db() -> None:
    import sqlite3
    with db_connect() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("""CREATE TABLE IF NOT EXISTS member_balances (
            user_id INTEGER PRIMARY KEY, balance INTEGER NOT NULL DEFAULT 0)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS member_reward_awards (
            member_id INTEGER NOT NULL, tier_key TEXT NOT NULL,
            awarded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(member_id,tier_key))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS member_free_registration_wallet (
            member_id INTEGER PRIMARY KEY, balance_pcs INTEGER NOT NULL DEFAULT 0 CHECK(balance_pcs >= 0))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS member_free_registration_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            member_id INTEGER NOT NULL,
            event_type TEXT NOT NULL CHECK(event_type IN ('OPENING_BALANCE','REWARD_CREDIT','ORDER_DEBIT','ADMIN_ADJUSTMENT')),
            delta_pcs INTEGER NOT NULL,
            balance_after INTEGER NOT NULL CHECK(balance_after >= 0),
            reference TEXT NOT NULL UNIQUE,
            tier_key TEXT,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_free_registration_ledger_member ON member_free_registration_ledger(member_id,id)")
        conn.execute("""CREATE TABLE IF NOT EXISTS member_free_registration_lots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            member_id INTEGER NOT NULL,
            grant_ref TEXT NOT NULL UNIQUE,
            tier_key TEXT,
            granted_pcs INTEGER NOT NULL CHECK(granted_pcs > 0),
            remaining_pcs INTEGER NOT NULL CHECK(remaining_pcs >= 0),
            granted_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK(status IN ('ACTIVE','EXPIRED','DEPLETED'))
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_free_registration_lots_member_expiry ON member_free_registration_lots(member_id,status,expires_at,id)")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_free_registration_ledger_no_update
            BEFORE UPDATE ON member_free_registration_ledger
            BEGIN SELECT RAISE(ABORT,'Bonus ledger is immutable'); END""")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_free_registration_ledger_no_delete
            BEFORE DELETE ON member_free_registration_ledger
            BEGIN SELECT RAISE(ABORT,'Bonus ledger is immutable'); END""")
        # One-time opening snapshot: preserve current balances without fabricating old transactions.
        ledger_seeded = conn.execute(
            "SELECT value FROM dse_settings WHERE key='free_registration_ledger_initialized'"
        ).fetchone()
        if not ledger_seeded:
            existing_wallets = conn.execute(
                "SELECT member_id,balance_pcs FROM member_free_registration_wallet WHERE balance_pcs<>0"
            ).fetchall()
            for ledger_member_id, ledger_balance in existing_wallets:
                conn.execute(
                    "INSERT OR IGNORE INTO member_free_registration_ledger"
                    "(member_id,event_type,delta_pcs,balance_after,reference,note) VALUES(?,?,?,?,?,?)",
                    (int(ledger_member_id),'OPENING_BALANCE',int(ledger_balance),int(ledger_balance),
                     f"opening:{int(ledger_member_id)}",
                     "Saldo bonus saat buku besar permanen mulai diterapkan; transaksi historis sebelumnya tidak tersedia.")
                )
            conn.execute(
                "INSERT OR REPLACE INTO dse_settings(key,value) VALUES('free_registration_ledger_initialized','1')"
            )
        conn.execute("""CREATE TABLE IF NOT EXISTS stage8_recap (
            id INTEGER PRIMARY KEY AUTOINCREMENT, member_id INTEGER NOT NULL,
            member_name TEXT, total_charge INTEGER NOT NULL, wallet_used INTEGER NOT NULL,
            remaining_due INTEGER NOT NULL, success_count INTEGER NOT NULL,
            failed_count INTEGER NOT NULL, details TEXT NOT NULL, is_paid INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS stage8_dues_payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT, recap_id INTEGER NOT NULL UNIQUE,
            member_id INTEGER NOT NULL, amount INTEGER NOT NULL, admin_id INTEGER NOT NULL,
            paid_at TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS finance_income (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ref TEXT NOT NULL UNIQUE,
            member_id INTEGER,
            member_name TEXT,
            amount INTEGER NOT NULL CHECK(amount > 0),
            category TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS dse_settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL)""")
        # Legacy bonus balances have no reliable grant timestamp. Disable them once,
        # preserve their history in the immutable ledger, and never carry them forward.
        expiry_migration = conn.execute(
            "SELECT value FROM dse_settings WHERE key='free_registration_24h_initialized'"
        ).fetchone()
        if not expiry_migration:
            legacy_rows = conn.execute(
                "SELECT member_id,balance_pcs FROM member_free_registration_wallet WHERE balance_pcs>0"
            ).fetchall()
            for legacy_member, legacy_balance in legacy_rows:
                legacy_member, legacy_balance = int(legacy_member), int(legacy_balance)
                conn.execute(
                    "UPDATE member_free_registration_wallet SET balance_pcs=0 WHERE member_id=?",
                    (legacy_member,)
                )
                conn.execute(
                    "INSERT OR IGNORE INTO member_free_registration_ledger"
                    "(member_id,event_type,delta_pcs,balance_after,reference,note) VALUES(?,?,?,?,?,?)",
                    (legacy_member,'ADMIN_ADJUSTMENT',-legacy_balance,0,
                     f"legacy-bonus-disabled:{legacy_member}",
                     "Saldo bonus lama dinonaktifkan saat kebijakan masa berlaku 24 jam diterapkan; tanggal pemberian historis tidak tersedia.")
                )
            conn.execute(
                "INSERT OR REPLACE INTO dse_settings(key,value) VALUES('free_registration_24h_initialized','1')"
            )
        conn.execute("""CREATE TABLE IF NOT EXISTS member_registry (
            user_id INTEGER PRIMARY KEY, first_seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS member_directory (
            user_id INTEGER PRIMARY KEY, full_name TEXT NOT NULL DEFAULT '', username TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS admin_activity_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, admin_id INTEGER NOT NULL, action TEXT NOT NULL,
            target_member_id INTEGER, detail TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS member_notifications (
            user_id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS member_tutorial_notifications (
            user_id INTEGER PRIMARY KEY, chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS member_notice_state (
            user_id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS group_animation_notice (
            slot INTEGER PRIMARY KEY CHECK(slot=1), chat_id INTEGER NOT NULL,
            message_id INTEGER NOT NULL, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS member_activity_messages (
            user_id INTEGER NOT NULL, chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(user_id,chat_id,message_id))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS pending_workflows (
            kind TEXT NOT NULL, user_id INTEGER NOT NULL, payload TEXT NOT NULL,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(kind,user_id))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS wallet_debit_ledger (
            ref TEXT PRIMARY KEY, user_id INTEGER NOT NULL, amount INTEGER NOT NULL CHECK(amount >= 0),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS wallet_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ref TEXT NOT NULL UNIQUE, user_id INTEGER NOT NULL,
            kind TEXT NOT NULL, amount INTEGER NOT NULL,
            balance_before INTEGER NOT NULL, balance_after INTEGER NOT NULL,
            actor_id INTEGER, note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS payment_verification_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT, proof_ref TEXT NOT NULL UNIQUE,
            member_id INTEGER NOT NULL, order_ref TEXT NOT NULL DEFAULT '',
            action TEXT NOT NULL, amount INTEGER NOT NULL DEFAULT 0,
            admin_id INTEGER NOT NULL, reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS order_claims (
            member_id INTEGER PRIMARY KEY, order_ref TEXT NOT NULL UNIQUE,
            admin_id INTEGER NOT NULL DEFAULT 0, claimed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS order_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_ref TEXT NOT NULL,
            member_id INTEGER NOT NULL, actor_id INTEGER, action TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS order_queue (
            order_ref TEXT PRIMARY KEY,
            member_id INTEGER NOT NULL,
            member_name TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'WAITING_ADMIN',
            queued_at TEXT NOT NULL,
            process_started_at TEXT,
            recap_sent_at TEXT,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_order_queue_member_status ON order_queue(member_id,status,queued_at)")
        conn.execute("""CREATE TABLE IF NOT EXISTS group_order_recap_notices (
            order_ref TEXT PRIMARY KEY, status TEXT NOT NULL, chat_id INTEGER, message_id INTEGER,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, sent_at TEXT)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS daily_success_recap_items (
            order_ref TEXT PRIMARY KEY, member_id INTEGER NOT NULL, success_count INTEGER NOT NULL,
            failed_count INTEGER NOT NULL, remaining_balance INTEGER NOT NULL, day_key TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS daily_success_recap_message (
            slot INTEGER PRIMARY KEY CHECK(slot=1), day_key TEXT NOT NULL,
            chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL)""")
        recap_columns = {row[1] for row in conn.execute("PRAGMA table_info(stage8_recap)").fetchall()}
        if "order_ref" not in recap_columns:
            conn.execute("ALTER TABLE stage8_recap ADD COLUMN order_ref TEXT")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_stage8_recap_order_ref ON stage8_recap(order_ref) WHERE order_ref IS NOT NULL")
        conn.execute("""CREATE TABLE IF NOT EXISTS provider_status (
            provider_key TEXT PRIMARY KEY, status TEXT NOT NULL DEFAULT 'normal', note TEXT NOT NULL DEFAULT '', changed_at TEXT)""")
        provider_status_columns = {row[1] for row in conn.execute("PRAGMA table_info(provider_status)").fetchall()}
        if "changed_at" not in provider_status_columns:
            conn.execute("ALTER TABLE provider_status ADD COLUMN changed_at TEXT")
        conn.execute("""CREATE TABLE IF NOT EXISTS provider_prices (
            provider_key TEXT NOT NULL, mode TEXT NOT NULL, price INTEGER NOT NULL CHECK(price > 0),
            PRIMARY KEY(provider_key, mode))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS provider_price_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT, provider_key TEXT NOT NULL, mode TEXT NOT NULL,
            old_price INTEGER NOT NULL, new_price INTEGER NOT NULL, changed_by INTEGER NOT NULL,
            changed_at TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS provider_promos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            provider_key TEXT NOT NULL,
            price INTEGER NOT NULL CHECK(price > 0),
            min_qty INTEGER NOT NULL CHECK(min_qty > 0),
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 0,
            created_by INTEGER NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_provider_promos_active ON provider_promos(provider_key,is_active,starts_at,ends_at)")
        defaults = {'emergency_mode':'0'}
        for key, value in defaults.items():
            conn.execute('INSERT OR IGNORE INTO dse_settings(key,value) VALUES(?,?)', (key, value))
        normal = {'im3':4500,'3id':4500,'smartfren':4500,'xl_axis':5500}
        vip = {'im3':4000,'3id':4000,'smartfren':4000,'xl_axis':4800}
        # Bersihkan konfigurasi provider kosong peninggalan alias Telkomsel lama.
        conn.execute("DELETE FROM provider_prices WHERE provider_key=''")
        conn.execute("DELETE FROM provider_status WHERE provider_key=''")
        for key, price in normal.items():
            conn.execute('INSERT OR IGNORE INTO provider_prices(provider_key,mode,price) VALUES(?,?,?)',(key,'normal',price))
        for key, price in vip.items():
            conn.execute('INSERT OR IGNORE INTO provider_prices(provider_key,mode,price) VALUES(?,?,?)',(key,'vip',price))
        for key in normal:
            conn.execute("INSERT OR IGNORE INTO provider_status(provider_key,status) VALUES(?,'normal')",(key,))
        conn.execute("""CREATE TABLE IF NOT EXISTS member_reward_tiers (
            tier_key TEXT PRIMARY KEY,
            label TEXT NOT NULL,
            target_success INTEGER NOT NULL CHECK(target_success > 0),
            free_pcs INTEGER NOT NULL CHECK(free_pcs > 0),
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""")
        reward_tier_columns = {row[1] for row in conn.execute("PRAGMA table_info(member_reward_tiers)").fetchall()}
        if "effective_after_recap_id" not in reward_tier_columns:
            conn.execute("ALTER TABLE member_reward_tiers ADD COLUMN effective_after_recap_id INTEGER NOT NULL DEFAULT 0")
        default_reward_tiers = [
            ("free_bronze", "🥉 BONUS 1 PCS", 10, 1),
            ("free_silver", "🥈 BONUS 3 PCS", 25, 3),
            ("free_gold", "🥇 BONUS 5 PCS", 50, 5),
            ("free_platinum", "💎 BONUS 10 PCS", 100, 10),
        ]
        reward_seeded = conn.execute(
            "SELECT value FROM dse_settings WHERE key='member_reward_tiers_initialized'"
        ).fetchone()
        if not reward_seeded:
            for tier in default_reward_tiers:
                conn.execute(
                    "INSERT OR IGNORE INTO member_reward_tiers(tier_key,label,target_success,free_pcs,is_active) VALUES(?,?,?,?,1)",
                    tier,
                )
            conn.execute(
                "INSERT OR REPLACE INTO dse_settings(key,value) VALUES('member_reward_tiers_initialized','1')"
            )


def audit_member_reward_integrity() -> None:
    """Read-only aggregate audit of reward tiers, awards, recap progress and free balances."""
    import sqlite3
    try:
        with db_connect() as conn:
            tiers = conn.execute(
                "SELECT tier_key,label,target_success,free_pcs,is_active,effective_after_recap_id "
                "FROM member_reward_tiers ORDER BY target_success ASC,created_at ASC"
            ).fetchall()
            recap = conn.execute(
                "SELECT COUNT(*),COALESCE(MAX(id),0),COALESCE(SUM(success_count),0),"
                "COALESCE(SUM(failed_count),0) FROM stage8_recap"
            ).fetchone()
            wallets = conn.execute(
                "SELECT COUNT(*),COALESCE(SUM(balance_pcs),0),"
                "COALESCE(MAX(balance_pcs),0),"
                "COALESCE(SUM(CASE WHEN balance_pcs<0 THEN 1 ELSE 0 END),0) "
                "FROM member_free_registration_wallet"
            ).fetchone()
            award_count = int(conn.execute(
                "SELECT COUNT(*) FROM member_reward_awards"
            ).fetchone()[0] or 0)
            orphan_awards = int(conn.execute(
                "SELECT COUNT(*) FROM member_reward_awards a "
                "LEFT JOIN member_reward_tiers t ON t.tier_key=a.tier_key "
                "WHERE t.tier_key IS NULL"
            ).fetchone()[0] or 0)
            tier_audit = []
            for key,label,target,free_pcs,is_active,baseline in tiers:
                awarded = int(conn.execute(
                    "SELECT COUNT(*) FROM member_reward_awards WHERE tier_key=?",
                    (str(key),)
                ).fetchone()[0] or 0)
                eligible_unawarded = 0
                if int(is_active):
                    eligible_unawarded = int(conn.execute(
                        "SELECT COUNT(*) FROM ("
                        " SELECT r.member_id FROM stage8_recap r WHERE r.id>? "
                        " GROUP BY r.member_id HAVING SUM(r.success_count)>=?"
                        ") p LEFT JOIN member_reward_awards a "
                        "ON a.member_id=p.member_id AND a.tier_key=? "
                        "WHERE a.member_id IS NULL",
                        (int(baseline or 0),int(target),str(key))
                    ).fetchone()[0] or 0)
                tier_audit.append({
                    "key": str(key),
                    "label": str(label),
                    "active": bool(is_active),
                    "target_success": int(target),
                    "free_pcs": int(free_pcs),
                    "baseline_recap_id": int(baseline or 0),
                    "includes_preexisting_recaps": int(baseline or 0) == 0 and int(recap[1] or 0) > 0,
                    "awarded_members": awarded,
                    "eligible_not_yet_awarded": eligible_unawarded,
                })
        report = {
            "recap_rows": int(recap[0] or 0),
            "latest_recap_id": int(recap[1] or 0),
            "total_success_pcs": int(recap[2] or 0),
            "total_failed_pcs": int(recap[3] or 0),
            "reward_award_rows": award_count,
            "orphan_award_rows": orphan_awards,
            "free_wallet_members": int(wallets[0] or 0),
            "outstanding_free_pcs": int(wallets[1] or 0),
            "largest_member_free_pcs": int(wallets[2] or 0),
            "negative_free_wallets": int(wallets[3] or 0),
            "tiers": tier_audit,
        }
        logger.info("READ_ONLY_REWARD_AUDIT %s", json.dumps(report,ensure_ascii=False,separators=(",",":")))
    except Exception:
        logger.exception("READ_ONLY_REWARD_AUDIT_FAILED")



def log_admin_activity(admin_id: int, action: str, target_member_id: int | None = None, detail: str = "") -> None:
    """Catat aktivitas admin tanpa pernah menggagalkan aksi utama bot."""
    import sqlite3
    try:
        with db_connect() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS admin_activity_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                admin_id INTEGER NOT NULL,
                action TEXT NOT NULL,
                target_member_id INTEGER,
                detail TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )""")
            conn.execute(
                "INSERT INTO admin_activity_log(admin_id,action,target_member_id,detail) VALUES(?,?,?,?)",
                (int(admin_id), str(action), int(target_member_id) if target_member_id is not None else None, str(detail or "")[:500]),
            )
    except Exception:
        logger.exception("Gagal menyimpan log aktivitas admin (%s).", action)


def persist_pending(kind: str, user_id: int, record: dict | None) -> None:
    """Persist critical pending workflows so they survive process restarts."""
    import sqlite3
    with db_connect() as conn:
        if record is None:
            conn.execute("DELETE FROM pending_workflows WHERE kind=? AND user_id=?", (kind, int(user_id)))
        else:
            payload = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
            conn.execute("INSERT INTO pending_workflows(kind,user_id,payload) VALUES(?,?,?) "
                         "ON CONFLICT(kind,user_id) DO UPDATE SET payload=excluded.payload,updated_at=CURRENT_TIMESTAMP",
                         (kind, int(user_id), payload))

def load_stage8_admin_panel(member_id: int) -> dict | None:
    """Load the durable admin recap tracker for one member."""
    import sqlite3
    with db_connect() as conn:
        row = conn.execute(
            "SELECT payload FROM pending_workflows WHERE kind='stage8_panel' AND user_id=?",
            (int(member_id),),
        ).fetchone()
    if not row:
        return None
    try:
        data = json.loads(row[0])
        return data if isinstance(data, dict) else None
    except Exception:
        logger.exception("Data panel rekap admin rusak untuk member %s", member_id)
        return None


def stage8_admin_panel_text(state: dict) -> str:
    member_id = int(state.get("member_id") or 0)
    member_name = html.escape(str(state.get("member_name") or "Member"))
    success_count = int(state.get("success_count") or 0)
    failed_count = int(state.get("failed_count") or 0)
    recap_title = html.escape(str(state.get("recap_title") or "REKAP HASIL ORDER"))
    sent = bool(state.get("recap_sent"))
    due = int(state.get("due") or 0)
    paid = bool(state.get("paid")) or due <= 0

    step3 = "✅ REKAP BERHASIL DIKIRIM KE MEMBER" if sent else "⏳ MENUNGGU ADMIN MENGIRIM REKAP"
    if not sent:
        step4 = "⏳ KONFIRMASI PELUNASAN MENUNGGU REKAP TERKIRIM"
    elif due > 0 and not paid:
        step4 = f"✅ PERMINTAAN PELUNASAN TERKIRIM — MENUNGGU VERIFIKASI ({rupiah(due)})"
    elif due > 0 and paid:
        step4 = "✅ PELUNASAN DIKONFIRMASI KE MEMBER"
    else:
        step4 = "✅ TAGIHAN SUDAH LUNAS — TIDAK PERLU PELUNASAN"
    if not sent:
        step5 = "⏳ MENUNGGU REKAP DAN STATUS PEMBAYARAN"
    elif paid:
        step5 = "✅ UCAPAN TERIMA KASIH TERKIRIM"
    else:
        step5 = "⏳ UCAPAN TERIMA KASIH DIKIRIM SETELAH PELUNASAN"

    lines = [
        "📋 <b>NOTIFIKASI ADMIN — REKAP SUKSES</b>",
        "━━━━━━━━━━━━━━━━━━",
        f"Member: <b>{member_name}</b>",
        f"ID Member: <code>{member_id}</code>",
        f"Jenis rekap: <b>{recap_title}</b>",
        f"✅ List sukses: <b>{success_count}</b> | ❌ List gagal: <b>{failed_count}</b>",
        "━━━━━━━━━━━━━━━━━━",
        "1. ✅ <b>LIST GAGAL DAN SUKSES DITERIMA &amp; DIPERIKSA</b>",
        "2. ✅ <b>BOT SELESAI MEMBUAT REKAP</b>",
        f"3. {step3}",
        f"4. {step4}",
        f"5. {step5}",
        "━━━━━━━━━━━━━━━━━━",
    ]
    if sent:
        lines.append(f"💳 Sisa tagihan: <b>{rupiah(due)}</b>")
    if state.get("order_ref"):
        lines.append(f"🧾 Referensi: <code>{html.escape(str(state['order_ref']))}</code>")
    return "\n".join(lines)


def stage8_admin_panel_keyboard(member_id: int, recap_sent: bool = False) -> InlineKeyboardMarkup:
    if recap_sent:
        return InlineKeyboardMarkup([
            [InlineKeyboardButton("📤 KIRIM ULANG REKAP", callback_data=f"stage8:resend:{member_id}")],
            [InlineKeyboardButton("📜 RIWAYAT HASIL ORDER", callback_data=f"stage8:history:{member_id}")],
        ])
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✏️ UBAH HASIL", callback_data=f"stage8:inputall:{member_id}")],
        [InlineKeyboardButton("📨 KIRIM REKAP KE MEMBER", callback_data=f"stage8:send:{member_id}")],
        [InlineKeyboardButton("❌ BATAL", callback_data=f"stage8:cancel:{member_id}")],
    ])


async def refresh_stage8_admin_panel(bot, member_id: int, paid: bool | None = None) -> None:
    """Refresh the same admin tracker after the remaining payment is verified."""
    state = load_stage8_admin_panel(member_id)
    if not state:
        return
    if paid is not None:
        state["paid"] = bool(paid)
    persist_pending("stage8_panel", int(member_id), state)
    try:
        await bot.edit_message_text(
            chat_id=int(state["chat_id"]),
            message_id=int(state["message_id"]),
            text=stage8_admin_panel_text(state),
            parse_mode=ParseMode.HTML,
            reply_markup=stage8_admin_panel_keyboard(member_id, recap_sent=bool(state.get("recap_sent"))),
        )
    except Exception:
        logger.exception("Gagal memperbarui panel rekap admin untuk member %s", member_id)



def restore_pending_workflows() -> None:
    import sqlite3
    with db_connect() as conn:
        rows = conn.execute("SELECT kind,user_id,payload FROM pending_workflows").fetchall()
        # Claims are process leases. A restart releases them so an admin can resume.
        conn.execute("UPDATE order_claims SET admin_id=0, claimed_at=CURRENT_TIMESTAMP")
    for kind, user_id, payload in rows:
        try:
            record = json.loads(payload)
            if kind == "payment":
                PENDING_STAGE6[int(user_id)] = record
            elif kind == "order":
                PENDING_STAGE8_ORDERS[int(user_id)] = record
                order_ref = str(record.get("order_ref") or "")
                if record.get("status") != "AWAITING_ADMIN_CONFIRMATION":
                    queued_at = str(record.get("queue_started_at") or now_jakarta_iso())
                    record["queue_started_at"] = queued_at
                    if order_ref:
                        save_order_queue_started(order_ref, int(user_id), record.get("name", "Member"), queued_at)
                        if record.get("process_started_at"):
                            mark_order_queue_processing(order_ref, str(record["process_started_at"]))
                persist_pending("order", int(user_id), record)
                if record.get("processing_notified"):
                    STAGE5_PROCESS_NOTIFIED.add(int(user_id))
            elif kind == "draft":
                PENDING_STAGE8_DRAFTS[int(user_id)] = record
        except Exception:
            logger.exception("Gagal memulihkan workflow %s untuk user %s", kind, user_id)




def refresh_pending_orders_from_db() -> int:
    """Recover pending orders from durable SQLite workflow storage."""
    import sqlite3
    restored = 0
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT user_id,payload FROM pending_workflows WHERE kind='order' ORDER BY updated_at"
        ).fetchall()
    for user_id, payload in rows:
        try:
            record = json.loads(payload)
            if not isinstance(record, dict):
                continue
            uid = int(user_id)
            if uid not in PENDING_STAGE8_ORDERS:
                PENDING_STAGE8_ORDERS[uid] = record
                restored += 1
            if record.get("status") != "AWAITING_ADMIN_CONFIRMATION":
                queued_at = str(record.get("queue_started_at") or now_jakarta_iso())
                record["queue_started_at"] = queued_at
                if record.get("order_ref"):
                    save_order_queue_started(
                        str(record["order_ref"]), uid, str(record.get("name") or "Member"), queued_at
                    )
        except Exception:
            logger.exception("Gagal memulihkan order tertunda untuk member %s", user_id)
    return restored


def admin_order_age_label(record: dict) -> str:
    waiting_confirmation = record.get("status") == "AWAITING_ADMIN_CONFIRMATION"
    stamp = record.get("submitted_at") if waiting_confirmation else record.get("queue_started_at")
    queued = parse_jakarta_datetime(stamp)
    if not queued:
        return "Waktu belum tercatat"
    seconds = max(0, (dt_datetime.now(JAKARTA_TZ) - queued).total_seconds())
    prefix = "Menunggu konfirmasi: " if waiting_confirmation else "Waktu antre: "
    return prefix + format_queue_duration(seconds)


async def show_admin_orders_panel(q) -> None:
    refresh_pending_orders_from_db()
    items = sorted(
        (
            (mid, rec) for mid, rec in PENDING_STAGE8_ORDERS.items()
            if rec.get("status", "WAITING_ADMIN") in ("WAITING_ADMIN", "ACCEPTED", "PROCESSING")
        ),
        key=lambda item: str(item[1].get("queue_started_at") or ""),
    )
    if not items:
        await q.message.edit_text(
            "📥 ORDER MASUK BIOMETRIK DSE\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "✅ Belum ada order yang sudah dikonfirmasi admin dan masuk antrean.\n\n"
            "Order baru muncul di sini setelah DP memenuhi syarat dan admin menekan KONFIRMASI PROSES.\n"
            "Order yang sudah masuk disimpan agar dapat dipulihkan setelah bot berjalan ulang.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 MUAT ULANG ORDER", callback_data="admin:orders")],
                [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")],
            ]),
        )
        return

    waiting = sum(1 for _, rec in items if rec.get("status", "WAITING_ADMIN") == "WAITING_ADMIN")
    processing = len(items) - waiting
    total_pcs = sum(int(rec.get("quantity") or len(rec.get("number_list", []))) for _, rec in items)
    total_value = sum(int(rec.get("total") or 0) for _, rec in items)
    # Remove old order cards for this admin before rebuilding the list, so refresh never duplicates cards.
    admin_chat_id = int(q.message.chat_id)
    for member_id, rec in items:
        kept_refs = []
        for ref in rec.get("admin_message_ids", []):
            try:
                if int(ref.get("chat_id", 0)) == admin_chat_id:
                    await safe_delete_message(q.message.get_bot(),
                        chat_id=admin_chat_id, message_id=int(ref.get("message_id", 0))
                    )
                else:
                    kept_refs.append(ref)
            except Exception:
                # Telegram may already have removed the message; retain other admins' references only.
                if int(ref.get("chat_id", 0)) != admin_chat_id:
                    kept_refs.append(ref)
        rec["admin_message_ids"] = kept_refs
        persist_pending("order", int(member_id), rec)
    await q.message.delete()
    await q.message.reply_text(
        "📥 <b>ORDER MASUK BIOMETRIK DSE</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"📦 Total antrean: <b>{len(items)}</b> order\n"
        f"🕒 Menunggu admin: <b>{waiting}</b>\n"
        f"⚙️ Sedang diproses: <b>{processing}</b>\n"
        f"📱 Total nomor: <b>{total_pcs}</b> PCS\n"
        f"💰 Nilai order: <b>{rupiah(total_value)}</b>\n\n"
        "Rekap ini hanya untuk melihat pesanan yang sudah dikonfirmasi dan masuk antrean. Tidak ada konfirmasi atau tindakan pengerjaan di menu ini.",
        parse_mode=ParseMode.HTML,
    )
    shown = items[:20]
    for member_id, rec in shown:
        providers = ", ".join(
            PROVIDERS[key][0] for key in rec.get("providers", []) if key in PROVIDERS
        ) or "-"
        status = str(rec.get("status") or "WAITING_ADMIN")
        status_label = {
            "WAITING_ADMIN": "🕒 SUDAH DIKONFIRMASI — MENUNGGU PROSES",
            "ACCEPTED": "✅ DISETUJUI ADMIN — SIAP DIPROSES",
            "PROCESSING": "⚙️ SEDANG DIPROSES",
        }.get(status, "🕒 MENUNGGU ADMIN")
        order_ref = str(rec.get("order_ref") or "-")
        quantity = int(rec.get("quantity") or len(rec.get("number_list", [])))
        name = html.escape(str(rec.get("name") or "Member"))
        text = (
            f"📥 <b>ORDER {html.escape(order_ref[:12])}</b>\n"
            f"👤 Member: <b>{name}</b>\n"
            f"🆔 Telegram ID: <code>{int(member_id)}</code>\n"
            f"📡 Provider: {html.escape(providers)}\n"
            f"📱 Jumlah: <b>{quantity} PCS</b>\n"
            f"💵 Total: <b>{rupiah(int(rec.get('total') or 0))}</b>\n"
            f"💳 Saldo: {rupiah(int(rec.get('balance') or 0))} · Sisa: {rupiah(int(rec.get('remaining') or 0))}\n"
            f"{status_label}\n"
            f"⏱ {admin_order_age_label(rec)}"
        )
        # ORDER MASUK hanya untuk melihat rekap; tidak ada aksi konfirmasi/pengerjaan di sini.
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("📋 SALIN LIST BERSIH", callback_data=f"stage5:copy:{member_id}")],
        ])
        sent = await q.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
        rec.setdefault("admin_message_ids", []).append(
            {"chat_id": int(q.message.chat_id), "message_id": int(sent.message_id)}
        )
        persist_pending("order", int(member_id), rec)
    if len(items) > len(shown):
        await q.message.reply_text(
            f"Menampilkan {len(shown)} dari {len(items)} order. Selesaikan antrean teratas terlebih dahulu."
        )
    await q.message.reply_text(
        "Navigasi order:",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("🔄 MUAT ULANG ORDER", callback_data="admin:orders")],
            [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")],
        ]),
    )


def clear_active_orders(admin_id: int) -> tuple[int, int]:
    """Cancel pending/queued orders while preserving processing work and all financial history."""
    import sqlite3, json
    removed = []
    preserved_processing = 0
    with db_connect(timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            "SELECT user_id,payload FROM pending_workflows WHERE kind='order'"
        ).fetchall()
        for user_id, payload in rows:
            try:
                record = json.loads(payload)
            except Exception:
                record = {}
            status = str(record.get("status") or "WAITING_ADMIN").upper()
            if status == "PROCESSING":
                preserved_processing += 1
                continue
            member_id = int(user_id)
            order_ref = str(record.get("order_ref") or "")
            conn.execute(
                "DELETE FROM pending_workflows WHERE kind='order' AND user_id=?", (member_id,)
            )
            if order_ref:
                conn.execute(
                    "UPDATE order_queue SET status='CANCELLED',updated_at=CURRENT_TIMESTAMP "
                    "WHERE order_ref=? AND status NOT IN ('PROCESSING','COMPLETED','CANCELLED')",
                    (order_ref,),
                )
                conn.execute("DELETE FROM order_claims WHERE member_id=? AND order_ref=?",
                             (member_id, order_ref))
                conn.execute(
                    "INSERT INTO order_audit(order_ref,member_id,actor_id,action,detail) "
                    "VALUES(?,?,?,'ADMIN_CLEAR','Order aktif dibersihkan oleh admin')",
                    (order_ref, member_id, int(admin_id)),
                )
            removed.append(member_id)
        conn.commit()
    for member_id in removed:
        PENDING_STAGE8_ORDERS.pop(member_id, None)
        STAGE5_PROCESS_NOTIFIED.discard(member_id)
    return len(removed), preserved_processing


def claim_order(member_id: int, admin_id: int) -> bool:
    """Atomically lease a pending order to one admin; stale leases reset on restart."""
    import sqlite3
    order = PENDING_STAGE8_ORDERS.get(int(member_id))
    if not order:
        return False
    order_ref = str(order.get("order_ref") or "")
    if not order_ref:
        return False
    with db_connect(timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT order_ref,admin_id FROM order_claims WHERE member_id=?", (int(member_id),)).fetchone()
        if row and row[0] != order_ref:
            conn.execute("DELETE FROM order_claims WHERE member_id=?", (int(member_id),))
            row = None
        if row and int(row[1]) not in (0, int(admin_id)):
            conn.rollback()
            return False
        conn.execute("INSERT INTO order_claims(member_id,order_ref,admin_id) VALUES(?,?,?) "
                     "ON CONFLICT(member_id) DO UPDATE SET admin_id=excluded.admin_id,claimed_at=CURRENT_TIMESTAMP",
                     (int(member_id), order_ref, int(admin_id)))
        conn.execute("INSERT INTO order_audit(order_ref,member_id,actor_id,action) VALUES(?,?,?,'CLAIM')",
                     (order_ref, int(member_id), int(admin_id)))
        conn.commit()
        return True


def release_order_claim(member_id: int, admin_id: int | None = None) -> None:
    import sqlite3
    with db_connect() as conn:
        if admin_id is None:
            conn.execute("DELETE FROM order_claims WHERE member_id=?", (int(member_id),))
        else:
            conn.execute("DELETE FROM order_claims WHERE member_id=? AND admin_id=?", (int(member_id), int(admin_id)))


JAKARTA_TZ = ZoneInfo("Asia/Jakarta")


def now_jakarta_iso() -> str:
    return dt_datetime.now(JAKARTA_TZ).isoformat(timespec="seconds")


def parse_jakarta_datetime(value: str | None):
    if not value:
        return None
    try:
        parsed = dt_datetime.fromisoformat(str(value))
        return parsed.replace(tzinfo=JAKARTA_TZ) if parsed.tzinfo is None else parsed.astimezone(JAKARTA_TZ)
    except (TypeError, ValueError):
        return None


def format_queue_duration(seconds: float) -> str:
    total_minutes = max(0, int(seconds // 60))
    days, remainder = divmod(total_minutes, 1440)
    hours, minutes = divmod(remainder, 60)
    parts = []
    if days:
        parts.append(f"{days} hari")
    if hours:
        parts.append(f"{hours} jam")
    if minutes or not parts:
        parts.append(f"{minutes} menit")
    return " ".join(parts)


def save_order_queue_started(order_ref: str, member_id: int, member_name: str, queued_at: str) -> None:
    import sqlite3
    with db_connect() as conn:
        conn.execute(
            "INSERT INTO order_queue(order_ref,member_id,member_name,status,queued_at) "
            "VALUES(?,?,?,'WAITING_ADMIN',?) "
            "ON CONFLICT(order_ref) DO NOTHING",
            (str(order_ref), int(member_id), str(member_name or "Member"), str(queued_at)),
        )


def mark_order_queue_processing(order_ref: str, process_started_at: str | None = None) -> None:
    import sqlite3
    with db_connect() as conn:
        conn.execute(
            "UPDATE order_queue SET process_started_at=COALESCE(process_started_at,?), "
            "status=CASE WHEN recap_sent_at IS NULL THEN 'PROCESSING' ELSE status END, "
            "updated_at=CURRENT_TIMESTAMP WHERE order_ref=?",
            (process_started_at or now_jakarta_iso(), str(order_ref)),
        )


def mark_order_queue_completed(order_ref: str, recap_sent_at: str | None = None) -> None:
    import sqlite3
    with db_connect() as conn:
        conn.execute(
            "UPDATE order_queue SET recap_sent_at=COALESCE(recap_sent_at,?), "
            "status='COMPLETED',updated_at=CURRENT_TIMESTAMP WHERE order_ref=?",
            (recap_sent_at or now_jakarta_iso(), str(order_ref)),
        )


def mark_order_queue_closed(order_ref: str, status: str = "CANCELLED") -> None:
    if status not in {"CANCELLED", "REJECTED"}:
        status = "CANCELLED"
    import sqlite3
    with db_connect() as conn:
        conn.execute(
            "UPDATE order_queue SET status=?,updated_at=CURRENT_TIMESTAMP WHERE order_ref=? "
            "AND recap_sent_at IS NULL",
            (status, str(order_ref)),
        )


def member_queue_status_text(member_id: int) -> str:
    import sqlite3
    with db_connect() as conn:
        active = conn.execute(
            "SELECT order_ref,member_name,status,queued_at,process_started_at,recap_sent_at "
            "FROM order_queue WHERE member_id=? AND status IN ('WAITING_ADMIN','PROCESSING') "
            "ORDER BY queued_at DESC LIMIT 1",
            (int(member_id),),
        ).fetchone()
        latest = active or conn.execute(
            "SELECT order_ref,member_name,status,queued_at,process_started_at,recap_sent_at "
            "FROM order_queue WHERE member_id=? ORDER BY queued_at DESC LIMIT 1",
            (int(member_id),),
        ).fetchone()

    if not latest:
        return (
            "🎫 <b>CEK ANTRIAN BIOMETRIK DSE</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Belum ada pesanan yang tercatat dalam antrian Anda.\n\n"
            "Waktu antrian akan mulai dihitung saat pesanan masuk ke antrian admin, "
            "dan berhenti ketika rekap berhasil dikirim."
        )

    order_ref, member_name, status, queued_raw, process_raw, recap_raw = latest
    queued_at = parse_jakarta_datetime(queued_raw)
    process_at = parse_jakarta_datetime(process_raw)
    recap_at = parse_jakarta_datetime(recap_raw)
    now = dt_datetime.now(JAKARTA_TZ)
    end_at = recap_at or now
    total_seconds = max(0, (end_at - queued_at).total_seconds()) if queued_at else 0
    waiting_seconds = max(0, ((process_at or end_at) - queued_at).total_seconds()) if queued_at else 0
    process_seconds = max(0, (end_at - process_at).total_seconds()) if process_at else 0

    status_label = {
        "WAITING_ADMIN": "⏳ MENUNGGU ADMIN",
        "PROCESSING": "⚙️ SEDANG DIPROSES",
        "COMPLETED": "✅ SELESAI",
        "CANCELLED": "❌ DIBATALKAN",
        "REJECTED": "❌ DITOLAK",
    }.get(status, status)
    queued_label = queued_at.strftime("%d-%m-%Y %H:%M WIB") if queued_at else "Tidak tersedia"
    process_label = process_at.strftime("%d-%m-%Y %H:%M WIB") if process_at else "Belum mulai"
    recap_label = recap_at.strftime("%d-%m-%Y %H:%M WIB") if recap_at else "Belum dikirim"

    lines = [
        "🎫 <b>STATUS ANTRIAN BIOMETRIK DSE</b>",
        "━━━━━━━━━━━━━━━━━━",
        f"Nomor order: <code>{html.escape(str(order_ref)[-10:])}</code>",
        f"Status: <b>{status_label}</b>",
        f"Pesanan masuk: {queued_label}",
        f"Mulai proses: {process_label}",
        f"Rekap dikirim: {recap_label}",
        "━━━━━━━━━━━━━━━━━━",
        f"Waktu menunggu admin: <b>{format_queue_duration(waiting_seconds)}</b>",
    ]
    if process_at:
        lines.append(f"Waktu pengerjaan: <b>{format_queue_duration(process_seconds)}</b>")
    lines.append(f"TOTAL DURASI: <b>{format_queue_duration(total_seconds)}</b>")
    if not recap_at and status in {"WAITING_ADMIN", "PROCESSING"}:
        lines.append("\n⏱ Waktu terus berjalan sampai rekap berhasil dikirim.")
    return "\n".join(lines)


def save_stage8_draft(member_id: int, draft: dict) -> None:
    PENDING_STAGE8_DRAFTS[int(member_id)] = draft
    persist_pending("draft", int(member_id), draft)


def remove_stage8_draft(member_id: int) -> None:
    PENDING_STAGE8_DRAFTS.pop(int(member_id), None)
    persist_pending("draft", int(member_id), None)


MEMBER_REWARD_TIERS = [
    ("free_bronze", "🥉 BONUS 1 PCS", 10, 1),
    ("free_silver", "🥈 BONUS 3 PCS", 25, 3),
    ("free_gold", "🥇 BONUS 5 PCS", 50, 5),
    ("free_platinum", "💎 BONUS 10 PCS", 100, 10),
]


def get_member_reward_tiers(active_only: bool = True) -> list[tuple[str, str, int, int, int]]:
    """Read admin-managed reward tiers and their recap baseline."""
    import sqlite3
    where = "WHERE is_active=1" if active_only else ""
    with db_connect() as conn:
        rows = conn.execute(
            f"SELECT tier_key,label,target_success,free_pcs,effective_after_recap_id FROM member_reward_tiers {where} ORDER BY target_success ASC, created_at ASC"
        ).fetchall()
    return [(str(k), str(label), int(target), int(free_pcs), int(baseline or 0))
            for k,label,target,free_pcs,baseline in rows]


def get_member_reward_tier_progress(member_id: int, baseline_recap_id: int) -> int:
    """Count only successful PCS from recaps completed after this tier was configured."""
    import sqlite3
    with db_connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(success_count),0) FROM stage8_recap WHERE member_id=? AND id>?",
            (int(member_id), int(baseline_recap_id)),
        ).fetchone()
    return int(row[0] or 0)


def admin_reward_panel_text() -> str:
    tiers = get_member_reward_tiers(active_only=False)
    import sqlite3
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT tier_key,label,target_success,free_pcs,is_active FROM member_reward_tiers ORDER BY target_success ASC,created_at ASC"
        ).fetchall()
    lines = [
        "🎁 <b>PENGELOLA HADIAH MEMBER</b>",
        "━━━━━━━━━━━━━━━━━━",
        "Atur target registrasi sukses dan bonus PCS gratis.",
        "Target baru dihitung dari rekap order setelah hadiah disimpan atau diaktifkan.",
        "Bonus yang sudah masuk ke member tidak akan ditarik kembali.",
        "",
    ]
    if not rows:
        lines.append("Belum ada tingkatan hadiah.")
    for _key,label,target,free_pcs,is_active in rows:
        status = "🟢 AKTIF" if int(is_active) else "⏸ NONAKTIF"
        lines.append(
            f"{status} · <b>{html.escape(str(label))}</b>\n"
            f"Target: <b>{int(target)} PCS sukses</b> → Bonus: <b>{int(free_pcs)} PCS gratis</b>"
        )
    lines += [
        "",
        "📌 Bonus hanya berlaku untuk registrasi sukses dan dipotong otomatis dari tagihan order berikutnya.",
        "Member yang sudah menerima bonus tetap menyimpan kuota gratisnya.",
    ]
    return "\n".join(lines)


def admin_reward_panel_keyboard() -> InlineKeyboardMarkup:
    import sqlite3
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT tier_key,label,is_active FROM member_reward_tiers ORDER BY target_success ASC,created_at ASC"
        ).fetchall()
    buttons = []
    for key,label,is_active in rows:
        safe_key = str(key)
        state = "⏸ NONAKTIFKAN" if int(is_active) else "▶️ AKTIFKAN"
        buttons.append([InlineKeyboardButton(
            f"✏️ EDIT {str(label)[:20]}",
            callback_data=f"adminreward:edit:{safe_key}",
        )])
        buttons.append([
            InlineKeyboardButton(state, callback_data=f"adminreward:toggle:{safe_key}"),
            InlineKeyboardButton("🗑 HAPUS", callback_data=f"adminreward:delete:{safe_key}"),
        ])
    buttons.append([InlineKeyboardButton("➕ TAMBAH HADIAH", callback_data="adminreward:add")])
    buttons.append([InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")])
    return InlineKeyboardMarkup(buttons)


def expire_free_registration_bonuses(conn, member_id: int | None = None) -> int:
    """Expire 24-hour bonus lots atomically and append an immutable audit entry."""
    now = dt_datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds")
    sql = ("SELECT id,member_id,remaining_pcs FROM member_free_registration_lots "
           "WHERE status='ACTIVE' AND remaining_pcs>0 AND expires_at<=?")
    params = [now]
    if member_id is not None:
        sql += " AND member_id=?"
        params.append(int(member_id))
    rows = conn.execute(sql + " ORDER BY member_id,id", tuple(params)).fetchall()
    expired_by_member = {}
    for lot_id, uid, remaining in rows:
        amount = int(remaining)
        conn.execute(
            "UPDATE member_free_registration_lots SET remaining_pcs=0,status='EXPIRED' WHERE id=? AND status='ACTIVE'",
            (int(lot_id),)
        )
        if amount:
            expired_by_member[int(uid)] = expired_by_member.get(int(uid), 0) + amount
    for uid, amount in expired_by_member.items():
        current = conn.execute(
            "SELECT balance_pcs FROM member_free_registration_wallet WHERE member_id=?",
            (uid,)
        ).fetchone()
        before = int(current[0]) if current else 0
        after = max(0, before - amount)
        conn.execute(
            "UPDATE member_free_registration_wallet SET balance_pcs=? WHERE member_id=?",
            (after, uid)
        )
        conn.execute(
            "INSERT INTO member_free_registration_ledger"
            "(member_id,event_type,delta_pcs,balance_after,reference,note) VALUES(?,?,?,?,?,?)",
            (uid,'ADMIN_ADJUSTMENT',-amount,after,
             f"bonus-expired:{uid}:{now}",
             f"Bonus kedaluwarsa otomatis setelah 24 jam; {amount} PCS.")
        )
    return sum(expired_by_member.values())


def get_free_registration_balance(member_id: int) -> int:
    with db_connect(timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        expire_free_registration_bonuses(conn, int(member_id))
        row = conn.execute(
            "SELECT COALESCE(SUM(remaining_pcs),0) FROM member_free_registration_lots "
            "WHERE member_id=? AND status='ACTIVE' AND expires_at>?",
            (int(member_id), dt_datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds")),
        ).fetchone()
        conn.commit()
    return int(row[0] or 0)


async def cleanup_expired_free_registration_bonuses(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Periodic expiry sweep for all members; each expiry is auditable."""
    try:
        with db_connect(timeout=30) as conn:
            conn.execute("BEGIN IMMEDIATE")
            expired = expire_free_registration_bonuses(conn)
            conn.commit()
        if expired:
            logger.info("BONUS 24 JAM EXPIRED: %s PCS dicatat di ledger.", expired)
    except Exception:
        logger.exception("Gagal menjalankan pembersihan bonus gratis kedaluwarsa.")


def member_reward_progress(member_id: int) -> tuple[int, list[tuple[str, str, int, int]], list[str]]:
    """Count completed successful registrations and return earned free-PCS milestones."""
    import sqlite3
    with db_connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(success_count),0) FROM stage8_recap WHERE member_id=?",
            (int(member_id),),
        ).fetchone()
        awards = conn.execute(
            "SELECT tier_key FROM member_reward_awards WHERE member_id=?",
            (int(member_id),),
        ).fetchall()
    total = int(row[0] or 0)
    earned = {str(x[0]) for x in awards}
    return total, get_member_reward_tiers(active_only=True), sorted(earned)


def member_reward_text(member_id: int) -> str:
    total, tiers, earned = member_reward_progress(member_id)
    total_free = get_free_registration_balance(member_id)
    lines = [
        "🎁 <b>HADIAH GRATIS REGISTRASI DSE</b>",
        "━━━━━━━━━━━━━━━━━━",
        f"📊 Total registrasi sukses sepanjang waktu: <b>{total} PCS</b>",
        f"🎟️ Bonus aktif (masa berlaku 24 jam): <b>{total_free} PCS</b>",
        "",
        "🎁 <b>PROGRES HADIAH AKTIF</b>",
    ]
    progress_rows = []
    for key, label, target, free_pcs, baseline in tiers:
        progress = get_member_reward_tier_progress(member_id, baseline)
        progress_rows.append((key, label, target, free_pcs, progress))
        if key in earned:
            state = "✅ SUDAH DITERIMA"
        elif progress >= target:
            state = "🎯 TARGET TERCAPAI"
        else:
            state = "🔒 BELUM"
        lines.append(
            f"{html.escape(label)} — <b>{progress}/{target} PCS</b> sejak hadiah diatur · {state}"
        )
    next_tier = next((row for row in progress_rows if row[0] not in earned and row[4] < row[2]), None)
    if next_tier:
        remaining = next_tier[2] - next_tier[4]
        lines.append(
            f"\n🎯 Target berikutnya: <b>{next_tier[3]} PCS GRATIS</b> "
            f"(kurang {remaining} PCS sukses sejak hadiah diatur)."
        )
    elif progress_rows:
        lines.append("\n🎉 Semua tingkatan hadiah aktif sudah dicapai atau diterima!")
    else:
        lines.append("\n⏸ Saat ini tidak ada tingkatan hadiah aktif.")
    lines.append("\n⏳ Setiap bonus berlaku 24 jam sejak diberikan dan kedaluwarsa otomatis. Bonus lama tidak digabung. PCS gagal tidak memakai bonus.")
    return "\n".join(lines)


async def process_member_reward_milestones(bot, member_id: int) -> None:
    """Record each free-registration reward once after a completed order recap."""
    import sqlite3
    total, tiers, _earned = member_reward_progress(member_id)
    newly_awarded = []
    with db_connect(timeout=30) as conn:
        for key, label, target, free_pcs, baseline in tiers:
            tier_progress = get_member_reward_tier_progress(member_id, baseline)
            if tier_progress >= target:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO member_reward_awards(member_id,tier_key) VALUES(?,?)",
                    (int(member_id), key),
                )
                if cur.rowcount:
                    before_row = conn.execute(
                        "SELECT balance_pcs FROM member_free_registration_wallet WHERE member_id=?",
                        (int(member_id),)
                    ).fetchone()
                    before_bonus = int(before_row[0]) if before_row else 0
                    after_bonus = before_bonus + int(free_pcs)
                    granted_at = dt_datetime.now(ZoneInfo("UTC"))
                    expires_at = (granted_at + __import__("datetime").timedelta(hours=24)).isoformat(timespec="seconds")
                    grant_ref = f"reward:{int(member_id)}:{key}"
                    conn.execute(
                        "INSERT OR IGNORE INTO member_free_registration_lots"
                        "(member_id,grant_ref,tier_key,granted_pcs,remaining_pcs,granted_at,expires_at,status) "
                        "VALUES(?,?,?,?,?,?,?,'ACTIVE')",
                        (int(member_id),grant_ref,str(key),int(free_pcs),int(free_pcs),granted_at.isoformat(timespec="seconds"),expires_at)
                    )
                    conn.execute(
                        "INSERT INTO member_free_registration_wallet(member_id,balance_pcs) VALUES(?,?) "
                        "ON CONFLICT(member_id) DO UPDATE SET balance_pcs=balance_pcs+excluded.balance_pcs",
                        (int(member_id), int(free_pcs)),
                    )
                    conn.execute(
                        "INSERT INTO member_free_registration_ledger"
                        "(member_id,event_type,delta_pcs,balance_after,reference,tier_key,note) "
                        "VALUES(?,?,?,?,?,?,?)",
                        (int(member_id),'REWARD_CREDIT',int(free_pcs),after_bonus,
                         f"reward:{int(member_id)}:{key}",str(key),
                         f"Hadiah {label}; target {int(target)} PCS sukses.")
                    )
                    newly_awarded.append((label, target, free_pcs))
    if not newly_awarded:
        return
    for label, target, free_pcs in newly_awarded:
        if PROMO_GROUP_ID:
            try:
                await bot.send_message(
                    chat_id=int(PROMO_GROUP_ID),
                    text=(
                        "🎁 <b>HADIAH MEMBER BIOMETRIK DSE!</b>\n"
                        "━━━━━━━━━━━━━━━━━━\n"
                        f"Seorang member mencapai {target} PCS sukses dan mendapat "
                        f"<b>{free_pcs} PCS GRATIS REGISTRASI</b>! 🎉\n"
                        "Kumpulkan registrasi sukses untuk mendapatkan hadiah gratis registrasi."
                    ),
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                logger.exception("Pengumuman hadiah grup gagal dikirim.")


async def remove_automatic_member_rewards_campaign(bot) -> None:
    """Remove only bot-generated campaign; preserve admin-authored group posts."""
    if not PROMO_GROUP_ID:
        return
    message_id = get_setting("member_free_registration_campaign_message_id", "")
    if message_id:
        try:
            await safe_delete_message(bot,chat_id=int(PROMO_GROUP_ID), message_id=int(message_id))
        except Exception:
            logger.info("Posting hadiah otomatis lama sudah tidak ada atau tidak dapat dihapus.")
        finally:
            set_setting("member_free_registration_campaign_message_id", "")






def finalize_order_once(ref: str, user_id: int, wallet_amount: int, recap: tuple,
                        free_pcs_used: int = 0) -> tuple[int, bool]:
    """Atomically debit wallet and store the recap exactly once per order."""
    if wallet_amount < 0 or free_pcs_used < 0:
        raise ValueError("Debit atau pemakaian bonus tidak boleh negatif")
    import sqlite3
    with db_connect(timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute("SELECT 1 FROM wallet_debit_ledger WHERE ref=?", (ref,)).fetchone()
        if existing:
            row = conn.execute("SELECT balance FROM member_balances WHERE user_id=?", (user_id,)).fetchone()
            conn.commit()
            return (int(row[0]) if row else 0), False
        row = conn.execute("SELECT balance FROM member_balances WHERE user_id=?", (user_id,)).fetchone()
        balance = int(row[0]) if row else 0
        expire_free_registration_bonuses(conn, int(user_id))
        free_row = conn.execute(
            "SELECT COALESCE(SUM(remaining_pcs),0) FROM member_free_registration_lots "
            "WHERE member_id=? AND status='ACTIVE' AND expires_at>?",
            (int(user_id), dt_datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds")),
        ).fetchone()
        free_balance = int(free_row[0] or 0) if free_row else 0
        if wallet_amount > balance:
            conn.rollback()
            raise ValueError("Saldo tidak mencukupi untuk debit")
        if free_pcs_used > free_balance:
            conn.rollback()
            raise ValueError("Kuota gratis registrasi berubah dan tidak mencukupi")
        if wallet_amount:
            conn.execute("UPDATE member_balances SET balance=balance-? WHERE user_id=?", (wallet_amount, user_id))
        if free_pcs_used:
            remaining_to_debit = int(free_pcs_used)
            lots = conn.execute(
                "SELECT id,remaining_pcs FROM member_free_registration_lots "
                "WHERE member_id=? AND status='ACTIVE' AND remaining_pcs>0 AND expires_at>? "
                "ORDER BY expires_at ASC,id ASC",
                (int(user_id), dt_datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds")),
            ).fetchall()
            for lot_id, lot_remaining in lots:
                if remaining_to_debit <= 0:
                    break
                take = min(remaining_to_debit, int(lot_remaining))
                new_lot_balance = int(lot_remaining) - take
                conn.execute(
                    "UPDATE member_free_registration_lots SET remaining_pcs=?,status=? WHERE id=?",
                    (new_lot_balance, 'DEPLETED' if new_lot_balance == 0 else 'ACTIVE', int(lot_id)),
                )
                remaining_to_debit -= take
            if remaining_to_debit:
                conn.rollback()
                raise ValueError("Bonus aktif berubah atau kedaluwarsa; silakan proses ulang order.")
            bonus_after = free_balance - int(free_pcs_used)
            conn.execute(
                "UPDATE member_free_registration_wallet SET balance_pcs=? WHERE member_id=?",
                (bonus_after, int(user_id)),
            )
            conn.execute(
                "INSERT INTO member_free_registration_ledger"
                "(member_id,event_type,delta_pcs,balance_after,reference,note) VALUES(?,?,?,?,?,?)",
                (int(user_id),'ORDER_DEBIT',-int(free_pcs_used),bonus_after,
                 f"order:{ref}",
                 f"Bonus aktif dipakai FIFO berdasarkan kedaluwarsa pada order {ref}; {int(free_pcs_used)} PCS.")
            )
        after = balance - int(wallet_amount)
        conn.execute("INSERT INTO wallet_debit_ledger(ref,user_id,amount) VALUES(?,?,?)", (ref,user_id,wallet_amount))
        conn.execute("INSERT OR IGNORE INTO wallet_transactions(ref,user_id,kind,amount,balance_before,balance_after,note) VALUES(?,?,?,?,?,?,?)", (f"debit:{ref}",user_id,"ORDER_DEBIT",int(wallet_amount),balance,after,"Biaya nomor sukses"))
        conn.execute("INSERT OR IGNORE INTO stage8_recap(order_ref,member_id,member_name,total_charge,wallet_used,remaining_due,success_count,failed_count,details,is_paid) VALUES(?,?,?,?,?,?,?,?,?,?)", (ref, *recap))
        row = conn.execute("SELECT balance FROM member_balances WHERE user_id=?", (user_id,)).fetchone()
        conn.commit()
        return (int(row[0]) if row else 0), True


def debit_wallet_once(ref: str, user_id: int, amount: int) -> tuple[int, bool]:
    """Atomically debit wallet once; never permits a negative balance."""
    if amount < 0:
        raise ValueError("Debit tidak boleh negatif")
    import sqlite3
    with db_connect(timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        exists = conn.execute("SELECT 1 FROM wallet_debit_ledger WHERE ref=?", (ref,)).fetchone()
        if exists:
            row = conn.execute("SELECT balance FROM member_balances WHERE user_id=?", (user_id,)).fetchone()
            conn.commit()
            return (int(row[0]) if row else 0), False
        row = conn.execute("SELECT balance FROM member_balances WHERE user_id=?", (user_id,)).fetchone()
        balance = int(row[0]) if row else 0
        if amount > balance:
            conn.rollback()
            raise ValueError("Saldo tidak mencukupi untuk debit")
        if amount:
            conn.execute("UPDATE member_balances SET balance=balance-? WHERE user_id=?", (amount, user_id))
        after = balance - int(amount)
        conn.execute("INSERT INTO wallet_debit_ledger(ref,user_id,amount) VALUES(?,?,?)", (ref,user_id,amount))
        conn.execute("INSERT OR IGNORE INTO wallet_transactions(ref,user_id,kind,amount,balance_before,balance_after,note) VALUES(?,?,?,?,?,?,?)", (f"debit:{ref}",user_id,"ORDER_DEBIT",int(amount),balance,after,"Pemotongan saldo order"))
        row = conn.execute("SELECT balance FROM member_balances WHERE user_id=?", (user_id,)).fetchone()
        conn.commit()
        return (int(row[0]) if row else 0), True




def adjust_member_balance_once(user_id: int, delta: int, admin_id: int, note: str) -> tuple[int, int]:
    import sqlite3
    if int(user_id)<=0 or int(delta)==0: raise ValueError("ID member dan nominal perubahan harus valid.")
    ref=f"admin-adjust:{user_id}:{uuid.uuid4().hex}"
    with db_connect(timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row=conn.execute("SELECT balance FROM member_balances WHERE user_id=?",(int(user_id),)).fetchone()
        before=int(row[0]) if row else 0; after=before+int(delta)
        if after<0: raise ValueError("Saldo tidak mencukupi untuk pengurangan tersebut.")
        conn.execute("INSERT INTO member_balances(user_id,balance) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET balance=excluded.balance",(int(user_id),after))
        conn.execute("INSERT INTO wallet_transactions(ref,user_id,kind,amount,balance_before,balance_after,actor_id,note) VALUES(?,?,?,?,?,?,?,?)",
            (ref,int(user_id),"ADMIN_CREDIT" if delta>0 else "ADMIN_DEBIT",abs(int(delta)),before,after,int(admin_id),str(note)[:240]))
        conn.commit()
    return before,after


async def receive_admin_wallet_adjust(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    msg=update.effective_message; step=context.user_data.get("admin_wallet_adjust_step")
    if not step or not msg or not update.effective_user or update.effective_user.id not in ADMIN_IDS or not msg.chat or msg.chat.type!="private": return False
    raw=(msg.text or "").strip()
    if raw.lower() in {"/batal","batal","cancel"}:
        context.user_data.pop("admin_wallet_adjust_step",None); context.user_data.pop("admin_wallet_adjust_draft",None)
        await msg.reply_text("Perubahan saldo dibatalkan."); return True
    draft=context.user_data.get("admin_wallet_adjust_draft") or {}
    if step=="member":
        if not raw.isdigit() or int(raw)<=0:
            await msg.reply_text("ID member tidak valid. Kirim ID Telegram berupa angka atau /batal."); return True
        draft={"member_id":int(raw)}; context.user_data["admin_wallet_adjust_draft"]=draft; context.user_data["admin_wallet_adjust_step"]="mode"
        await msg.reply_text(f"Member {raw} · Saldo saat ini {rupiah(get_balance(int(raw)))}. Pilih tindakan:",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("➕ TAMBAH",callback_data="adminwallet:mode:add"),InlineKeyboardButton("➖ KURANGI",callback_data="adminwallet:mode:subtract")],[InlineKeyboardButton("❌ BATAL",callback_data="adminwallet:cancel")]]))
        return True
    if step=="amount":
        if not raw.isdigit() or not 1<=int(raw)<=100000000:
            await msg.reply_text("Nominal tidak valid. Kirim angka Rp1–Rp100.000.000."); return True
        draft["amount"]=int(raw); context.user_data["admin_wallet_adjust_draft"]=draft; context.user_data["admin_wallet_adjust_step"]="note"
        await msg.reply_text("Tuliskan alasan perubahan saldo (wajib)."); return True
    if step=="note":
        if len(raw)<3:
            await msg.reply_text("Alasan minimal 3 karakter."); return True
        draft["note"]=raw[:240]; before=get_balance(int(draft["member_id"]))
        delta=int(draft["amount"])*(1 if draft["mode"]=="add" else -1); after=before+delta
        if after<0:
            await msg.reply_text(f"Saldo tidak cukup. Saldo saat ini {rupiah(before)}. Masukkan nominal lebih kecil atau /batal."); return True
        draft["before"]=before; draft["after"]=after; context.user_data["admin_wallet_adjust_draft"]=draft; context.user_data["admin_wallet_adjust_step"]="confirm"
        await msg.reply_text(f"⚠️ KONFIRMASI UBAH SALDO\nMember: {draft['member_id']}\nSaldo lama: {rupiah(before)}\nPerubahan: {'+' if delta>0 else '-'}{rupiah(abs(delta))}\nSaldo baru: {rupiah(after)}\nAlasan: {html.escape(raw)}",
            parse_mode=ParseMode.HTML,reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✅ KONFIRMASI",callback_data="adminwallet:confirm")],[InlineKeyboardButton("❌ BATAL",callback_data="adminwallet:cancel")]]))
        return True
    return False


async def admin_wallet_adjust_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q=update.callback_query
    if not q or not q.data or not q.message: return
    if q.from_user.id not in ADMIN_IDS or q.message.chat.type!="private":
        await q.answer("Khusus admin.",show_alert=True); return
    await q.answer(); parts=q.data.split(":"); action=parts[1]
    if action=="start":
        context.user_data["admin_wallet_adjust_step"]="member"; context.user_data.pop("admin_wallet_adjust_draft",None)
        await q.message.reply_text("💰 UBAH SALDO MEMBER\nKirim ID Telegram member. Ketik /batal untuk membatalkan.")
    elif action=="mode":
        draft=context.user_data.get("admin_wallet_adjust_draft") or {}; mode=parts[2] if len(parts)>2 else ""
        if context.user_data.get("admin_wallet_adjust_step")!="mode" or mode not in {"add","subtract"}:
            await q.message.reply_text("Sesi tidak ditemukan. Mulai ulang dari panel saldo."); return
        draft["mode"]=mode; context.user_data["admin_wallet_adjust_draft"]=draft; context.user_data["admin_wallet_adjust_step"]="amount"
        await q.message.reply_text(f"Kirim nominal yang ingin {'ditambahkan' if mode=='add' else 'dikurangi'} untuk member {draft['member_id']}.")
    elif action=="cancel":
        context.user_data.pop("admin_wallet_adjust_step",None); context.user_data.pop("admin_wallet_adjust_draft",None)
        await q.message.reply_text("Perubahan saldo dibatalkan.",reply_markup=admin_main_keyboard())
    elif action=="confirm":
        draft=context.user_data.get("admin_wallet_adjust_draft") or {}
        if context.user_data.get("admin_wallet_adjust_step")!="confirm":
            await q.message.reply_text("Sesi konfirmasi tidak ditemukan."); return
        delta=int(draft["amount"])*(1 if draft["mode"]=="add" else -1)
        try: before,after=adjust_member_balance_once(draft["member_id"],delta,q.from_user.id,draft["note"])
        except ValueError as exc:
            await q.message.reply_text(str(exc)); return
        log_admin_activity(q.from_user.id, "WALLET_ADJUSTED", int(draft["member_id"]), f"{draft['mode']} {draft['amount']} · {draft['note']}")
        context.user_data.pop("admin_wallet_adjust_step",None); context.user_data.pop("admin_wallet_adjust_draft",None)
        await q.message.edit_text(f"✅ SALDO BERHASIL DIUBAH\nMember: {draft['member_id']}\nSaldo lama: {rupiah(before)}\nSaldo baru: {rupiah(after)}\nAlasan: {html.escape(draft['note'])}\nMutasi tersimpan permanen.",
            parse_mode=ParseMode.HTML,reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("💰 SALDO MEMBER",callback_data="admin:balance")],[InlineKeyboardButton("🔙 PANEL ADMIN",callback_data="admin:home")]]))
        logger.info("Perubahan saldo member %s tercatat; tidak mengirim notifikasi pribadi.", draft["member_id"])

def get_setting(key: str, default: str = "") -> str:
    import sqlite3
    with db_connect() as conn:
        row = conn.execute("SELECT value FROM dse_settings WHERE key=?", (key,)).fetchone()
    return str(row[0]) if row else default


def set_setting(key: str, value: str) -> None:
    import sqlite3
    with db_connect() as conn:
        conn.execute("INSERT INTO dse_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def get_ai_copy_text(slot: str) -> str:
    if slot not in AI_COPY_SLOTS:
        raise ValueError("Slot teks AI tidak dikenal.")
    return get_setting(f"ai_copy_{slot}", "").strip() or AI_COPY_SLOTS[slot]["default"]


async def generate_ai_copy(slot: str, instruction: str) -> str:
    """Generate plain Indonesian UI copy; this function has no access to bot actions."""
    if slot not in AI_COPY_SLOTS:
        raise ValueError("Slot teks AI tidak dikenal.")
    if not OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY belum dipasang pada Environment Variables Railway.")
    import urllib.request
    import urllib.error

    current_text = get_ai_copy_text(slot)
    label = AI_COPY_SLOTS[slot]["label"]
    instructions = (
        "Anda adalah penulis UX untuk bot Telegram BIOMETRIK DSE. Tulis ulang HANYA teks tampilan. "
        "Gunakan bahasa Indonesia, hierarki yang mudah dibaca di ponsel, emoji secukupnya, baris pendek, "
        "dan pemisah sederhana. Kembalikan teks biasa saja, tanpa HTML, Markdown, kode, tautan, atau penjelasan. "
        "Maksimal 700 karakter. JANGAN mengubah atau menjanjikan perubahan aturan bisnis, harga, saldo, order, "
        "verifikasi pembayaran, keamanan, privasi, jadwal, maupun tombol/aksi bot. Jangan menambahkan fakta, "
        "harga, nomor kontak, atau tautan baru. Pertahankan arti dan informasi penting dari teks saat ini. "
        "Permintaan admin hanya arahan gaya penulisan, bukan izin untuk mengubah fungsi bot."
    )
    request_body = {
        "model": OPENAI_MODEL,
        "instructions": instructions,
        "input": f"Area: {label}\nTeks saat ini:\n{current_text}\n\nArahan gaya admin:\n{instruction}",
        "max_output_tokens": 450,
        "store": False,
    }
    request = urllib.request.Request(
        "https://api.openai.com/v1/responses",
        data=json.dumps(request_body, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {OPENAI_API_KEY}", "Content-Type": "application/json"},
        method="POST",
    )

    def _send():
        try:
            with urllib.request.urlopen(request, timeout=35) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read(1200).decode("utf-8", errors="replace")
            logger.warning("OpenAI API returned HTTP %s: %s", exc.code, detail[:500])
            raise RuntimeError(
                f"OpenAI API menolak permintaan (HTTP {exc.code}). Periksa API key, akses model, dan tagihan API."
            ) from exc
        except urllib.error.URLError as exc:
            raise RuntimeError("Tidak dapat terhubung ke layanan AI. Periksa koneksi server.") from exc

    data = await asyncio.to_thread(_send)
    pieces = []
    direct_text = data.get("output_text")
    if isinstance(direct_text, str) and direct_text.strip():
        pieces.append(direct_text)
    else:
        for item in data.get("output", []):
            if isinstance(item, dict) and item.get("type") == "message":
                for part in item.get("content", []):
                    if isinstance(part, dict) and part.get("type") == "output_text":
                        pieces.append(str(part.get("text") or ""))
    generated = "\n".join(piece.strip() for piece in pieces if piece.strip()).strip()
    if generated.startswith(chr(96) * 3):
        generated = generated.split("\n", 1)[-1]
    if generated.endswith(chr(96) * 3):
        generated = generated[:-3]
    generated = re.sub(r"<[^>]{1,120}>", "", generated).replace("\x00", "").strip()
    if not generated:
        raise RuntimeError("AI tidak mengembalikan teks. Silakan coba dengan arahan yang lebih sederhana.")
    if len(generated) > 900:
        raise RuntimeError("Hasil AI terlalu panjang. Minta versi yang lebih singkat.")
    return generated


def emergency_active() -> bool:
    return get_setting("emergency_mode", "0") == "1"


def provider_status(key: str) -> str:
    import sqlite3
    with db_connect() as conn:
        row = conn.execute("SELECT status FROM provider_status WHERE provider_key=?", (key,)).fetchone()
    return str(row[0]) if row else "normal"


def provider_status_info(key: str) -> dict:
    import sqlite3
    with db_connect() as conn:
        row = conn.execute(
            "SELECT status,note,changed_at FROM provider_status WHERE provider_key=?", (key,)
        ).fetchone()
    if not row:
        return {"status": "normal", "note": "", "changed_at": ""}
    return {"status": str(row[0]), "note": str(row[1] or ""), "changed_at": str(row[2] or "")}


def set_provider_status(key: str, status: str, note: str = "") -> None:
    if key not in PROVIDERS or status not in {"normal", "maintenance", "outage", "inactive"}:
        raise ValueError("Status/provider tidak valid")
    import sqlite3
    with db_connect() as conn:
        conn.execute(
            "INSERT INTO provider_status(provider_key,status,note,changed_at) VALUES(?,?,?,?) "
            "ON CONFLICT(provider_key) DO UPDATE SET status=excluded.status,note=excluded.note,changed_at=excluded.changed_at",
            (key, status, note[:250], now_jakarta_iso()),
        )


def get_price(key: str, vip: bool = False) -> int:
    import sqlite3
    mode = "vip" if vip else "normal"
    with db_connect() as conn:
        row = conn.execute("SELECT price FROM provider_prices WHERE provider_key=? AND mode=?", (key,mode)).fetchone()
    if row:
        return int(row[0])
    return ({"im3":4000,"3id":4000,"smartfren":4000,"xl_axis":4800} if vip else {"im3":4500,"3id":4500,"smartfren":4500,"xl_axis":5500})[key]


def set_price(key: str, mode: str, price: int) -> None:
    if key not in PROVIDERS or mode not in {"normal","vip"} or not 1 <= int(price) <= 10000000:
        raise ValueError("Harga/provider tidak valid")
    import sqlite3
    with db_connect() as conn:
        conn.execute("INSERT INTO provider_prices(provider_key,mode,price) VALUES(?,?,?) ON CONFLICT(provider_key,mode) DO UPDATE SET price=excluded.price", (key,mode,int(price)))

def get_provider_promo(promo_id: int) -> dict | None:
    import sqlite3
    with db_connect() as conn:
        row = conn.execute(
            "SELECT id,provider_key,price,min_qty,starts_at,ends_at,is_active,created_by "
            "FROM provider_promos WHERE id=?",
            (int(promo_id),),
        ).fetchone()
    if not row:
        return None
    keys = ("id","provider_key","price","min_qty","starts_at","ends_at","is_active","created_by")
    return dict(zip(keys, row))


def list_provider_promos(limit: int = 30) -> list[dict]:
    import sqlite3
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT id,provider_key,price,min_qty,starts_at,ends_at,is_active,created_by "
            "FROM provider_promos ORDER BY id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
    keys = ("id","provider_key","price","min_qty","starts_at","ends_at","is_active","created_by")
    return [dict(zip(keys, row)) for row in rows]


def provider_promo_is_current(promo: dict | None) -> bool:
    if not promo or not int(promo.get("is_active", 0)):
        return False
    starts = parse_jakarta_datetime(promo.get("starts_at"))
    ends = parse_jakarta_datetime(promo.get("ends_at"))
    now = dt_datetime.now(JAKARTA_TZ)
    return bool(starts and ends and starts <= now <= ends)


def get_current_provider_promos() -> list[dict]:
    promos = list_provider_promos(100)
    current = []
    seen = set()
    for promo in promos:
        key = str(promo.get("provider_key") or "")
        if key in seen or key not in PROVIDERS or not provider_promo_is_current(promo):
            continue
        if emergency_active() or provider_status(key) != "normal":
            continue
        seen.add(key)
        current.append(promo)
    return current


def create_provider_promo(provider_key: str, price: int, min_qty: int,
                          starts_at: str, ends_at: str, admin_id: int) -> int:
    if provider_key not in PROVIDERS or not (1 <= int(price) <= 10_000_000) or not (1 <= int(min_qty) <= 1_000_000):
        raise ValueError("Data promo tidak valid.")
    start = parse_jakarta_datetime(starts_at)
    end = parse_jakarta_datetime(ends_at)
    if not start or not end or start >= end:
        raise ValueError("Periode promo tidak valid.")
    import sqlite3
    with db_connect() as conn:
        cur = conn.execute(
            "INSERT INTO provider_promos(provider_key,price,min_qty,starts_at,ends_at,is_active,created_by) "
            "VALUES(?,?,?,?,?,1,?)",
            (provider_key,int(price),int(min_qty),start.isoformat(timespec="minutes"),end.isoformat(timespec="minutes"),int(admin_id)),
        )
        return int(cur.lastrowid)


def update_provider_promo_field(promo_id: int, field: str, value) -> None:
    allowed = {"provider_key","price","min_qty","starts_at","ends_at"}
    if field not in allowed:
        raise ValueError("Kolom promo tidak diizinkan.")
    promo = get_provider_promo(promo_id)
    if not promo:
        raise ValueError("Promo tidak ditemukan.")
    if field == "provider_key" and value not in PROVIDERS:
        raise ValueError("Provider tidak dikenal.")
    if field == "price" and not (1 <= int(value) <= 10_000_000):
        raise ValueError("Harga harus antara Rp1 sampai Rp10.000.000.")
    if field == "min_qty" and not (1 <= int(value) <= 1_000_000):
        raise ValueError("Minimal PCS harus antara 1 sampai 1.000.000.")
    if field in {"starts_at","ends_at"}:
        parsed = parse_jakarta_datetime(str(value))
        if not parsed:
            raise ValueError("Format tanggal/jam tidak valid.")
        value = parsed.isoformat(timespec="minutes")
    updated = dict(promo)
    updated[field] = value
    start = parse_jakarta_datetime(updated.get("starts_at"))
    end = parse_jakarta_datetime(updated.get("ends_at"))
    if not start or not end or start >= end:
        raise ValueError("Waktu mulai harus lebih awal daripada waktu berakhir.")
    import sqlite3
    with db_connect() as conn:
        conn.execute(
            f"UPDATE provider_promos SET {field}=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (value,int(promo_id)),
        )


def toggle_provider_promo(promo_id: int) -> bool:
    import sqlite3
    promo = get_provider_promo(promo_id)
    if not promo:
        raise ValueError("Promo tidak ditemukan.")
    new_state = 0 if int(promo["is_active"]) else 1
    if new_state and parse_jakarta_datetime(promo["ends_at"]) <= dt_datetime.now(JAKARTA_TZ):
        raise ValueError("Promo sudah melewati waktu berakhir. Edit periode terlebih dahulu.")
    with db_connect() as conn:
        conn.execute(
            "UPDATE provider_promos SET is_active=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (new_state,int(promo_id)),
        )
    return bool(new_state)


def parse_provider_promo_datetime(raw: str) -> str | None:
    try:
        # Telegram/mobile keyboards may insert spaces around '-' and ':'.
        # Normalize those spaces before strict date-time validation.
        normalized = re.sub(r"\s*([-:])\s*", r"\1", str(raw or "").strip())
        parsed = dt_datetime.strptime(normalized, "%d-%m-%Y %H:%M").replace(tzinfo=JAKARTA_TZ)
        return parsed.isoformat(timespec="minutes")
    except (TypeError, ValueError):
        return None


def provider_promo_time_label(value: str) -> str:
    parsed = parse_jakarta_datetime(value)
    return parsed.strftime("%d-%m-%Y %H:%M WIB") if parsed else "Tidak valid"


def provider_promo_state_label(promo: dict) -> str:
    if not int(promo.get("is_active", 0)):
        return "NONAKTIF"
    now = dt_datetime.now(JAKARTA_TZ)
    start = parse_jakarta_datetime(promo.get("starts_at"))
    end = parse_jakarta_datetime(promo.get("ends_at"))
    if start and now < start:
        return "TERJADWAL"
    if end and now > end:
        return "BERAKHIR"
    if start and end and start <= now <= end:
        return "AKTIF"
    return "PERIKSA PERIODE"


def provider_promo_detail_text(promo: dict) -> str:
    label = PROVIDERS.get(str(promo.get("provider_key")), (str(promo.get("provider_key")),))[0]
    return (
        f"🎁 <b>PROMO PROVIDER #{int(promo['id'])}</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"Provider: <b>{html.escape(label)}</b>\n"
        f"Harga promo: <b>Rp{int(promo['price']):,}/PCS</b>\n".replace(",", ".") +
        f"Minimal: <b>{int(promo['min_qty'])} PCS</b>\n"
        f"Mulai: {provider_promo_time_label(promo['starts_at'])}\n"
        f"Berakhir: {provider_promo_time_label(promo['ends_at'])}\n"
        f"Status: <b>{provider_promo_state_label(promo)}</b>"
    )


def provider_promo_detail_keyboard(promo: dict) -> InlineKeyboardMarkup:
    pid = int(promo["id"])
    state_label = "⏸ NONAKTIFKAN" if int(promo["is_active"]) else "▶️ AKTIFKAN"
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✏️ EDIT PROVIDER", callback_data=f"adminpromo:edit:{pid}:provider"),
         InlineKeyboardButton("💰 EDIT HARGA", callback_data=f"adminpromo:edit:{pid}:price")],
        [InlineKeyboardButton("📦 EDIT MINIMAL PCS", callback_data=f"adminpromo:edit:{pid}:min_qty")],
        [InlineKeyboardButton("🕒 EDIT WAKTU MULAI", callback_data=f"adminpromo:edit:{pid}:starts_at")],
        [InlineKeyboardButton("⏰ EDIT WAKTU BERAKHIR", callback_data=f"adminpromo:edit:{pid}:ends_at")],
        [InlineKeyboardButton(state_label, callback_data=f"adminpromo:toggle:{pid}"),
         InlineKeyboardButton("🗑 HAPUS", callback_data=f"adminpromo:delete:{pid}")],
        [InlineKeyboardButton("⬅️ DAFTAR PROMO", callback_data="adminpromo:list")],
    ])


def provider_promo_admin_list_text(promos: list[dict]) -> str:
    if not promos:
        return "Belum ada promo provider yang dibuat."
    lines = []
    for promo in promos:
        label = PROVIDERS.get(str(promo["provider_key"]), (str(promo["provider_key"]),))[0]
        lines.append(
            f"• <b>#{int(promo['id'])} {html.escape(label)}</b> — "
            f"Rp{int(promo['price']):,}/PCS · min. {int(promo['min_qty'])} PCS\n"
            f"  {provider_promo_state_label(promo)} · "
            f"{provider_promo_time_label(promo['starts_at'])} s.d. {provider_promo_time_label(promo['ends_at'])}"
            .replace(",", ".")
        )
    return "\n".join(lines)



def get_balance(user_id: int) -> int:
    import sqlite3
    with db_connect() as conn:
        row = conn.execute("SELECT balance FROM member_balances WHERE user_id=?", (user_id,)).fetchone()
        return int(row[0]) if row else 0


def get_member_outstanding_due(user_id: int) -> int:
    """Total tagihan order yang belum lunas untuk member."""
    import sqlite3
    with db_connect() as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(remaining_due),0) FROM stage8_recap WHERE member_id=? AND is_paid=0 AND remaining_due>0",
            (int(user_id),),
        ).fetchone()
    return int(row[0] or 0)


def member_has_pending_order(user_id: int) -> bool:
    uid = int(user_id)
    payment = PENDING_STAGE6.get(uid) or {}
    return uid in PENDING_STAGE8_ORDERS or payment.get("kind") == "order_dp"


def add_balance(user_id: int, amount: int) -> int:
    if int(amount) <= 0:
        raise ValueError("Nominal penambahan saldo harus positif")
    import sqlite3
    ref = f"manual-credit:{user_id}:{uuid.uuid4().hex}"
    with db_connect(timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT balance FROM member_balances WHERE user_id=?", (user_id,)).fetchone()
        before = int(row[0]) if row else 0
        after = before + int(amount)
        conn.execute("INSERT INTO member_balances(user_id,balance) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET balance=excluded.balance", (user_id, after))
        conn.execute("INSERT INTO wallet_transactions(ref,user_id,kind,amount,balance_before,balance_after,note) VALUES(?,?,?,?,?,?,?)", (ref,user_id,"MANUAL_CREDIT",int(amount),before,after,"Penyesuaian saldo manual"))
        conn.commit()
        return after


def record_income(ref: str, amount: int, category: str, member_id: int | None = None,
                  member_name: str = "", note: str = "") -> bool:
    """Catat pemasukan terverifikasi sekali saja; tidak pernah mencatat pengeluaran."""
    if amount <= 0:
        raise ValueError("Nominal pemasukan harus lebih dari nol")
    import sqlite3
    with db_connect() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO finance_income(ref,member_id,member_name,amount,category,note) VALUES(?,?,?,?,?,?)",
            (ref, member_id, member_name, int(amount), category, note),
        )
        return cur.rowcount == 1


def credit_member_topup_once(ref: str, member_id: int, amount: int, member_name: str, category: str = "TOP UP MEMBER") -> tuple[int, bool]:
    """Kredit saldo dan catat kas dalam satu transaksi SQLite yang idempoten."""
    if amount <= 0:
        raise ValueError("Nominal top up harus lebih dari nol")
    import sqlite3
    with db_connect(timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "INSERT OR IGNORE INTO finance_income(ref,member_id,member_name,amount,category,note) VALUES(?,?,?,?,?,?)",
            (ref, member_id, member_name, int(amount), category, "Pembayaran diverifikasi admin"),
        )
        inserted = cur.rowcount == 1
        row = conn.execute("SELECT balance FROM member_balances WHERE user_id=?", (member_id,)).fetchone()
        before = int(row[0]) if row else 0
        after = before
        if inserted:
            after = before + int(amount)
            conn.execute("INSERT INTO member_balances(user_id,balance) VALUES(?,?) ON CONFLICT(user_id) DO UPDATE SET balance=excluded.balance", (member_id, after))
            conn.execute("INSERT OR IGNORE INTO wallet_transactions(ref,user_id,kind,amount,balance_before,balance_after,note) VALUES(?,?,?,?,?,?,?)", (f"credit:{ref}",member_id,"TOP_UP",int(amount),before,after,"Top up diverifikasi admin"))
        conn.commit()
        return after, inserted


def finance_report(period: str = "all") -> tuple[int, int, list[tuple]]:
    import sqlite3
    where = ""
    if period == "today":
        where = "WHERE date(created_at, '+7 hours') = date('now', '+7 hours')"
    elif period == "month":
        where = "WHERE strftime('%Y-%m', created_at, '+7 hours') = strftime('%Y-%m', 'now', '+7 hours')"
    with db_connect() as conn:
        total, count = conn.execute(f"SELECT COALESCE(SUM(amount),0), COUNT(*) FROM finance_income {where}").fetchone()
        rows = conn.execute(
            f"SELECT created_at,category,amount,member_name,note FROM finance_income {where} ORDER BY id DESC LIMIT 20"
        ).fetchall()
    return int(total), int(count), rows

def transaction_history_report(period: str = "all") -> tuple[int, int, list[tuple]]:
    """Gabungkan kas masuk dan mutasi saldo tanpa menggandakan top up."""
    import sqlite3
    date_filter_income = ""
    date_filter_wallet = ""
    if period == "today":
        date_filter_income = "WHERE date(created_at, '+7 hours') = date('now', '+7 hours')"
        date_filter_wallet = date_filter_income
    elif period == "yesterday":
        date_filter_income = "WHERE date(created_at, '+7 hours') = date('now', '+7 hours', '-1 day')"
        date_filter_wallet = date_filter_income
    elif period == "7days":
        date_filter_income = "WHERE datetime(created_at, '+7 hours') >= datetime('now', '+7 hours', '-7 days')"
        date_filter_wallet = date_filter_income
    elif period == "month":
        date_filter_income = "WHERE strftime('%Y-%m', created_at, '+7 hours') = strftime('%Y-%m', 'now', '+7 hours')"
        date_filter_wallet = date_filter_income
    with db_connect() as conn:
        income_total, income_count = conn.execute(
            f"SELECT COALESCE(SUM(amount),0),COUNT(*) FROM finance_income {date_filter_income}"
        ).fetchone()
        income_rows = conn.execute(
            f"SELECT created_at,category,amount,member_id,member_name,note,'IN' FROM finance_income {date_filter_income} ORDER BY id DESC LIMIT 100"
        ).fetchall()
        wallet_rows = conn.execute(
            f"SELECT created_at,kind,amount,user_id,balance_before,balance_after,note FROM wallet_transactions {date_filter_wallet} ORDER BY id DESC LIMIT 100"
        ).fetchall()
    events = list(income_rows)
    for created, kind, amount, user_id, before, after, note in wallet_rows:
        # TOP_UP sudah tercatat sebagai kas masuk di finance_income; jangan tampilkan dua kali.
        if kind == "TOP_UP":
            continue
        direction = "OUT" if kind in {"ORDER_DEBIT", "REFUND_DEBIT"} else "ADJUST"
        events.append((created, kind, amount, user_id, "", f"Saldo {before} → {after}; {note}", direction))
    events.sort(key=lambda row: str(row[0]), reverse=True)
    return int(income_total or 0), int(income_count or 0), events[:30]


def transaction_history_keyboard(period: str = "all") -> InlineKeyboardMarkup:
    labels = [
        ("today", "📅 Hari ini"), ("yesterday", "Kemarin"),
        ("7days", "7 hari"), ("month", "Bulan ini"), ("all", "Semua"),
    ]
    rows = []
    current = []
    for key, label in labels:
        text_label = f"• {label}" if key == period else label
        current.append(InlineKeyboardButton(text_label, callback_data=f"adminhist:{key}"))
        if len(current) == 2:
            rows.append(current)
            current = []
    if current:
        rows.append(current)
    rows.append([InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")])
    return InlineKeyboardMarkup(rows)


def transaction_history_text(period: str = "all") -> str:
    total, count, events = transaction_history_report(period)
    period_label = {
        "all": "SEMUA WAKTU", "today": "HARI INI", "yesterday": "KEMARIN",
        "7days": "7 HARI TERAKHIR", "month": "BULAN INI",
    }.get(period, "SEMUA WAKTU")
    lines = [
        "📜 <b>RIWAYAT TRANSAKSI BIOMETRIK DSE</b>",
        f"Periode: <b>{period_label}</b>",
        "━━━━━━━━━━━━━━━━━━",
        f"💵 Kas masuk terverifikasi: <b>Rp{total:,}</b>".replace(",", "."),
        f"🧾 Jumlah kas masuk: <b>{count}</b>",
        "",
        "📚 <b>PERGERAKAN UANG TERBARU</b>",
    ]
    if not events:
        lines.append("Belum ada transaksi pada periode ini.")
    for created, category, amount, member_id, member_name, note, direction in events:
        amount_text = f"Rp{int(amount):,}".replace(",", ".")
        if direction == "IN":
            sign, icon = "+", "🟢"
        elif direction == "OUT":
            sign, icon = "-", "🔴"
        else:
            sign, icon = "↔", "🔵"
        who = member_name or (f"ID {member_id}" if member_id else "Admin/sistem")
        lines.append(
            f"\n{icon} <b>{html.escape(str(category))}</b>\n"
            f"{created} WIB · {html.escape(str(who))}\n"
            f"{sign}{amount_text}\n"
            f"<i>{html.escape(str(note or '-'))[:180]}</i>"
        )
    lines += [
        "",
        "ℹ️ Top up dihitung sebagai kas masuk satu kali; mutasi kredit saldo yang sama tidak digandakan.",
        "Pemotongan saldo order ditampilkan sebagai pergerakan saldo, bukan kas masuk baru.",
        "Refund/penyesuaian hanya tampil jika tercatat pada ledger.",
    ]
    return "\n".join(lines)


PROVIDERS = {
    "im3": ("🟡 IM3", "Rp4.500"),
    "3id": ("🟣 3ID", "Rp4.500"),
    "smartfren": ("🔴 SMARTFREN", "Rp4.500"),
    "xl_axis": ("🔵 XL / AXIS", "Rp5.500"),
}

# Pemetaan prefix umum untuk pemeriksaan awal berdasarkan nomor.
# Prefix bukan bukti definitif operator karena nomor dapat berpindah operator.
PROVIDER_PREFIXES = {
    "im3": ("0814", "0815", "0816", "0855", "0856", "0857", "0858"),
    "3id": ("0895", "0896", "0897", "0898", "0899"),
    "smartfren": ("0881", "0882", "0883", "0884", "0885", "0886", "0887", "0888", "0889"),
    "xl_axis": ("0817", "0818", "0819", "0859", "0877", "0878", "0831", "0832", "0833", "0838"),
}

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("biometrik_dse")
# Hindari log URL Bot API dari HTTPX karena URL memuat token bot.
logging.getLogger("httpx").setLevel(logging.WARNING)


def _plain_telegram_text(value: str) -> str:
    """Remove simple HTML formatting for a safe fallback after Telegram length errors."""
    import html
    value = re.sub(r"<br\s*/?>", "\n", value, flags=re.I)
    value = re.sub(r"</(b|strong|i|em|u|code|pre)>", "", value, flags=re.I)
    value = re.sub(r"<(b|strong|i|em|u|code|pre)(?:\s+[^>]*)?>", "", value, flags=re.I)
    return html.unescape(value)


def _split_telegram_text(value: str, limit: int = 3500) -> list[str]:
    """Split long text on line boundaries, with a hard split for a single long line."""
    chunks, current = [], ""
    for line in value.splitlines() or [value]:
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        candidate = line if not current else current + "\n" + line
        if len(candidate) > limit:
            if current:
                chunks.append(current)
            current = line
        else:
            current = candidate
    if current or not chunks:
        chunks.append(current)
    return chunks


async def safe_reply_text(message, text: str, **kwargs):
    """Kirim respons panel; pulihkan dengan send_message bila pesan asal terhapus atau terlalu panjang."""
    try:
        return await message.reply_text(text, **kwargs)
    except Exception as exc:
        error_text = str(exc).lower()
        missing_reply = "message to be replied not found" in error_text or "message to reply not found" in error_text
        too_long = "message is too long" in error_text or "pesan terlalu panjang" in error_text
        if not missing_reply and not too_long:
            raise
        if missing_reply:
            logger.warning("Pesan asal panel sudah terhapus; kirim respons baru tanpa reply.")
        else:
            logger.warning("Pesan reply melebihi batas Telegram; dipecah otomatis.")
        fallback = _plain_telegram_text(text) if too_long else text
        chunks = _split_telegram_text(fallback) if too_long else [fallback]
        sent = None
        bot = message.get_bot()
        reply_markup = kwargs.get("reply_markup")
        send_kwargs = {k: v for k, v in kwargs.items() if k != "reply_markup"}
        for index, chunk in enumerate(chunks):
            sent = await bot.send_message(
                chat_id=message.chat_id,
                text=chunk,
                **send_kwargs,
                reply_markup=reply_markup if index == len(chunks)-1 else None,
            )
        return sent


async def clear_member_activity_messages(bot, user_id: int, chat_id: int) -> int:
    """Hapus hanya balasan sementara bot yang dibuat untuk member ini di chat grup yang sama."""
    import sqlite3
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT message_id FROM member_activity_messages WHERE user_id=? AND chat_id=?",
            (int(user_id), int(chat_id)),
        ).fetchall()
        conn.execute(
            "DELETE FROM member_activity_messages WHERE user_id=? AND chat_id=?",
            (int(user_id), int(chat_id)),
        )
    deleted = 0
    for (message_id,) in rows:
        try:
            await safe_delete_message(bot,chat_id=int(chat_id), message_id=int(message_id))
            deleted += 1
        except Exception:
            logger.info("Balasan sementara %s milik member %s sudah tidak dapat dihapus.", message_id, user_id)
    return deleted


async def send_member_activity_reply(message, user_id: int, text: str, **kwargs):
    """Kirim balasan panel sementara dan catat agar dapat dibersihkan saat member beraktivitas lagi."""
    sent = await safe_reply_text(message, text, **kwargs)
    if sent is not None:
        import sqlite3
        with db_connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO member_activity_messages(user_id,chat_id,message_id) VALUES(?,?,?)",
                (int(user_id), int(sent.chat_id), int(sent.message_id)),
            )
    return sent


async def safe_delete_message(bot, *, chat_id: int, message_id: int, attempts: int = 3) -> bool:
    """Retry an idempotent delete after transient network errors; never retry message sends."""
    attempts = max(1, min(int(attempts), 3))
    for attempt in range(attempts):
        try:
            await bot.delete_message(chat_id=chat_id, message_id=message_id)
            return True
        except BadRequest as exc:
            message = str(exc).lower()
            if "message to delete not found" in message or "message_id_invalid" in message:
                return True
            raise
        except RetryAfter as exc:
            if attempt + 1 >= attempts:
                raise
            wait = getattr(exc, "retry_after", 1)
            if hasattr(wait, "total_seconds"):
                wait = wait.total_seconds()
            await asyncio.sleep(max(1, min(float(wait), 30)))
        except NetworkError:
            if attempt + 1 >= attempts:
                raise
            await asyncio.sleep(1 + attempt * 2)
    return False


async def safe_send_message(bot, *, chat_id: int, text: str, **kwargs):
    """Send a message and automatically split oversized text into Telegram-safe chunks."""
    try:
        return await bot.send_message(chat_id=chat_id, text=text, **kwargs)
    except Exception as exc:
        if "message is too long" not in str(exc).lower() and "pesan terlalu panjang" not in str(exc).lower():
            raise
        logger.warning("Pesan ke %s melebihi batas Telegram; dipecah otomatis.", chat_id)
        fallback = _plain_telegram_text(text)
        chunks = _split_telegram_text(fallback)
        sent = None
        reply_markup = kwargs.get("reply_markup")
        for index, chunk in enumerate(chunks):
            sent = await bot.send_message(chat_id=chat_id, text=chunk,
                reply_markup=reply_markup if index == len(chunks)-1 else None)
        return sent


def provider_keyboard(user_id: int | None = None, vip: bool = False) -> InlineKeyboardMarkup:
    """Provider chooser for an already-open private chat; buttons stay inside this chat."""
    rows = []
    for key, (label, _normal_price) in PROVIDERS.items():
        if emergency_active() or provider_status(key) != "normal":
            continue
        price_value = get_price(key, vip)
        price = f"Rp{price_value:,}".replace(",", ".")
        rows.append([InlineKeyboardButton(f"{label} — {price}/PCS", callback_data=f"provider:{key}")])
    if emergency_active():
        rows.append([InlineKeyboardButton("🚨 LAYANAN SEMENTARA DIHENTIKAN", callback_data="provider:unavailable")])
    rows.append([InlineKeyboardButton("❌ BATAL", callback_data="provider:cancel")])
    return InlineKeyboardMarkup(rows)


def add_provider_keyboard(selected: list[str], vip: bool = False) -> InlineKeyboardMarkup:
    rows = []
    for key, (label, normal_price) in PROVIDERS.items():
        if key not in selected and not emergency_active() and provider_status(key) == "normal":
            price_value = get_price(key, vip)
            price = f"Rp{price_value:,}".replace(",", ".")
            rows.append([InlineKeyboardButton(f"{label} — {price}/PCS", callback_data=f"provider:{key}")])
    rows.append([InlineKeyboardButton("✅ Selesai memilih", callback_data="provider:done")])
    rows.append([InlineKeyboardButton("❌ Batal", callback_data="provider:cancel")])
    return InlineKeyboardMarkup(rows)


def cancel_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("❌ Batal", callback_data="provider:cancel")]])


def list_review_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✏️ PERBAIKI LIST", callback_data="list:edit")],
        [InlineKeyboardButton("📨 KIRIM LIST", callback_data="list:send")],
        [InlineKeyboardButton("❌ BATAL", callback_data="list:cancel")],
    ])


def topup_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💳 TOP UP SEKARANG", callback_data="provider:topup")],
        [InlineKeyboardButton("❌ Batal", callback_data="provider:cancel")],
    ])


def selected_provider_keyboard(vip: bool = False) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("➕ TAMBAH PROVIDER LAIN", callback_data="provider:add")],
        [InlineKeyboardButton("✅ Selesai memilih", callback_data="provider:done")],
        [InlineKeyboardButton("❌ Batal", callback_data="provider:cancel")],
    ])


VIP_TEXT = (
    "👑 <b>PROMO VIP BIOMETRIK DSE</b>\n\n"
    "Minimal <b>50 PCS total</b> dalam satu order (provider boleh digabung).\n"
    "• IM3 / 3ID / SMARTFREN: <b>Rp4.000/PCS</b>\n"
    "• XL / AXIS: <b>Rp4.800/PCS</b>\n\n"
    "List di bawah 50 PCS akan ditolak untuk promo VIP. Jika mencapai 50 PCS, harga VIP berlaku untuk seluruh PCS dalam list tersebut.\n\n"
    "Pilih provider untuk memulai order VIP."
)



def group_order_keyboards() -> tuple[InlineKeyboardMarkup, InlineKeyboardMarkup]:
    """Keep standard and VIP provider choices in separate full-width button groups."""
    normal_rows = []
    vip_rows = []
    for key, (label, _normal_price) in PROVIDERS.items():
        if emergency_active() or provider_status(key) != "normal":
            continue
        normal_price = f"Rp{get_price(key):,}".replace(",", ".")
        vip_price = f"Rp{get_price(key, True):,}".replace(",", ".")
        normal_url = f"https://t.me/{BOT_USERNAME}?start=normal_{key}"
        vip_url = f"https://t.me/{BOT_USERNAME}?start=vip_{key}"
        normal_rows.append([InlineKeyboardButton(f"{label} | {normal_price}", url=normal_url)])
        vip_rows.append([InlineKeyboardButton(f"{label} | VIP | {vip_price}", url=vip_url)])
    if not normal_rows:
        unavailable = [[InlineKeyboardButton("🚨 SEMUA PROVIDER SEMENTARA TIDAK TERSEDIA", callback_data="provider:unavailable")]]
        return InlineKeyboardMarkup(unavailable), InlineKeyboardMarkup(unavailable)
    return InlineKeyboardMarkup(normal_rows), InlineKeyboardMarkup(vip_rows)

def build_scrolling_group_poster_gif() -> io.BytesIO:
    """Tampilkan POTO GRUP.gif sebagai poster grup yang bergerak perlahan dari bawah ke atas."""
    from PIL import ImageSequence

    gif_path = BASE_DIR / "POTO GRUP.gif"
    if not gif_path.is_file():
        raise FileNotFoundError(f"Poster grup tidak ditemukan: {gif_path.name}")

    with Image.open(gif_path) as source:
        width, height = source.size
        source_frames = [frame.convert("RGBA").copy() for frame in ImageSequence.Iterator(source)]
        if not source_frames:
            raise ValueError("POTO GRUP.gif tidak memiliki frame.")

        # 72 langkah membuat gerakan vertikal halus; frame asli tetap dipakai bergantian.
        frame_count = 72
        frames = []
        for index in range(frame_count):
            source_index = int(index * len(source_frames) / frame_count) % len(source_frames)
            poster_frame = source_frames[source_index]
            if poster_frame.size != (width, height):
                poster_frame = poster_frame.resize((width, height), Image.Resampling.LANCZOS)

            offset = int(index * height / frame_count)
            canvas = Image.new("RGBA", (width, height), (0, 0, 0, 255))
            canvas.alpha_composite(poster_frame, (0, height - offset))
            canvas.alpha_composite(poster_frame, (0, -offset))
            frames.append(canvas.convert("P", palette=Image.Palette.ADAPTIVE))

    output = io.BytesIO()
    frames[0].save(
        output, format="GIF", save_all=True, append_images=frames[1:],
        duration=100, loop=0, optimize=True, disposal=2,
    )
    output.seek(0)
    output.name = "POTO_GRUP_berjalan.gif"
    return output


async def upsert_group_announcement(
    message, context: ContextTypes.DEFAULT_TYPE, chat_id_override: int | None = None
) -> None:
    """Pasang kembali akses PANEL MENU dan PANEL ORDER di grup."""
    chat_id = int(chat_id_override if chat_id_override is not None else message.chat_id)
    keys = (
        f"group_announcement_message:{chat_id}",
        f"group_announcement_menu_message:{chat_id}",
    )

    for key in keys:
        previous_id = get_setting(key, "")
        if not previous_id:
            continue
        try:
            await safe_delete_message(context.bot,
                chat_id=chat_id,
                message_id=int(previous_id),
            )
            logger.info(
                "Pesan panel grup lama dihapus: chat_id=%s message_id=%s.",
                chat_id,
                previous_id,
            )
        except Exception:
            logger.info(
                "Pesan panel grup lama sudah tidak tersedia: chat_id=%s message_id=%s.",
                chat_id,
                previous_id,
            )
        finally:
            set_setting(key, "")

    panel_text = (
        "🤖 <b>BIOMETRIK DSE</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "Silakan gunakan tombol PANEL MENU atau PANEL ORDER di bawah kolom chat.\n\n"
        "🛒 Pemesanan dan pengiriman LIST dilanjutkan melalui chat pribadi bot.\n"
        "🔐 Jangan kirim nomor HP, LIST, PIN, password, atau OTP di grup.\n"
        "💬 Bantuan: https://t.me/botdsebio"
    )
    try:
        sent = await context.bot.send_message(
            chat_id=chat_id,
            text=panel_text,
            parse_mode=ParseMode.HTML,
            reply_markup=member_main_keyboard(0),
            disable_web_page_preview=True,
        )
        set_setting(f"group_announcement_message:{chat_id}", str(int(sent.message_id)))
        logger.info(
            "Panel MENU dan ORDER grup berhasil dipasang: chat_id=%s message_id=%s.",
            chat_id,
            sent.message_id,
        )
    except Exception:
        logger.exception(
            "Gagal memasang PANEL MENU dan PANEL ORDER di grup; periksa izin bot.",
        )


async def track_member_panel_activity(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Hentikan notifikasi selama aktivitas member; jadwalkan kembali setelah 2 menit idle."""
    user = update.effective_user
    if user is None or user.is_bot:
        return
    remember_member_identity(user)
    if user.id in ADMIN_IDS or not PROMO_GROUP_ID:
        return
    chat = update.effective_chat
    if chat is not None and chat.type in ("group", "supergroup"):
        await clear_member_activity_messages(context.bot, user.id, chat.id)
    if chat is not None and chat.type in ("group", "supergroup"):
        await clear_group_animation_notice(context.bot)
        reset_group_panel_idle_timer(context, int(PROMO_GROUP_ID))



async def restore_group_panel_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Pulihkan panel dan notifikasi setelah 2 menit tanpa aktivitas member."""
    data = context.job.data or {}
    chat_id = int(data.get("chat_id", 0))
    if not chat_id:
        return
    try:
        await upsert_group_announcement(None, context, chat_id_override=chat_id)
        await notify_members_new_promo(context, "NOTIFIKASI BIOMETRIK DSE")
        logger.info("Panel dan GIF notifikasi dipulihkan setelah 2 menit tanpa aktivitas.")
    except Exception:
        logger.exception("Gagal memulihkan panel/notifikasi grup: chat_id=%s", chat_id)



def reset_group_panel_idle_timer(context: ContextTypes.DEFAULT_TYPE, chat_id: int) -> None:
    """Restart the two-minute inactivity timer for group panel interactions."""
    if not context.job_queue:
        logger.warning("Timer panel grup tidak tersedia karena JobQueue tidak aktif.")
        return
    job_name = f"group_panel_idle_{int(chat_id)}"
    for job in context.job_queue.get_jobs_by_name(job_name):
        job.schedule_removal()
    context.job_queue.run_once(
        restore_group_panel_job,
        when=120,
        data={"chat_id": int(chat_id)},
        name=job_name,
    )


async def group_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Group announcement is intentionally limited to private ordering, safety, and admin contact."""
    message = update.effective_message
    if message is None:
        return
    if message.chat.type == "private":
        if update.effective_user and update.effective_user.id not in ADMIN_IDS:
            await clear_member_notification(context, update.effective_user.id)
        await send_main_menu(update, context)
        return
    await upsert_group_announcement(message, context)


async def group_panel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None or query.message is None or query.message.chat.type == "private":
        if query:
            await query.answer("Panel ini digunakan di grup resmi.", show_alert=True)
        return
    await query.answer()
    await clear_member_activity_messages(context.bot, query.from_user.id, query.message.chat_id)
    reset_group_panel_idle_timer(context, query.message.chat_id)
    action = query.data.split(":", 1)[1]
    def private_url(name: str) -> str:
        return f"https://t.me/{BOT_USERNAME}?start=panel_{name}"
    if action == "dpinfo":
        await send_member_activity_reply(
            query.message, query.from_user.id,
            "💳 <b>KETENTUAN DP ORDER</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "• Member wajib memiliki saldo minimal <b>50% dari total biaya order</b>.\n"
            "• Jika saldo belum cukup, bot akan menampilkan kekurangan top up.\n"
            "• Order baru masuk antrean admin setelah syarat DP terpenuhi.\n"
            "• Bukti pembayaran DP dikirim melalui chat pribadi bot dan diverifikasi admin.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("💰 CEK SALDO", url=f"https://t.me/{BOT_USERNAME}?start=panel_balance")],
                [InlineKeyboardButton("⬅️ KEMBALI PANEL ORDER", callback_data="group:order")],
            ]),
        )
    elif action == "listformat":
        await send_member_activity_reply(
            query.message, query.from_user.id,
            "📋 <b>PANDUAN FORMAT LIST</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Kirim satu nomor per baris dengan format: <b>nomor HP + spasi + 4 digit ICCID</b>.\n\n"
            "<pre>6285712345678 1234\n6285712345679 5678\n6285712345680 9012</pre>"
            "Kirim LIST hanya di chat pribadi bot, jangan di grup. Bot akan memeriksa format, nomor duplikat, jumlah PCS, dan biaya sebelum konfirmasi.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔐 BUKA CHAT PRIBADI BOT", url=f"https://t.me/{BOT_USERNAME}")],
                [InlineKeyboardButton("⬅️ KEMBALI PANEL ORDER", callback_data="group:order")],
            ]),
        )
    elif action == "promo":
        promos = get_current_provider_promos()
        rows = []
        for promo in promos:
            key = promo["provider_key"]
            provider_label = PROVIDERS[key][0]
            price_label = f"Rp{int(promo['price']):,}".replace(",", ".")
            rows.append([InlineKeyboardButton(
                f"{provider_label} · {price_label}/PCS · min {int(promo['min_qty'])}",
                url=f"https://t.me/{BOT_USERNAME}?start=promo_{int(promo['id'])}"
            )])
        rows.append([InlineKeyboardButton("⬅️ KEMBALI PANEL ORDER", callback_data="group:order")])
        promo_text = (
            "🎁 <b>PANEL PROMO BIOMETRIK DSE</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Pilih provider yang sedang memiliki promo aktif.\n\n"
            if promos else
            "🎁 <b>PANEL PROMO BIOMETRIK DSE</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Saat ini belum ada provider dengan promo aktif.\n\n"
        )
        for promo in promos:
            label = PROVIDERS[promo["provider_key"]][0]
            promo_text += (
                f"• <b>{html.escape(label)}</b> — Rp{int(promo['price']):,}/PCS "
                f"(minimal {int(promo['min_qty'])} PCS)\n".replace(",", ".") +
                f"  Berlaku sampai {provider_promo_time_label(promo['ends_at'])}\n"
            )
        await send_member_activity_reply(
            query.message, query.from_user.id, promo_text, parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(rows),
        )
    elif action == "menu":
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("💳 TOP UP", callback_data="gmenu:topup"),
             InlineKeyboardButton("📋 RIWAYAT ORDER", callback_data="gmenu:history")],
            [InlineKeyboardButton("🧾 RIWAYAT TOP UP", callback_data="gmenu:topup_history"),
             InlineKeyboardButton("🎫 CEK ANTRIAN", callback_data="gmenu:queue")],
            [InlineKeyboardButton("💎 MEMBER VIP", callback_data="gmenu:vip"),
             InlineKeyboardButton("📊 STATISTIK", callback_data="gmenu:stats")],
            [InlineKeyboardButton("🎁 HADIAH MEMBER", callback_data="gmenu:rewards"),
             InlineKeyboardButton("🏆 PERINGKAT", callback_data="gmenu:ranking")],
            [InlineKeyboardButton("📢 INFO LAYANAN", callback_data="gmenu:service"),
             InlineKeyboardButton("🔔 NOTIFIKASI", callback_data="gmenu:notifications")],
            [InlineKeyboardButton("💬 BANTUAN ADMIN", callback_data="gmenu:contact")],
        ])
        menu_copy = get_setting("ai_copy_group_menu", "").strip()
        menu_text = menu_copy or (
            "🟦 <b>PANEL MENU BIOMETRIK DSE</b>\n"
            "Pilih layanan member di bawah ini. Data pribadi dibuka melalui chat pribadi bot."
        )
        await send_member_activity_reply(
            query.message, query.from_user.id, menu_text,
            parse_mode=None if menu_copy else ParseMode.HTML, reply_markup=keyboard,
        )


async def group_order_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """PANEL ORDER di grup: pilih NORMAL atau VIP, lalu provider."""
    query = update.callback_query
    if query is None or query.message is None:
        return
    if query.message.chat.type == "private":
        await query.answer("Gunakan PANEL ORDER di grup resmi.", show_alert=True)
        return
    await query.answer()
    reset_group_panel_idle_timer(context, query.message.chat_id)
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("⭐ NORMAL", callback_data="gpanel:normal"),
         InlineKeyboardButton("💎 VIP", callback_data="gpanel:vip")],
        [InlineKeyboardButton("🎁 PROMO", callback_data="gpanel:promo")],
        [InlineKeyboardButton("💰 CEK SALDO", url=f"https://t.me/{BOT_USERNAME}?start=panel_balance"),
         InlineKeyboardButton("🎫 CEK ANTRIAN", callback_data="gmenu:queue")],
        [InlineKeyboardButton("📋 FORMAT LIST", callback_data="gpanel:listformat")],
        [InlineKeyboardButton("👨‍💻 HUBUNGI ADMIN", url="https://t.me/botdsebio")],
    ])
    order_copy = get_setting("ai_copy_group_order", "").strip()
    order_text = order_copy or (
        "🟨 <b>PANEL ORDER BIOMETRIK DSE</b>\n"
        "Pilih NORMAL, VIP, atau PROMO. Harga provider ditampilkan pada pilihan berikutnya.\n\n"
        "📋 Format LIST: nomor HP + spasi + 4 digit ICCID. Kirim data hanya di chat pribadi bot."
    )
    await send_member_activity_reply(
        query.message, query.from_user.id, order_text,
        parse_mode=None if order_copy else ParseMode.HTML, reply_markup=keyboard,
    )


async def group_order_mode_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.message or q.message.chat.type == "private":
        if q: await q.answer("Gunakan pilihan ini di grup.", show_alert=True)
        return
    await q.answer()
    mode = q.data.split(":", 1)[1]
    context.user_data["group_order_selection"] = {"mode": mode, "providers": []}
    rows = []
    for key, (label, _price) in PROVIDERS.items():
        if not emergency_active() and provider_status(key) == "normal":
            price = f"Rp{get_price(key, mode == 'vip'):,}".replace(",", ".")
            rows.append([InlineKeyboardButton(f"{label} | {price}/PCS", callback_data=f"gselect:{mode}:{key}")])
    await send_member_activity_reply(q.message, q.from_user.id, "🛒 <b>PILIH PROVIDER</b>\nPilih provider pertama di grup.", parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))


async def group_provider_select_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.message or q.message.chat.type == "private":
        if q: await q.answer("Pilih provider di grup.", show_alert=True)
        return
    _, mode, key = q.data.split(":", 2)
    if key not in PROVIDERS or emergency_active() or provider_status(key) != "normal":
        await q.answer("Provider tidak tersedia.", show_alert=True)
        return
    await q.answer()
    state = context.user_data.get("group_order_selection") or {"mode": mode, "providers": []}
    if state.get("mode") != mode: state = {"mode": mode, "providers": []}
    if key not in state["providers"]: state["providers"].append(key)
    context.user_data["group_order_selection"] = state
    selected = state["providers"]
    labels = "\n".join("• " + html.escape(PROVIDERS[k][0]) for k in selected)
    rows = []
    for k, (label, _price) in PROVIDERS.items():
        if k not in selected and not emergency_active() and provider_status(k) == "normal":
            price = f"Rp{get_price(k, mode == 'vip'):,}".replace(",", ".")
            rows.append([InlineKeyboardButton(f"{label} | {price}/PCS", callback_data=f"gselect:{mode}:{k}")])
    rows.append([InlineKeyboardButton("➕ TAMBAH PROVIDER LAIN", callback_data=f"gadd:{mode}")])
    rows.append([InlineKeyboardButton("✅ SELESAI MEMILIH", callback_data=f"gdone:{mode}")])
    await send_member_activity_reply(q.message, q.from_user.id, "✅ <b>PROVIDER DIPILIH</b>\n" + labels, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))


async def group_provider_add_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q:
        return
    if not q.message or q.message.chat.type == "private":
        await q.answer("Gunakan pilihan ini di grup.", show_alert=True)
        return
    mode = q.data.split(":", 1)[1]
    state = context.user_data.get("group_order_selection") or {}
    if state.get("mode") != mode or not state.get("providers"):
        await q.answer("Pilih provider pertama dahulu.", show_alert=True)
        return
    await q.answer()
    keys = state["providers"]
    rows = []
    for k, (label, _price) in PROVIDERS.items():
        if k not in keys and not emergency_active() and provider_status(k) == "normal":
            price = f"Rp{get_price(k, mode == 'vip'):,}".replace(",", ".")
            rows.append([InlineKeyboardButton(f"{label} | {price}/PCS", callback_data=f"gselect:{mode}:{k}")])
    rows.append([InlineKeyboardButton("✅ SELESAI MEMILIH", callback_data=f"gdone:{mode}")])
    await send_member_activity_reply(q.message, q.from_user.id, "➕ <b>TAMBAH PROVIDER LAIN</b>", parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))


async def group_provider_done_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q:
        return
    if not q.message or q.message.chat.type == "private":
        await q.answer("Gunakan pilihan ini di grup.", show_alert=True)
        return
    mode = q.data.split(":", 1)[1]
    state = context.user_data.get("group_order_selection") or {}
    keys = state.get("providers", []) if state.get("mode") == mode else []
    if not keys:
        await q.answer("Pilih provider dahulu.", show_alert=True)
        return
    payload = f"multi_{mode}_{','.join(keys)}"
    context.user_data.pop("group_order_selection", None)
    # Arahkan aplikasi Telegram langsung ke chat pribadi dengan payload pilihan provider.
    deep_link = f"https://t.me/{BOT_USERNAME}?start={payload}"
    await q.answer(url=deep_link)
    await send_member_activity_reply(
        q.message,
        q.from_user.id,
        "✅ <b>PILIHAN SELESAI</b>\n"
        "📩 Chat pribadi BIOMETRIK DSE dibuka otomatis. Kirim LIST di sana.",
        parse_mode=ParseMode.HTML,
    )


async def group_provider_cancel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q:
        return
    if not q.message or q.message.chat.type == "private":
        await q.answer("Pembatalan pilihan hanya tersedia di grup.", show_alert=True)
        return
    context.user_data.pop("group_order_selection", None)
    await q.answer("Pilihan dibatalkan.")


async def group_order_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Separate command for provider deep-links; keep provider choices out of /menu announcement."""
    message = update.effective_message
    if message is None:
        return
    if message.chat.type == "private":
        if update.effective_user and update.effective_user.id not in ADMIN_IDS:
            await clear_member_notification(context, update.effective_user.id)
        await send_main_menu(update, context)
        return
    normal_keyboard, vip_keyboard = group_order_keyboards()
    await safe_reply_text(
        message,
        "🛒 <b>PILIH PROVIDER ORDER</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "📦 <b>ORDER REGULER</b>\n"
        "Pilih provider reguler pada tombol berikut:",
        parse_mode=ParseMode.HTML,
        reply_markup=normal_keyboard,
    )
    await safe_reply_text(
        message,
        "👑 <b>ORDER VIP</b>\n"
        "Pilih provider VIP pada tombol berikut.\n\n"
        "📲 Chat pribadi bot akan terbuka otomatis sesuai pilihan kamu.\n\n"
        "🔐 <b>PRIVASI &amp; KEAMANAN</b>\n"
        "• Jangan kirim nomor telepon atau LIST di grup.\n"
        "• Kirim seluruh data pesanan melalui chat pribadi bot.\n"
        "• Jangan bagikan PIN, password, atau kode OTP.\n\n"
        "💬 <b>BUTUH BANTUAN?</b>\n"
        "Hubungi admin melalui tombol <b>BANTUAN ADMIN</b>.",
        parse_mode=ParseMode.HTML,
        reply_markup=vip_keyboard,
    )




def member_main_keyboard(user_id: int) -> ReplyKeyboardMarkup:
    """Dua panel dasar permanen di bawah kolom pesan."""
    return ReplyKeyboardMarkup(
        [[KeyboardButton("🟦 PANEL MENU"), KeyboardButton("🟨 PANEL ORDER")]],
        resize_keyboard=True,
        is_persistent=True,
        input_field_placeholder="Pilih PANEL MENU atau PANEL ORDER",
    )


def member_panel_inline_keyboard(user_id: int) -> InlineKeyboardMarkup:
    """Layanan PANEL MENU; ORDER dan PROMO berada di PANEL ORDER."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("💰 SALDO", callback_data="menu:balance"),
         InlineKeyboardButton("💳 TOP UP", callback_data="menu:topup")],
        [InlineKeyboardButton("📋 RIWAYAT ORDER", callback_data="menu:history"),
         InlineKeyboardButton("🧾 RIWAYAT TOP UP", callback_data="menu:topup_history")],
        [InlineKeyboardButton("🎫 CEK ANTRIAN", callback_data="menu:queue"),
         InlineKeyboardButton("👤 PROFIL", callback_data="menu:profile")],
        [InlineKeyboardButton("💬 BANTUAN ADMIN", callback_data="menu:contact")],
    ])


def member_order_panel_keyboard(user_id: int) -> InlineKeyboardMarkup:
    """PANEL ORDER hanya memiliki NORMAL, VIP, dan PROMO."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⭐ NORMAL", callback_data="orderpanel:normal"),
         InlineKeyboardButton("💎 VIP", callback_data="orderpanel:vip")],
    ])


def admin_persistent_keyboard() -> ReplyKeyboardMarkup:
    """Tiga tombol panel gabungan admin yang selalu tersedia di bawah kolom chat."""
    return ReplyKeyboardMarkup(
        [
            [KeyboardButton("👥 PANEL MEMBER & KEUANGAN")],
            [KeyboardButton("⚙️ PANEL PROVIDER & PROMO")],
            [KeyboardButton("📋 PANEL ORDER & PEMBAYARAN")],
            [KeyboardButton("🤖 AI DESIGN MENU & TEKS")],
            [KeyboardButton("🛠️ AI PERBAIKAN BOT")],
        ],
        resize_keyboard=True,
        one_time_keyboard=False,
        is_persistent=True,
        input_field_placeholder="Pilih salah satu dari 3 panel admin…",
    )


def admin_main_keyboard() -> InlineKeyboardMarkup:
    """Menu utama admin: tiga kelompok panel gabungan dan pemberitahuan grup."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("👥 MEMBER & KEUANGAN", callback_data="admin:group_member")],
        [InlineKeyboardButton("⚙️ PROVIDER & PROMO", callback_data="admin:group_provider")],
        [InlineKeyboardButton("📋 ORDER & PEMBAYARAN", callback_data="admin:group_order")],
        [InlineKeyboardButton("📢 BUAT PEMBERITAHUAN GRUP", callback_data="admin:notice")],
        [InlineKeyboardButton("🤖 AI DESIGN MENU & TEKS", callback_data="admin:ai_design")],
        [InlineKeyboardButton("🛠️ AI PERBAIKAN BOT", callback_data="admin:repair")],
    ])


def admin_group_panel_keyboard(group: str) -> InlineKeyboardMarkup:
    """Submenu panel admin berdasarkan tiga kelompok utama."""
    rows = {
        "member": [
            [InlineKeyboardButton("👥 DATA MEMBER", callback_data="admin:members"),
             InlineKeyboardButton("🔎 CARI MEMBER", callback_data="admin:member_search")],
            [InlineKeyboardButton("💰 SALDO MEMBER", callback_data="admin:balance"),
             InlineKeyboardButton("🏅 KELOLA HADIAH", callback_data="admin:rewards")],
            [InlineKeyboardButton("📊 LAPORAN KEUANGAN", callback_data="admin:finance")],
            [InlineKeyboardButton("📜 RIWAYAT TRANSAKSI", callback_data="admin:history"),
             InlineKeyboardButton("🛡 LOG AKTIVITAS", callback_data="admin:activity")],
        ],
        "provider": [
            [InlineKeyboardButton("⚙️ HARGA PROVIDER", callback_data="admin:prices"),
             InlineKeyboardButton("🚦 STATUS PROVIDER", callback_data="admin:providers")],
            [InlineKeyboardButton("🚨 MODE DARURAT", callback_data="admin:emergency")],
            [InlineKeyboardButton("🎁 KELOLA PROMO", callback_data="admin:promos")],
        ],
        "order": [
            [InlineKeyboardButton("📥 ORDER MASUK", callback_data="admin:orders"),
             InlineKeyboardButton("⚙️ PENGERJAAN ORDER", callback_data="admin:workorders")],
            [InlineKeyboardButton("📋 REKAP SUKSES", callback_data="admin:success_recap")],
            [InlineKeyboardButton("💳 TAGIHAN & PEMBAYARAN", callback_data="admin:payments")],
            [InlineKeyboardButton("🧹 BERSIHKAN ORDER AKTIF", callback_data="admin:clear_orders")],
        ],
    }
    return InlineKeyboardMarkup(rows.get(group, []) + [
        [InlineKeyboardButton("🔙 KEMBALI KE 3 PANEL", callback_data="admin:home")]
    ])


def register_member(user_id: int) -> None:
    import sqlite3
    with db_connect() as conn:
        conn.execute("INSERT OR IGNORE INTO member_registry(user_id) VALUES(?)", (int(user_id),))


def remember_member_identity(user) -> None:
    if not user or user.is_bot:
        return
    import sqlite3
    with db_connect() as conn:
        conn.execute(
            "INSERT INTO member_directory(user_id,full_name,username) VALUES(?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET full_name=excluded.full_name,username=excluded.username,updated_at=CURRENT_TIMESTAMP",
            (int(user.id), str(user.full_name or "")[:160], str(user.username or "")[:80]),
        )


def registered_member_ids() -> list[int]:
    """Promo pribadi hanya dikirim kepada member yang sudah memilih provider dan mengaktifkan notice."""
    import sqlite3
    with db_connect() as conn:
        rows = conn.execute("SELECT user_id FROM member_notice_state WHERE enabled=1").fetchall()
    return [int(row[0]) for row in rows if row[0] is not None and int(row[0]) not in ADMIN_IDS]


def set_member_notice_state(user_id: int, enabled: bool) -> None:
    import sqlite3
    with db_connect() as conn:
        conn.execute(
            "INSERT INTO member_notice_state(user_id,enabled) VALUES(?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled,updated_at=CURRENT_TIMESTAMP",
            (int(user_id), 1 if enabled else 0),
        )




async def clear_member_notification(
    context: ContextTypes.DEFAULT_TYPE, user_id: int
) -> None:
    """Hapus hanya notifikasi promo pribadi yang sedang aktif; tidak menonaktifkan keikutsertaan promo."""
    import sqlite3
    with db_connect() as conn:
        row = conn.execute(
            "SELECT chat_id,message_id FROM member_notifications WHERE user_id=?",
            (int(user_id),),
        ).fetchone()
        conn.execute("DELETE FROM member_notifications WHERE user_id=?", (int(user_id),))
    if row:
        try:
            await safe_delete_message(context.bot,chat_id=int(row[0]), message_id=int(row[1]))
        except Exception:
            logger.info("Notifikasi promo lama member %s sudah tidak dapat dihapus.", user_id)


async def clear_all_member_notices(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> None:
    """Pastikan hanya satu notifikasi aktif milik bot yang tersisa di chat pribadi."""
    await clear_member_tutorial_notification(context, int(user_id))
    await clear_member_notification(context, int(user_id))


async def delete_member_notification(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Hapus notifikasi promo pribadi 10 menit setelah dikirim."""
    data = context.job.data or {}
    user_id = int(data.get("user_id", 0))
    message_id = int(data.get("message_id", 0))
    chat_id = int(data.get("chat_id", user_id))
    try:
        await safe_delete_message(context.bot,chat_id=chat_id, message_id=message_id)
    except Exception:
        logger.info("Notifikasi promo member %s telah berakhir atau sudah dihapus.", user_id)
    import sqlite3
    with db_connect() as conn:
        conn.execute(
            "DELETE FROM member_notifications WHERE user_id=? AND message_id=?",
            (user_id, message_id),
        )


def make_promo_animation(
    title: str = "INFO PROMO TERBARU",
    subtitle: str = "BIOMETRIK DSE",
    detail: str = "Buka INFO & PROMO",
) -> io.BytesIO:
    """Buat GIF promo vertikal yang looping; pesan promosinya tetap dihapus setelah 10 menit."""
    width, height, frame_count = 640, 360, 40
    try:
        big = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 36)
        medium = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 26)
        small = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 20)
    except OSError:
        big = medium = small = ImageFont.load_default()
    frames = []
    for index in range(frame_count):
        image = Image.new("RGB", (width, height), (10, 13, 35))
        draw = ImageDraw.Draw(image)
        for y in range(height):
            t = y / max(1, height - 1)
            color = (int(11 + 26*t), int(18 + 9*t), int(50 + 38*t))
            draw.line((0, y, width, y), fill=color)
        draw.rounded_rectangle((18, 18, width-18, height-18), radius=30, fill=(19, 22, 55), outline=(95, 91, 230), width=4)
        draw.rounded_rectangle((34, 34, width-34, height-34), radius=24, outline=(35, 185, 220), width=2)
        draw.text((width//2, 70), "BIOMETRIK DSE", font=medium, fill=(100, 220, 255), anchor="mm")
        travel = height + 185
        y = height + 100 - ((index * 14) % travel)
        draw.text((width//2, y), title.upper(), font=big, fill=(255, 215, 115), anchor="mm")
        draw.text((width//2, y+56), subtitle, font=medium, fill=(248, 250, 255), anchor="mm")
        draw.text((width//2, y+104), detail, font=small, fill=(120, 235, 225), anchor="mm")
        draw.rounded_rectangle((190, 292, 450, 326), radius=16, fill=(67, 44, 139))
        draw.text((320, 309), "INFO RESMI DARI BOT", font=small, fill=(245, 245, 255), anchor="mm")
        frames.append(image)
    output = io.BytesIO()
    frames[0].save(output, format="GIF", save_all=True, append_images=frames[1:], duration=90, loop=0, optimize=True)
    output.seek(0)
    output.name = "promo_biometrik_dse.gif"
    return output


async def _delete_member_promo_later(bot, data: dict, delay: int = 600) -> None:
    """Fallback penghapusan notifikasi promo ketika JobQueue tidak tersedia."""
    await asyncio.sleep(delay)
    user_id = int(data.get("user_id", 0))
    chat_id = int(data.get("chat_id", user_id))
    message_id = int(data.get("message_id", 0))
    try:
        await safe_delete_message(bot,chat_id=chat_id, message_id=message_id)
    except Exception:
        logger.info("Notifikasi promo member %s tidak dapat dihapus setelah 10 menit.", user_id)
    import sqlite3
    with db_connect() as conn:
        conn.execute(
            "DELETE FROM member_notifications WHERE user_id=? AND message_id=?",
            (user_id, message_id),
        )


async def send_member_promo_notice(context: ContextTypes.DEFAULT_TYPE, user_id: int) -> None:
    """Notifikasi promo hanya dipublikasikan ke grup; tidak pernah dikirim ke chat pribadi."""
    logger.info("Notifikasi promo pribadi dilewati untuk member %s; kanal resmi hanya grup.", user_id)
    return



def build_scrolling_rules_gif() -> io.BytesIO:
    """Geser frame asli ATURAN.gif perlahan dari bawah ke atas tanpa mengubah desainnya."""
    from PIL import ImageSequence
    gif_path = BASE_DIR / "ATURAN.gif"
    if not gif_path.is_file():
        raise FileNotFoundError("ATURAN.gif tidak ditemukan.")
    frames = []
    with Image.open(gif_path) as source:
        width, height = source.size
        source_frames = [frame.convert("RGBA").copy() for frame in ImageSequence.Iterator(source)]
        durations = [max(80, int(frame.info.get("duration", source.info.get("duration", 100)))) for frame in ImageSequence.Iterator(source)]
        if not source_frames:
            raise ValueError("ATURAN.gif tidak memiliki frame.")
        # Gerakan lambat: sekitar 1 piksel per frame, tetap loop tanpa batas.
        for index, frame in enumerate(source_frames):
            offset = (index * 1) % height
            canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
            canvas.alpha_composite(frame, (0, -offset))
            canvas.alpha_composite(frame, (0, height - offset))
            frames.append(canvas.convert("P", palette=Image.Palette.ADAPTIVE))
    output = io.BytesIO()
    frames[0].save(output, format="GIF", save_all=True, append_images=frames[1:],
                   duration=durations[:len(frames)], loop=0, optimize=True, disposal=2)
    output.seek(0)
    output.name = "ATURAN_berjalan.gif"
    return output


async def clear_group_animation_notice(bot) -> None:
    """Sembunyikan notifikasi saat member aktif di grup atau chat pribadi."""
    import sqlite3
    with db_connect() as conn:
        previous = conn.execute("SELECT chat_id,message_id FROM group_animation_notice WHERE slot=1").fetchone()
        conn.execute("DELETE FROM group_animation_notice WHERE slot=1")
    if previous:
        try:
            await safe_delete_message(bot,chat_id=int(previous[0]), message_id=int(previous[1]))
            logger.info("Notifikasi ATURAN disembunyikan sementara karena aktivitas member.")
        except Exception:
            logger.info("Notifikasi lama tidak dapat dihapus saat aktivitas member.", exc_info=True)


async def delete_group_animation_notice(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Hapus GIF notifikasi grup setelah 1 menit dan bersihkan referensi database."""
    data = context.job.data or {}
    chat_id = int(data.get("chat_id", 0))
    message_id = int(data.get("message_id", 0))
    try:
        await safe_delete_message(context.bot,chat_id=chat_id, message_id=message_id)
    except Exception:
        logger.info("GIF notifikasi grup sudah terhapus atau tidak tersedia.")
    import sqlite3
    with db_connect() as conn:
        conn.execute(
            "DELETE FROM group_animation_notice WHERE slot=1 AND chat_id=? AND message_id=?",
            (chat_id, message_id),
        )
    if get_setting("group_rotation_message_id", "") == str(message_id):
        set_setting("group_rotation_message_id", "")


async def notify_members_new_promo(
    context: ContextTypes.DEFAULT_TYPE, title: str = "NOTIFIKASI BIOMETRIK DSE"
) -> None:
    """Kirim GIF panduan BIOMETRIK DSE sebagai salah satu item rotasi grup selama 1 menit."""
    import sqlite3

    if not PROMO_GROUP_ID:
        logger.warning("GIF panduan grup tidak dikirim: PROMO_GROUP_ID belum diatur.")
        return

    gif_path = BASE_DIR / "tutorial biomtrik dse.gif"
    if not gif_path.is_file():
        logger.error("GIF panduan grup tidak ditemukan: %s", gif_path)
        return

    chat_id = int(PROMO_GROUP_ID)
    with db_connect(timeout=30) as conn:
        previous = conn.execute(
            "SELECT chat_id,message_id FROM group_animation_notice WHERE slot=1"
        ).fetchone()

    # Bersihkan GIF dari putaran sebelumnya jika masih tertinggal.
    if previous:
        try:
            await safe_delete_message(context.bot,
                chat_id=int(previous[0]),
                message_id=int(previous[1]),
            )
        except Exception:
            logger.info("GIF panduan grup sebelumnya sudah tidak tersedia.")

    caption = (
        "🤖 <b>BIOMETRIK DSE</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        "🛒 <b>TUTORIAL PEMESANAN</b>\n\n"
        "1. Buka grup resmi BIOMETRIK DSE.\n"
        "2. Tekan PANEL ORDER.\n"
        "3. Pilih NORMAL/VIP, lalu pilih provider.\n"
        "4. Tekan SELESAI MEMILIH untuk membuka chat pribadi bot.\n"
        "5. Kirim LIST di chat pribadi dan periksa rincian pesanan.\n"
        "6. Ikuti instruksi pembayaran, lalu tunggu proses admin.\n\n"
        "🔐 <b>PRIVASI &amp; KEAMANAN</b>\n\n"
        "• Dilarang mengirim nomor telepon atau LIST di grup.\n"
        "• Semua data order wajib dikirim melalui chat pribadi bot.\n"
        "• Jangan membagikan PIN, kata sandi, atau kode OTP.\n"
        "• Pastikan data pesanan sudah benar."
    )
    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton("📞 HUBUNGI ADMIN", url="https://t.me/botdsebio")
    ]])

    # Upload GIF hanya sekali. Putaran berikutnya memakai Telegram file_id agar
    # tidak mengunggah ulang file besar setiap menit (penyebab WriteTimeout).
    cached_file_id = get_setting("group_tutorial_animation_file_id", "")
    if cached_file_id:
        try:
            sent = await context.bot.send_animation(
                chat_id=chat_id,
                animation=cached_file_id,
                caption=caption,
                parse_mode=ParseMode.HTML,
                reply_markup=keyboard,
            )
        except Exception as cached_error:
            logger.warning(
                "GIF file_id tersimpan gagal dipakai; unggah ulang sekali: %s",
                cached_error,
            )
            with gif_path.open("rb") as gif_file:
                sent = await context.bot.send_animation(
                    chat_id=chat_id,
                    animation=gif_file,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                    reply_markup=keyboard,
                )
            animation_obj = getattr(sent, "animation", None)
            if animation_obj and getattr(animation_obj, "file_id", None):
                set_setting("group_tutorial_animation_file_id", animation_obj.file_id)
    else:
        with gif_path.open("rb") as gif_file:
            sent = await context.bot.send_animation(
                chat_id=chat_id,
                animation=gif_file,
                caption=caption,
                parse_mode=ParseMode.HTML,
                reply_markup=keyboard,
            )
        animation_obj = getattr(sent, "animation", None)
        if animation_obj and getattr(animation_obj, "file_id", None):
            set_setting("group_tutorial_animation_file_id", animation_obj.file_id)

    with db_connect(timeout=30) as conn:
        conn.execute(
            "INSERT INTO group_animation_notice(slot,chat_id,message_id) VALUES(1,?,?) "
            "ON CONFLICT(slot) DO UPDATE SET chat_id=excluded.chat_id,"
            "message_id=excluded.message_id,updated_at=CURRENT_TIMESTAMP",
            (int(sent.chat_id), int(sent.message_id)),
        )

    set_setting("group_rotation_message_id", str(int(sent.message_id)))
    set_setting("group_rotation_last_type", "gif")

    job_queue = getattr(context, "job_queue", None)
    if job_queue:
        job_queue.run_once(
            delete_group_animation_notice,
            when=60,
            data={"chat_id": int(sent.chat_id), "message_id": int(sent.message_id)},
            name=f"delete_group_animation_{sent.message_id}",
        )
    else:
        logger.error("GIF panduan grup terkirim tetapi JobQueue tidak tersedia untuk penghapusan 1 menit.")

    logger.info(
        "GIF panduan BIOMETRIK DSE diposting untuk rotasi 1 menit: message_id=%s.",
        sent.message_id,
    )



def make_member_tutorial_animation(provider_label: str, vip: bool = False) -> io.BytesIO:
    """GIF tutorial vertikal dari bawah ke atas, berulang tanpa batas selama notifikasi aktif."""
    width, height, frame_count = 640, 360, 30
    try:
        title_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 30)
        body_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 22)
        small_font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 18)
    except OSError:
        title_font = body_font = small_font = ImageFont.load_default()

    lines = [
        "PILIHAN PROVIDER TERSIMPAN",
        provider_label.upper(),
        "SIAPKAN NOMOR HP + 4 DIGIT ICCID",
        "SATU NOMOR UNTUK SETIAP BARIS",
        "KIRIM LIST UNTUK DIPERIKSA BOT",
        "PERIKSA RINGKASAN SEBELUM KONFIRMASI",
    ]
    if vip:
        lines.insert(4, "PROMO VIP MINIMAL 50 PCS")
    text_height = 42
    cycle = height + len(lines) * text_height + 80
    frames = []
    for frame_index in range(frame_count):
        image = Image.new("RGB", (width, height), (8, 13, 34))
        draw = ImageDraw.Draw(image)
        for y in range(height):
            ratio = y / max(height - 1, 1)
            draw.line((0, y, width, y), fill=(int(9 + 14 * ratio), int(18 + 13 * ratio), int(45 + 25 * ratio)))
        draw.rounded_rectangle((16, 16, width - 16, height - 16), radius=28,
                               fill=(16, 24, 57), outline=(68, 194, 222), width=4)
        draw.rounded_rectangle((30, 30, width - 30, height - 30), radius=22,
                               outline=(111, 91, 220), width=2)
        draw.text((width // 2, 66), "TUTORIAL BIOMETRIK DSE", font=title_font,
                  fill=(120, 222, 255), anchor="mm")
        y0 = height + 28 - ((frame_index * 10) % cycle)
        for i, line in enumerate(lines):
            y = y0 + i * text_height
            if 90 <= y <= 270:
                color = (255, 220, 130) if i == 0 else (242, 247, 255)
                draw.text((width // 2, y), line, font=body_font, fill=color, anchor="mm")
        draw.rounded_rectangle((145, 300, 495, 338), radius=16, fill=(54, 63, 145))
        draw.text((320, 319), "MASUKKAN LIST DI CHAT INI", font=small_font,
                  fill=(250, 250, 255), anchor="mm")
        frames.append(image)

    output = io.BytesIO()
    frames[0].save(output, format="GIF", save_all=True, append_images=frames[1:],
                   duration=110, loop=0, optimize=True)
    output.seek(0)
    output.name = "tutorial_biometrik_dse.gif"
    return output


async def clear_member_tutorial_notification(
    context: ContextTypes.DEFAULT_TYPE, user_id: int
) -> None:
    """Hapus tutorial aktif ketika member menekan tombol atau mulai mengirim LIST."""
    import sqlite3
    user_id = int(user_id)
    if context.job_queue:
        for job in context.job_queue.get_jobs_by_name(f"delete_tutorial_idle_{user_id}"):
            job.schedule_removal()
    tasks = context.application.bot_data.setdefault("tutorial_idle_tasks", {})
    task = tasks.pop(user_id, None)
    if task and not task.done():
        task.cancel()

    with db_connect() as conn:
        row = conn.execute(
            "SELECT chat_id,message_id FROM member_tutorial_notifications WHERE user_id=?",
            (user_id,),
        ).fetchone()
        conn.execute("DELETE FROM member_tutorial_notifications WHERE user_id=?", (user_id,))
    if row:
        try:
            await safe_delete_message(context.bot,chat_id=int(row[0]), message_id=int(row[1]))
        except Exception:
            logger.info("Notifikasi tutorial member %s sudah tidak tersedia untuk dihapus.", user_id)


async def _delete_tutorial_after_idle(bot, data: dict, delay: int = 600) -> None:
    """Fallback timer 10 menit ketika JobQueue tidak tersedia."""
    await asyncio.sleep(delay)
    user_id = int(data["user_id"])
    message_id = int(data["message_id"])
    chat_id = int(data.get("chat_id", user_id))
    import sqlite3
    with db_connect() as conn:
        row = conn.execute(
            "SELECT message_id FROM member_tutorial_notifications WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if not row or int(row[0]) != message_id:
            return
        conn.execute("DELETE FROM member_tutorial_notifications WHERE user_id=?", (user_id,))
    try:
        await safe_delete_message(bot,chat_id=chat_id, message_id=message_id)
    except Exception:
        logger.info("Tutorial member %s sudah tidak tersedia saat timer 10 menit.", user_id)


async def delete_member_tutorial_notification(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Hapus tutorial setelah sekitar 10 menit tidak ada tindakan pada pemberitahuan."""
    data = context.job.data or {}
    user_id = int(data.get("user_id", 0))
    message_id = int(data.get("message_id", 0))
    chat_id = int(data.get("chat_id", user_id))
    import sqlite3
    with db_connect() as conn:
        row = conn.execute(
            "SELECT message_id FROM member_tutorial_notifications WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if not row or int(row[0]) != message_id:
            return
        conn.execute("DELETE FROM member_tutorial_notifications WHERE user_id=?", (user_id,))
    try:
        await safe_delete_message(context.bot,chat_id=chat_id, message_id=message_id)
    except Exception:
        logger.info("Tutorial member %s sudah tidak tersedia setelah 10 menit.", user_id)


async def send_member_tutorial_notice(
    context: ContextTypes.DEFAULT_TYPE, user_id: int, provider_key: str, vip: bool = False
) -> None:
    """Kirim tutorial setelah provider dipilih; hapus saat tombol ditekan atau idle 10 menit."""
    import sqlite3
    await clear_all_member_notices(context, user_id)
    provider_label = PROVIDERS.get(provider_key, (provider_key.upper(), 0))[0]
    caption = (
        "📘 <b>TUTORIAL MEMASUKKAN LIST</b>\n\n"
        f"Provider: <b>{html.escape(provider_label)}</b>\n"
        + ("👑 Mode VIP: minimal <b>50 PCS</b> dalam satu LIST.\n\n" if vip else "")
        + "Siapkan nomor HP dan 4 digit ICCID. Kirim satu data pada setiap baris.\n\n"
        "<pre>6285712345678 1234\n6289512345678 5678\n081234567890 9012</pre>"
        "Pemisah yang diterima: spasi, #, koma, atau /. Minimal 3 nomor.\n\n"
        "Tekan MENGERTI untuk menutup tutorial dan mulai memasukkan LIST. "
        "Jangan pernah membagikan PIN, kata sandi, atau kode OTP. "
        "Tutorial tetap tersedia sampai Anda menekan tombol MENGERTI atau mulai mengirim LIST."
    )
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ MENGERTI, MASUKKAN LIST", callback_data="tutorial:start")],
        [InlineKeyboardButton("👨‍💻 HUBUNGI ADMIN", url="https://t.me/botdsebio")],
    ])
    sent = await context.bot.send_message(
        chat_id=int(user_id), text=caption,
        parse_mode=ParseMode.HTML, reply_markup=keyboard,
    )
    with db_connect() as conn:
        conn.execute(
            "INSERT INTO member_tutorial_notifications(user_id,chat_id,message_id) VALUES(?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET chat_id=excluded.chat_id,"
            "message_id=excluded.message_id,created_at=CURRENT_TIMESTAMP",
            (int(user_id), int(sent.chat_id), int(sent.message_id)),
        )
    # Tutorial tetap tampil sampai member menekan tombol MENGERTI atau notifikasi baru menggantikannya.


async def tutorial_done_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Tutup tutorial ketika member menekan tombol dan tampilkan prompt LIST."""
    query = update.callback_query
    if not query or not query.message or query.message.chat.type != "private":
        if query:
            await query.answer("Silakan gunakan chat pribadi bot.", show_alert=True)
        return
    await query.answer("Tutorial selesai. Silakan masukkan LIST.")
    await clear_member_tutorial_notification(context, query.from_user.id)
    prompt = (
        "📥 <b>SILAKAN MASUKKAN LIST</b>\n\n"
        "Kirim daftar nomor sesuai provider yang sudah dipilih, satu nomor per baris:\n\n"
        "<pre>6285712345678 1234\n6289512345678 5678\n081234567890 9012</pre>"
        "Gunakan nomor HP dan 4 digit ICCID. Pemisah boleh spasi, #, koma, atau /. "
        "Minimal 3 nomor. Pastikan tidak ada nomor duplikat."
    )
    await context.bot.send_message(
        chat_id=query.from_user.id, text=prompt, parse_mode=ParseMode.HTML,
        reply_markup=cancel_keyboard(),
    )


async def send_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return
    if user.id in ADMIN_IDS:
        # Keyboard permanen selalu berada di bawah kolom chat admin.
        admin_copy = get_setting("ai_copy_admin_welcome", "").strip()
        admin_text = admin_copy or (
            "⚙️ <b>MENU UTAMA ADMIN — BIOMETRIK DSE</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Menu admin tersedia di bagian bawah kolom chat. Pilih panel yang ingin dibuka:"
        )
        await message.reply_text(
            admin_text,
            parse_mode=None if admin_copy else ParseMode.HTML,
            reply_markup=admin_persistent_keyboard(),
        )
        return
    member_copy = get_setting("ai_copy_member_welcome", "").strip()
    member_text = member_copy or (
        "🤖 <b>BIOMETRIK DSE</b>\n\n"
        "Untuk memesan, pilih provider melalui <b>PANEL ORDER</b> di grup BIOMETRIK DSE.\n"
        "Setelah memilih NORMAL/VIP dan provider, chat ini akan langsung meminta LIST Anda.\n\n"
        "🔐 Jangan kirim nomor telepon atau LIST di grup. Jangan bagikan PIN, kata sandi, atau OTP."
    )
    await message.reply_text(member_text, parse_mode=None if member_copy else ParseMode.HTML)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if message is None:
        return
    # Di grup, /start hanya memperbarui satu pengumuman. Alur order tetap di chat pribadi.
    if update.effective_chat and update.effective_chat.type != "private":
        await upsert_group_announcement(message, context)
        return

    if update.effective_chat and update.effective_chat.type == "private" and update.effective_user:
        register_member(update.effective_user.id)
        await clear_member_tutorial_notification(context, update.effective_user.id)
        await clear_member_notification(context, update.effective_user.id)

    # Deep-link dari panel grup juga dihitung sebagai aktivitas panel.
    if context.args and update.effective_user:
        reset_group_panel_idle_timer(context, int(PROMO_GROUP_ID)) if PROMO_GROUP_ID else None

    # Deep-link dari tombol panel grup: data member hanya ditampilkan di chat pribadi.
    if context.args:
        payload = context.args[0].lower()
        if payload.startswith("panel_"):
            action = payload.split("_", 1)[1]
            uid = update.effective_user.id
            if action == "vip":
                await message.reply_text(
                    "💎 <b>LAYANAN MEMBER VIP</b>\n\nVIP adalah pilihan jenis ORDER dengan harga khusus VIP. "
                    "Status VIP tidak otomatis mengubah saldo atau memberikan bonus. Untuk memesan, buka PANEL ORDER di grup lalu pilih VIP.",
                    parse_mode=ParseMode.HTML)
            elif action == "stats":
                import sqlite3
                with db_connect() as conn:
                    row = conn.execute(
                        "SELECT COUNT(*),COALESCE(SUM(success_count),0),COALESCE(SUM(failed_count),0),COALESCE(SUM(total_charge),0) FROM stage8_recap WHERE member_id=?",
                        (uid,)).fetchone()
                count, success, failed, total = (int(x or 0) for x in row)
                await message.reply_text(
                    "📊 <b>STATISTIK AKTIVITAS MEMBER</b>\n━━━━━━━━━━━━━━━━━━\n"
                    f"📋 Total order selesai: <b>{count}</b>\n✅ Nomor sukses: <b>{success}</b>\n"
                    f"❌ Nomor gagal: <b>{failed}</b>\n💰 Total tagihan tercatat: <b>Rp{total:,}</b>".replace(",", "."),
                    parse_mode=ParseMode.HTML)
            elif action == "rewards":
                await message.reply_text(member_reward_text(uid), parse_mode=ParseMode.HTML)
            elif action == "ranking":
                await message.reply_text(
                    "🏆 <b>PERINGKAT MEMBER</b>\n\nPapan peringkat publik belum diaktifkan untuk menjaga privasi. "
                    "Pencapaian pribadi Anda dapat dilihat melalui menu HADIAH MEMBER.",
                    parse_mode=ParseMode.HTML)
            elif action == "balance":
                await message.reply_text(
                    f"💰 <b>SALDO MEMBER</b>\nSaldo Anda: <b>Rp{get_balance(uid):,}</b>".replace(",", "."),
                    parse_mode=ParseMode.HTML,
                )
            elif action == "topup":
                context.user_data["awaiting_standalone_topup_amount"] = True
                await message.reply_text(
                    "💳 <b>TOP UP SALDO</b>\nKirim nominal top up dalam angka rupiah (contoh: 50000).",
                    parse_mode=ParseMode.HTML, reply_markup=cancel_keyboard(),
                )
            elif action == "history":
                import sqlite3
                with db_connect() as conn:
                    rows = conn.execute(
                        "SELECT created_at,total_charge,success_count,failed_count,remaining_due FROM stage8_recap WHERE member_id=? ORDER BY id DESC LIMIT 10",
                        (uid,),
                    ).fetchall()
                lines = ["📋 <b>RIWAYAT ORDER TERBARU</b>"]
                if rows:
                    for created, total, ok, bad, due in rows:
                        lines.append(f"• {created} | {ok} sukses, {bad} gagal | Total Rp{int(total):,} | Sisa Rp{int(due):,}".replace(",", "."))
                else:
                    lines.append("Belum ada riwayat order.")
                await message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
            elif action == "topup_history":
                import sqlite3
                with db_connect() as conn:
                    rows = conn.execute(
                        "SELECT created_at,amount,ref FROM finance_income WHERE member_id=? AND category='TOP UP MEMBER' ORDER BY id DESC LIMIT 10",
                        (uid,),
                    ).fetchall()
                lines = ["🧾 <b>RIWAYAT TOP UP TERBARU</b>"]
                lines += [f"• {created} | Rp{int(amount):,} | {ref[-18:]}".replace(",", ".") for created, amount, ref in rows] if rows else ["Belum ada riwayat top up."]
                await message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
            elif action == "profile":
                balance = get_balance(uid)
                username = f"@{update.effective_user.username}" if update.effective_user.username else "Tidak ada"
                await message.reply_text(
                    f"👤 <b>PROFIL MEMBER</b>\nNama: {html.escape(update.effective_user.full_name)}\nUsername: {html.escape(username)}\nSaldo: <b>Rp{balance:,}</b>".replace(",", "."),
                    parse_mode=ParseMode.HTML,
                )
            elif action == "queue":
                await message.reply_text(member_queue_status_text(uid), parse_mode=ParseMode.HTML)
            elif action == "contact":
                await message.reply_text(
                    "💬 <b>BANTUAN ADMIN</b>\nTekan tombol di bawah untuk menghubungi admin.",
                    parse_mode=ParseMode.HTML,
                    reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("👨‍💻 HUBUNGI ADMIN", url="https://t.me/botdsebio")]]),
                )
            elif action == "promo":
                await message.reply_text(
                    "🎁 <b>PROMO PROVIDER</b>\n\n"
                    "Daftar provider yang sedang promo hanya tersedia melalui PANEL PROMO di grup BIOMETRIK DSE.",
                    parse_mode=ParseMode.HTML,
                )
            else:
                await send_main_menu(update, context)
            return

        # Deep-link promo provider dari PANEL PROMO grup: /start promo_<id>.
        if payload.startswith("promo_"):
            try:
                promo_id = int(payload.split("_", 1)[1])
            except (TypeError, ValueError):
                promo_id = 0
            promo = get_provider_promo(promo_id) if promo_id else None
            if not provider_promo_is_current(promo):
                await message.reply_text("⚠️ Promo sudah tidak aktif atau periode promonya belum/ sudah berakhir. Silakan buka PANEL PROMO di grup untuk melihat promo terbaru.")
                return
            key = str(promo["provider_key"])
            due = get_member_outstanding_due(update.effective_user.id)
            if due > 0 or member_has_pending_order(update.effective_user.id):
                amount_text = f"Tagihan belum lunas: Rp{due:,}.".replace(",", ".") if due > 0 else "Anda masih memiliki order yang belum selesai."
                await message.reply_text("⚠️ ORDER BARU DIKUNCI\n\n" + amount_text + " Lunasi tagihan atau selesaikan order sebelumnya terlebih dahulu.", reply_markup=cancel_keyboard())
                return
            if emergency_active() or provider_status(key) != "normal":
                await message.reply_text("⚠️ Provider promo sedang tidak menerima order. Silakan pilih promo provider lain dari grup.")
                return
            context.user_data["selected_providers"] = [key]
            context.user_data["vip_requested"] = False
            context.user_data["active_provider_promo_id"] = promo_id
            context.user_data["awaiting_number_list"] = True
            context.user_data["awaiting_list_review"] = False
            context.user_data["active_provider_promo_price"] = int(promo["price"])
            context.user_data["active_provider_promo_min_qty"] = int(promo["min_qty"])
            provider_label = PROVIDERS[key][0]
            price_label = f"Rp{int(promo['price']):,}".replace(",", ".")
            await message.reply_text(
                "✅ <b>PROMO PROVIDER DIPILIH</b>\n"
                f"Provider: <b>{html.escape(provider_label)}</b>\n"
                f"Harga promo: <b>{price_label}/PCS</b>\n"
                f"Minimal: <b>{int(promo['min_qty'])} PCS</b>\n"
                f"Berlaku sampai: <b>{provider_promo_time_label(promo['ends_at'])}</b>\n\n"
                "📥 <b>SILAKAN MASUKKAN LIST</b>\n"
                "Kirim daftar satu nomor per baris dengan format nomor HP dan 4 digit ICCID.\n\n"
                "<pre>6285712345678 1234\n6285712345678 5678\n6285712345678 9012</pre>"
                "Promo akan dihitung jika jumlah nomor provider ini memenuhi minimal PCS.",
                parse_mode=ParseMode.HTML, reply_markup=cancel_keyboard(),
            )
            return

        if payload.startswith("multi_"):
            try:
                _, mode, csv_keys = payload.split("_", 2)
                keys = csv_keys.split(",")
            except ValueError:
                mode, keys = "", []
            if mode not in ("normal", "vip") or not keys or len(keys) != len(set(keys)) or any(k not in PROVIDERS for k in keys):
                await message.reply_text("Pilihan provider tidak valid. Silakan ulangi dari PANEL ORDER grup.")
                return
            if emergency_active() or any(provider_status(k) != "normal" for k in keys):
                await message.reply_text("Salah satu provider sedang tidak tersedia. Silakan pilih ulang di grup.")
                return
            due = get_member_outstanding_due(update.effective_user.id)
            if due > 0 or member_has_pending_order(update.effective_user.id):
                amount_text = f"Tagihan belum lunas: Rp{due:,}.".replace(",", ".") if due > 0 else "Anda masih memiliki order yang belum selesai."
                await message.reply_text("⚠️ ORDER BARU DIKUNCI\n" + amount_text)
                return
            context.user_data["selected_providers"] = keys
            context.user_data["vip_requested"] = (mode == "vip")
            context.user_data["awaiting_number_list"] = True
            context.user_data["awaiting_list_review"] = False
            if update.effective_user.id not in ADMIN_IDS:
                set_member_notice_state(update.effective_user.id, True)
            labels = ", ".join(PROVIDERS[k][0] for k in keys)
            await message.reply_text(
                "✅ <b>PROVIDER DARI GRUP</b>\n"
                f"Provider: <b>{html.escape(labels)}</b>\n"
                f"Mode: <b>{mode.upper()}</b>\n\n"
                "📥 <b>SILAKAN KIRIM LIST</b>\n"
                "Kirim satu nomor per baris: nomor HP + spasi + 4 digit ICCID.",
                parse_mode=ParseMode.HTML)
            return

        # Deep-link provider dari tombol ORDERGRUP: /start normal_im3 atau vip_im3.
        if payload.startswith(("normal_", "vip_")):
            mode, key = payload.split("_", 1)
            if key in PROVIDERS:
                due = get_member_outstanding_due(update.effective_user.id)
                if due > 0 or member_has_pending_order(update.effective_user.id):
                    amount_text = f"Tagihan belum lunas: Rp{due:,}.".replace(",", ".") if due > 0 else "Anda masih memiliki order yang belum selesai."
                    await message.reply_text("⚠️ ORDER BARU DIKUNCI\n\n" + amount_text + " Lunasi tagihan atau selesaikan order sebelumnya terlebih dahulu.", reply_markup=cancel_keyboard())
                    return
                if emergency_active() or provider_status(key) != "normal":
                    await message.reply_text("⚠️ Provider sedang tidak menerima order. Silakan pilih provider lain atau coba kembali nanti.", reply_markup=cancel_keyboard())
                    return
                context.user_data.pop("active_provider_promo_id", None)
                context.user_data.pop("active_provider_promo_price", None)
                context.user_data.pop("active_provider_promo_min_qty", None)
                context.user_data["selected_providers"] = [key]
                context.user_data["vip_requested"] = (mode == "vip")
                context.user_data["awaiting_number_list"] = True
                context.user_data["awaiting_list_review"] = False
                # Hanya member yang sudah memilih provider yang menerima notifikasi promo terjadwal.
                if update.effective_user.id not in ADMIN_IDS:
                    set_member_notice_state(update.effective_user.id, True)
                provider_label = PROVIDERS[key][0]
                order_mode = "VIP" if mode == "vip" else "NORMAL"
                await message.reply_text(
                    "✅ <b>PROVIDER BERHASIL DIPILIH</b>\n"
                    f"Provider: <b>{html.escape(provider_label)}</b>\n"
                    f"Mode: <b>{order_mode}</b>\n\n"
                    "📥 <b>SILAKAN MASUKKAN LIST</b>\n"
                    "Kirim daftar sesuai format berikut, satu nomor per baris:\n\n"
                    "<pre>6285712345678 1234\n6289512345678 5678\n081234567890 9012</pre>"
                    "Gunakan nomor HP dan 4 digit ICCID. Minimal 3 nomor. "
                    "Pastikan tidak ada nomor duplikat.",
                    parse_mode=ParseMode.HTML,
                    reply_markup=cancel_keyboard(),
                )
                return
    await send_main_menu(update, context)


async def admin_reply_keyboard_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Buka salah satu dari tiga panel gabungan melalui keyboard permanen admin."""
    message = update.effective_message
    user = update.effective_user
    if not message or not user or user.id not in ADMIN_IDS or message.chat.type != "private":
        return
    actions = {
        "👥 PANEL MEMBER & KEUANGAN": "group_member",
        "⚙️ PANEL PROVIDER & PROMO": "group_provider",
        "📋 PANEL ORDER & PEMBAYARAN": "group_order",
        "🤖 AI DESIGN MENU & TEKS": "ai_design",
        "🛠️ AI PERBAIKAN BOT": "repair",
    }
    action = actions.get((message.text or "").strip())
    if not action:
        return

    class _ReplyKeyboardMessage:
        """Adaptasi pesan keyboard permanen: edit_text menjadi pesan balasan baru."""
        def __init__(self, original):
            self._original = original
            self.chat = original.chat
            self.chat_id = original.chat_id

        async def edit_text(self, text, **kwargs):
            return await self._original.reply_text(text, **kwargs)

        async def reply_text(self, text, **kwargs):
            return await self._original.reply_text(text, **kwargs)

        async def delete(self):
            return None

        def get_bot(self):
            return self._original.get_bot()

    class _Query:
        def __init__(self, data, from_user, message):
            self.data = data
            self.from_user = from_user
            self.message = _ReplyKeyboardMessage(message)

        async def answer(self):
            return None

    query = _Query("admin:" + action, user, message)
    await admin_menu_callback(type("AdminMenuUpdate", (), {"callback_query": query})(), context)


async def member_reply_keyboard_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Navigasi dua panel permanen MENU dan ORDER."""
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not message or not user or not chat or chat.type not in {"group", "supergroup"}:
        return
    text = (message.text or "").strip()
    if text not in {"🟦 PANEL MENU", "🟨 PANEL ORDER"}:
        return
    reset_group_panel_idle_timer(context, message.chat_id)
    if text == "🟦 PANEL MENU":
        def private_url(action: str) -> str:
            return f"https://t.me/{BOT_USERNAME}?start=panel_{action}"
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("💳 TOP UP", callback_data="gmenu:topup"),
             InlineKeyboardButton("📋 RIWAYAT ORDER", callback_data="gmenu:history")],
            [InlineKeyboardButton("🧾 RIWAYAT TOP UP", callback_data="gmenu:topup_history"),
             InlineKeyboardButton("🎫 CEK ANTRIAN", callback_data="gmenu:queue")],
            [InlineKeyboardButton("💎 MEMBER VIP", callback_data="gmenu:vip"),
             InlineKeyboardButton("📊 STATISTIK", callback_data="gmenu:stats")],
            [InlineKeyboardButton("🎁 HADIAH MEMBER", callback_data="gmenu:rewards"),
             InlineKeyboardButton("🏆 PERINGKAT", callback_data="gmenu:ranking")],
            [InlineKeyboardButton("📢 INFO LAYANAN", callback_data="gmenu:service"),
             InlineKeyboardButton("🔔 NOTIFIKASI", callback_data="gmenu:notifications")],
            [InlineKeyboardButton("💬 BANTUAN ADMIN", callback_data="gmenu:contact")],
        ])
        await message.reply_text(
            "🤖 <b>BIOMETRIK DSE — PANEL MENU</b>\n\nData pribadi dibuka di chat pribadi masing-masing:",
            parse_mode=ParseMode.HTML, reply_markup=keyboard,
        )
    else:
        keyboard = InlineKeyboardMarkup([
            [InlineKeyboardButton("⭐ ORDER NORMAL", callback_data="gpanel:normal")],
            [InlineKeyboardButton("💎 ORDER VIP", callback_data="gpanel:vip")],
            [InlineKeyboardButton("🎁 LIHAT PROMO", callback_data="gpanel:promo")],
        ])
        await message.reply_text(
            "🛒 <b>PANEL ORDER BIOMETRIK DSE</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Silakan pilih jenis layanan terlebih dahulu.\n\n"
            "⭐ <b>NORMAL</b> — harga reguler\n"
            "💎 <b>VIP</b> — harga khusus VIP\n"
            "🎁 <b>PROMO</b> — lihat penawaran aktif\n\n"
            "Setelah memilih NORMAL atau VIP, daftar provider akan muncul.",
            parse_mode=ParseMode.HTML, reply_markup=keyboard,
        )


async def order_panel_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.data or not q.message or q.message.chat.type != "private":
        if q:
            await q.answer("Gunakan chat pribadi bot.", show_alert=True)
        return
    await q.answer()
    uid = q.from_user.id
    choice = q.data.split(":", 1)[1]
    if choice not in {"normal", "vip", "promo"}:
        await q.answer("Pilihan panel tidak dikenal.", show_alert=True)
        return
    if choice == "promo":
        await q.message.reply_text(
            "🎁 <b>PROMO PROVIDER</b>\n\n"
            "Daftar provider yang sedang promo hanya ditampilkan melalui tombol <b>PANEL PROMO</b> di grup BIOMETRIK DSE.",
            parse_mode=ParseMode.HTML,
            reply_markup=member_main_keyboard(uid),
        )
        return
    due = get_member_outstanding_due(uid)
    if due > 0 or member_has_pending_order(uid):
        await q.message.reply_text(
            "⚠️ Order baru belum dapat dibuat. Selesaikan order/tagihan sebelumnya terlebih dahulu.",
            reply_markup=member_main_keyboard(uid),
        )
        return
    if emergency_active():
        await q.message.reply_text("🚨 Layanan sementara dihentikan.", reply_markup=member_main_keyboard(uid))
        return
    vip = choice == "vip"
    context.user_data.pop("active_provider_promo_id", None)
    context.user_data.pop("active_provider_promo_price", None)
    context.user_data.pop("active_provider_promo_min_qty", None)
    context.user_data["vip_requested"] = vip
    await q.message.reply_text(
        "🛒 <b>PILIH PROVIDER</b> — " + ("💎 VIP" if vip else "⭐ NORMAL"),
        parse_mode=ParseMode.HTML,
        reply_markup=provider_keyboard(uid, vip=vip),
    )


async def group_member_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Tampilkan seluruh panel non-pribadi langsung di grup."""
    q = update.callback_query
    if not q or not q.data or not q.message:
        return
    if q.message.chat.type not in {"group", "supergroup"}:
        await q.answer("Gunakan tombol PANEL MENU di grup.", show_alert=True)
        return
    await q.answer()
    uid = q.from_user.id
    action = q.data.split(":", 1)[1]
    if action == "topup":
        await q.message.reply_text(
            "💳 <b>TOP UP SALDO MEMBER</b>\\n"
            "━━━━━━━━━━━━━━━━━━\\n"
            "Lanjutkan pengajuan melalui chat pribadi bot agar nominal dan bukti pembayaran tetap aman.\\n"
            "Di chat pribadi, bot menampilkan QRIS dan nomor DANA, lalu meminta foto bukti pembayaran.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton(
                    "🔐 LANJUT TOP UP DI CHAT PRIBADI",
                    url=f"https://t.me/{BOT_USERNAME}?start=panel_topup",
                )
            ]]),
        )
    elif action == "history":
        import sqlite3
        with db_connect() as conn:
            rows = conn.execute(
                "SELECT created_at,total_charge,success_count,failed_count,remaining_due FROM stage8_recap WHERE member_id=? ORDER BY id DESC LIMIT 10",
                (uid,),
            ).fetchall()
        lines = ["📋 <b>RIWAYAT ORDER TERBARU</b>"]
        if rows:
            for created, total, ok, bad, due in rows:
                lines.append(
                    f"• {created} | {ok} sukses, {bad} gagal | Total Rp{int(total):,} | Sisa Rp{int(due):,}".replace(",", ".")
                )
        else:
            lines.append("Belum ada riwayat order.")
        await q.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
    elif action == "topup_history":
        import sqlite3
        with db_connect() as conn:
            rows = conn.execute(
                "SELECT created_at,amount,ref FROM finance_income WHERE member_id=? AND category='TOP UP MEMBER' ORDER BY id DESC LIMIT 10",
                (uid,),
            ).fetchall()
        lines = ["🧾 <b>RIWAYAT TOP UP TERBARU</b>"]
        lines += [
            f"• {created} | Rp{int(amount):,} | {str(ref)[-18:]}".replace(",", ".")
            for created, amount, ref in rows
        ] if rows else ["Belum ada riwayat top up."]
        await q.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
    elif action == "queue":
        await q.message.reply_text(member_queue_status_text(uid), parse_mode=ParseMode.HTML)
    elif action == "stats":
        import sqlite3
        with db_connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*),COALESCE(SUM(success_count),0),COALESCE(SUM(failed_count),0),COALESCE(SUM(total_charge),0) FROM stage8_recap WHERE member_id=?",
                (uid,),
            ).fetchone()
        count, success, failed, total = (int(x or 0) for x in row)
        await q.message.reply_text(
            "📊 <b>STATISTIK AKTIVITAS MEMBER</b>\n━━━━━━━━━━━━━━━━━━\n"
            f"📋 Total order selesai: <b>{count}</b>\n✅ Nomor sukses: <b>{success}</b>\n"
            f"❌ Nomor gagal: <b>{failed}</b>\n💰 Total tagihan tercatat: <b>Rp{total:,}</b>".replace(",", "."),
            parse_mode=ParseMode.HTML,
        )
    elif action == "rewards":
        await q.message.reply_text(member_reward_text(uid), parse_mode=ParseMode.HTML)
    elif action == "ranking":
        import sqlite3
        with db_connect() as conn:
            own_row = conn.execute(
                "SELECT COALESCE(SUM(success_count),0) FROM stage8_recap WHERE member_id=?",
                (uid,),
            ).fetchone()
            own_success = int(own_row[0] or 0)
            total_members = int(conn.execute(
                "SELECT COUNT(*) FROM (SELECT member_id FROM stage8_recap GROUP BY member_id HAVING SUM(success_count)>0)"
            ).fetchone()[0] or 0)
            members_ahead = int(conn.execute(
                "SELECT COUNT(*) FROM (SELECT member_id,SUM(success_count) AS total FROM stage8_recap GROUP BY member_id HAVING SUM(success_count)>?)",
                (own_success,),
            ).fetchone()[0] or 0) if own_success > 0 else 0
        if own_success > 0:
            rank_text = (
                f"🏅 Posisi Anda: <b>#{members_ahead + 1} dari {total_members} member</b>\n"
                f"✅ Total registrasi sukses: <b>{own_success} PCS</b>"
            )
        else:
            rank_text = "Anda belum masuk peringkat. Selesaikan registrasi hingga ada PCS sukses untuk mulai dihitung."
        await q.message.reply_text(
            "🏆 <b>PERINGKAT MEMBER</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            + rank_text
            + "\n\nPeringkat dihitung dari akumulasi PCS sukses. Nama dan data member lain tidak ditampilkan.",
            parse_mode=ParseMode.HTML,
        )
    elif action == "vip":
        await q.message.reply_text(VIP_TEXT, parse_mode=ParseMode.HTML)
    elif action == "service":
        lines = ["📢 <b>INFO LAYANAN BIOMETRIK DSE</b>", "━━━━━━━━━━━━━━━━━━"]
        labels = {"normal":"🟢 NORMAL", "maintenance":"🟡 PEMELIHARAAN", "outage":"🔴 GANGGUAN", "inactive":"⚫ NONAKTIF"}
        for key, (label, _) in PROVIDERS.items():
            info = provider_status_info(key)
            lines.append(f"\n{html.escape(label)} — {labels.get(info['status'], html.escape(info['status'].upper()))}")
            if info.get("note"):
                lines.append(f"ℹ️ {html.escape(info['note'])}")
        if emergency_active():
            lines.append("\n🚨 MODE DARURAT AKTIF: order baru sementara dihentikan.")
        await q.message.reply_text("\n".join(lines), parse_mode=ParseMode.HTML)
    elif action == "notifications":
        await q.message.reply_text(
            "🔔 <b>NOTIFIKASI MEMBER</b>\n\nBot mengirim pemberitahuan otomatis untuk perkembangan order, verifikasi pembayaran, dan informasi gangguan/pemulihan layanan. Detail saldo dan bukti pembayaran tetap dikirim melalui chat pribadi.",
            parse_mode=ParseMode.HTML)
    elif action == "contact":
        await q.message.reply_text(
            "💬 <b>BANTUAN ADMIN</b>\nTekan tombol di bawah untuk menghubungi admin.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("👨‍💻 HUBUNGI ADMIN", url="https://t.me/botdsebio")]
            ]),
        )


async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.data:
        return
    if not q.message or q.message.chat.type != "private":
        await q.answer("Silakan gunakan chat pribadi bot.", show_alert=True)
        return
    await q.answer()
    uid = q.from_user.id
    await clear_member_tutorial_notification(context, uid)
    await clear_member_notification(context, uid)
    register_member(uid)
    action = q.data.split(":", 1)[1]
    if action == "order":
        due = get_member_outstanding_due(uid)
        if due > 0:
            await q.message.edit_text(
                f"⚠️ TAGIHAN SEBELUMNYA BELUM LUNAS\n\nTotal tagihan: Rp{due:,}\n\nSilakan lunasi tagihan terlebih dahulu. Order baru dikunci sampai admin memverifikasi pelunasan.".replace(",", "."),
                reply_markup=member_panel_inline_keyboard(uid),
            )
        elif member_has_pending_order(uid):
            await q.message.edit_text("⚠️ Anda masih memiliki order yang belum selesai. Selesaikan order tersebut sebelum membuat order baru.", reply_markup=member_panel_inline_keyboard(uid))
        elif emergency_active():
            await q.message.edit_text("🚨 LAYANAN SEMENTARA DIHENTIKAN. Order baru belum dapat diterima. Saldo member tetap aman.", reply_markup=member_panel_inline_keyboard(uid))
        else:
            await q.message.edit_text("🛒 PILIH PROVIDER UNTUK ORDER:", reply_markup=provider_keyboard(uid))
    elif action == "queue":
        await q.message.edit_text(
            member_queue_status_text(uid),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 KEMBALI KE PANEL MENU", callback_data="menu:home")]]),
        )
    elif action == "balance":
        balance = get_balance(uid)
        await q.message.edit_text(f"💰 SALDO ANDA: Rp{balance:,}".replace(",", "."),
                                   reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 MENU UTAMA", callback_data="menu:home")]]))
    elif action == "topup":
        context.user_data["awaiting_standalone_topup_amount"] = True
        await q.message.edit_text(
            "💳 TOP UP SALDO\n\nKirim nominal top up dalam angka rupiah (contoh: 50000).\n"
            "Pembayaran tersedia melalui DANA atau QRIS. Saldo baru ditambahkan setelah admin memverifikasi dana diterima.",
            reply_markup=cancel_keyboard())
    elif action == "history":
        import sqlite3
        with db_connect() as conn:
            rows = conn.execute(
                "SELECT created_at,total_charge,success_count,failed_count,remaining_due FROM stage8_recap WHERE member_id=? ORDER BY id DESC LIMIT 10",
                (uid,),
            ).fetchall()
        lines = ["📋 RIWAYAT ORDER TERBARU"]
        if rows:
            for created, total, ok, bad, due in rows:
                lines.append(f"• {created} | {ok} sukses, {bad} gagal | Total Rp{int(total):,} | Sisa Rp{int(due):,}".replace(",", "."))
        else:
            lines.append("Belum ada riwayat order.")
        await q.message.edit_text("\n".join(lines), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 MENU UTAMA", callback_data="menu:home")]]))
    elif action == "topup_history":
        import sqlite3
        with db_connect() as conn:
            rows = conn.execute("SELECT created_at,amount,ref FROM finance_income WHERE member_id=? AND category='TOP UP MEMBER' ORDER BY id DESC LIMIT 10", (uid,)).fetchall()
        lines = ["🧾 RIWAYAT TOP UP TERBARU"]
        lines += [f"• {created} | Rp{int(amount):,} | {ref[-18:]}".replace(",", ".") for created, amount, ref in rows] if rows else ["Belum ada riwayat top up."]
        await q.message.edit_text("\n".join(lines), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 MENU UTAMA", callback_data="menu:home")]]))
    elif action == "profile":
        balance = get_balance(uid)
        username = f"@{q.from_user.username}" if q.from_user.username else "Tidak ada"
        await q.message.edit_text(f"👤 PROFIL MEMBER\nNama: {q.from_user.full_name}\nUsername: {username}\nTelegram ID: {uid}\nSaldo: Rp{balance:,}".replace(",", "."), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 MENU UTAMA", callback_data="menu:home")]]))
    elif action == "vip":
        vip_info = VIP_TEXT.replace(
            "Pilih provider untuk memulai order VIP.",
            "Untuk memulai order VIP, tekan tombol ORDER pada keyboard bawah lalu pilih PROMO VIP."
        )
        await q.message.edit_text(
            vip_info, parse_mode=ParseMode.HTML,
            reply_markup=member_panel_inline_keyboard(uid),
        )
    elif action == "contact":
        await q.message.edit_text(
            "👨‍💻 <b>HUBUNGI ADMIN BIOMETRIK DSE</b>\n\nTekan tombol di bawah untuk membuka chat admin.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("👨‍💻 BUKA CHAT ADMIN", url="https://t.me/botdsebio")],
                [InlineKeyboardButton("🔙 PANEL MEMBER", callback_data="menu:home")],
            ]),
        )
    elif action == "promo":
        special_raw = get_setting("special_promo_text", SPECIAL_PROMO_TEXT)
        current_special = html.escape(special_raw if special_raw else "Promo khusus belum diatur.")
        special_state = "AKTIF" if get_setting("special_promo_enabled", "1") == "1" else "NONAKTIF"
        vip_public_info = VIP_TEXT.replace(
            "Pilih provider untuk memulai order VIP.",
            "Untuk memakai promo VIP, tekan ORDER pada keyboard bawah lalu pilih PROMO VIP."
        )
        await q.message.edit_text(
            "📢 <b>INFO &amp; PROMO BIOMETRIK DSE</b>\n\n"
            + vip_public_info + "\n\n"
            + current_special
            + "\n\n⏰ Promo dasar: setiap 2 jam pada 08.00–22.00 WIB (tetap aktif)."
            + f"\n⚡ Promo khusus: {special_state}, jadwal 20 menit setelah setiap promo dasar.",
            parse_mode=ParseMode.HTML,
            reply_markup=member_panel_inline_keyboard(uid),
        )
    elif action == "home":
        await q.message.edit_text(
            "🤖 <b>PANEL MENU BIOMETRIK DSE</b>\n\nPilih layanan yang ingin Anda buka.",
            parse_mode=ParseMode.HTML,
            reply_markup=member_panel_inline_keyboard(uid),
        )


async def show_admin_workorders_panel(q) -> None:
    """Menu khusus konfirmasi dan pengerjaan; ORDER MASUK tetap hanya rekap baca-saja."""
    refresh_pending_orders_from_db()
    items = sorted(
        PENDING_STAGE8_ORDERS.items(),
        key=lambda item: str(item[1].get("submitted_at") or item[1].get("queue_started_at") or ""),
    )
    active = [
        (mid, rec) for mid, rec in items
        if rec.get("status", "WAITING_ADMIN") in (
            "AWAITING_ADMIN_CONFIRMATION", "WAITING_ADMIN", "ACCEPTED", "PROCESSING"
        )
    ]
    if not active:
        await q.message.edit_text(
            "⚙️ PENGERJAAN ORDER\n━━━━━━━━━━━━━━━━━━\n"
            "Belum ada order yang menunggu konfirmasi atau pengerjaan.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 MUAT ULANG", callback_data="admin:workorders")],
                [InlineKeyboardButton("📥 LIHAT ORDER MASUK", callback_data="admin:orders")],
                [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")],
            ]),
        )
        return
    await q.message.edit_text(
        "⚙️ PENGERJAAN ORDER\n━━━━━━━━━━━━━━━━━━\n"
        f"Order aktif: {len(active)}\n"
        "Konfirmasi admin akan memasukkan LIST ke antrean. ORDER MASUK tetap hanya untuk melihat rekap.",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(
                f"🧾 {str(rec.get('name','Member'))[:18]} · {int(rec.get('quantity') or len(rec.get('number_list', [])))} PCS · "
                + ("⏳ KONFIRMASI" if rec.get("status") == "AWAITING_ADMIN_CONFIRMATION"
                   else "⚙️ PROSES" if rec.get("status") in ("PROCESSING", "ACCEPTED") else "📥 ANTREAN"),
                callback_data=f"admin:workorder:{mid}",
            )]
            for mid, rec in active
        ] + [
            [InlineKeyboardButton("🔄 MUAT ULANG", callback_data="admin:workorders")],
            [InlineKeyboardButton("📥 LIHAT ORDER MASUK", callback_data="admin:orders")],
            [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")],
        ]),
    )


async def show_admin_workorder_detail(q, member_id: int) -> None:
    order = PENDING_STAGE8_ORDERS.get(int(member_id))
    if not order:
        await q.message.edit_text(
            "Order tidak tersedia atau sudah selesai.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔙 KEMBALI", callback_data="admin:workorders")]
            ]),
        )
        return
    status = str(order.get("status") or "WAITING_ADMIN")
    # Panel pengerjaan hanya untuk melihat status; semua tindakan order melalui notifikasi admin.
    buttons = [
        [InlineKeyboardButton("🔙 DAFTAR PENGERJAAN", callback_data="admin:workorders")],
    ]
    number_list = "\n".join(f"{phone} {iccid}" for phone, iccid in order.get("number_list", []))
    status_label = {
        "AWAITING_ADMIN_CONFIRMATION": "MENUNGGU KONFIRMASI PROSES ADMIN",
        "WAITING_ADMIN": "SUDAH MASUK ANTREAN — MENUNGGU MULAI PROSES",
        "ACCEPTED": "DISETUJUI ADMIN — SIAP DIPROSES",
        "PROCESSING": "SEDANG DIPROSES",
    }.get(status, status)
    summary = (
        "🧾 DETAIL PENGERJAAN ORDER\n━━━━━━━━━━━━━━━━━━\n"
        f"Member: {html.escape(str(order.get('name','Member')))}\n"
        f"ID: <code>{int(member_id)}</code>\n"
        f"Status: <b>{html.escape(status_label)}</b>\n"
        f"Jumlah: {int(order.get('quantity') or len(order.get('number_list', [])))} nomor\n"
        f"Total: {rupiah(int(order.get('total') or 0))}\n"
        f"Minimal DP 50%: {rupiah(int(order.get('minimum_dp') or ((int(order.get('total') or 0)+1)//2)))}\n"
        f"Saldo member: {rupiah(get_balance(int(member_id)))}\n"
        f"{admin_order_age_label(order)}\n\n"
        f"<pre>{html.escape(number_list[:3000])}</pre>"
    )
    await q.message.edit_text(summary, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(buttons))




async def receive_admin_group_notice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    message = update.effective_message
    if (not message or not update.effective_user or update.effective_user.id not in ADMIN_IDS
            or not context.user_data.get("admin_group_notice_waiting")):
        return False
    raw = (message.text or "").strip()
    if raw.lower() in {"/batal", "batal", "cancel"}:
        context.user_data.pop("admin_group_notice_waiting", None)
        context.user_data.pop("admin_group_notice_draft", None)
        await message.reply_text("❌ Pembuatan pemberitahuan dibatalkan.", reply_markup=admin_persistent_keyboard())
        return True
    if not raw:
        await message.reply_text("Pesan masih kosong. Ketik isi pemberitahuan atau /batal.")
        return True
    if len(raw) > 3500:
        await message.reply_text("Pesan terlalu panjang. Maksimal 3.500 karakter agar tampil rapi di Telegram.")
        return True
    context.user_data["admin_group_notice_draft"] = raw
    context.user_data.pop("admin_group_notice_waiting", None)
    preview = (
        "📢 <b>PEMBERITAHUAN BIOMETRIK DSE</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"
        f"{html.escape(raw)}\n\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "🤖 <b>BIOMETRIK DSE</b> · Informasi resmi grup"
    )
    await message.reply_text(
        "👀 <b>PRATINJAU PEMBERITAHUAN</b>\n\n" + preview
        + "\n\nKirim pemberitahuan ini ke grup?",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ KIRIM KE GRUP", callback_data="admin:notice_send")],
            [InlineKeyboardButton("✏️ TULIS ULANG", callback_data="admin:notice")],
            [InlineKeyboardButton("❌ BATAL", callback_data="admin:notice_cancel")],
        ]),
    )
    return True


async def ai_repair_audit_text() -> str:
    """Read-only runtime audit. Never writes to the production database."""
    import sqlite3, shutil
    checks = []
    try:
        with db_connect(timeout=5) as conn:
            result = conn.execute("PRAGMA quick_check").fetchone()
            checks.append(("SQLite quick_check", str(result[0]) if result else "tidak ada hasil", bool(result and str(result[0]).lower() == "ok")))
            tables = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            for table in ("member_balances", "stage8_recap", "dse_settings", "pending_workflows", "wallet_transactions"):
                checks.append((f"Tabel {table}", "tersedia" if table in tables else "TIDAK DITEMUKAN", table in tables))
    except Exception as exc:
        checks.append(("Koneksi database", f"GAGAL: {type(exc).__name__}: {str(exc)[:180]}", False))
    checks.append(("BOT_TOKEN", "terpasang" if BOT_TOKEN else "belum dipasang", bool(BOT_TOKEN)))
    checks.append(("OPENAI_API_KEY", "terpasang" if OPENAI_API_KEY else "belum dipasang", bool(OPENAI_API_KEY)))
    try:
        usage = shutil.disk_usage(str(DB_DIR))
        free_mb = usage.free // (1024 * 1024)
        checks.append(("Ruang disk volume", f"{free_mb} MB tersedia", free_mb >= 50))
    except Exception as exc:
        checks.append(("Ruang disk volume", f"tidak dapat dibaca ({type(exc).__name__})", False))
    lines = ["🛠️ <b>AUDIT INTERNAL BIOMETRIK DSE</b>", "━━━━━━━━━━━━━━━━━━"]
    for name, detail, ok in checks:
        lines.append(f"{'✅' if ok else '⚠️'} {html.escape(name)}: <b>{html.escape(detail)}</b>")
    failed = sum(1 for _, _, ok in checks if not ok)
    lines += ["━━━━━━━━━━━━━━━━━━", f"Temuan yang perlu diperiksa: <b>{failed}</b>",
              "Audit ini hanya membaca status runtime dan database; tidak mengubah saldo, order, atau data member."]
    return "\n".join(lines)


async def generate_ai_repair_diagnosis(problem: str) -> str:
    """Ask AI for a diagnosis only; no code execution, file writes, or production actions."""
    if not OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY belum dipasang pada Environment Variables Railway.")
    import urllib.request, urllib.error
    audit = await ai_repair_audit_text()
    payload = {
        "model": OPENAI_MODEL,
        "store": False,
        "max_output_tokens": 650,
        "instructions": (
            "Anda adalah asisten diagnosis teknis bot Telegram BIOMETRIK DSE. Berikan diagnosis dalam bahasa Indonesia, "
            "jelaskan kemungkinan penyebab, langkah pemeriksaan aman, dan tes yang disarankan. Jangan mengaku telah memperbaiki. "
            "Anda tidak memiliki akses ke server, GitHub, file, shell, database, Telegram, atau Railway. "
            "Jangan meminta token, password, API key, nomor telepon, LIST member, atau data pribadi. "
            "Jangan menyarankan menghapus/menginisialisasi database, mengubah saldo/order, atau mengubah aturan transaksi. "
            "Jika bukti tidak cukup, nyatakan perlu log tambahan. Format ringkas dengan judul dan daftar langkah."
        ),
        "input": f"Keluhan admin:\n{problem[:1800]}\n\nAudit runtime (hasil baca-saja):\n{audit}",
    }
    request = urllib.request.Request(
        "https://api.openai.com/v1/responses",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": f"Bearer {OPENAI_API_KEY}", "Content-Type": "application/json"},
        method="POST",
    )
    def _send():
        try:
            with urllib.request.urlopen(request, timeout=35) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"OpenAI API menolak permintaan (HTTP {exc.code}). Periksa API key dan tagihan API.") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError("Tidak dapat terhubung ke layanan AI.") from exc
    data = await asyncio.to_thread(_send)
    result = str(data.get("output_text") or "").strip()
    if not result:
        for item in data.get("output", []):
            if isinstance(item, dict) and item.get("type") == "message":
                for part in item.get("content", []):
                    if isinstance(part, dict) and part.get("type") == "output_text":
                        result += str(part.get("text") or "")
    result = result.strip()
    if not result:
        raise RuntimeError("AI tidak mengembalikan diagnosis. Silakan coba lagi.")
    return result[:3500]


async def receive_ai_repair_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    message = update.effective_message
    user = update.effective_user
    if not context.user_data.get("awaiting_ai_repair_prompt"):
        return False
    if not message or not user or user.id not in ADMIN_IDS or message.chat.type != "private":
        return False
    raw = (message.text or "").strip()
    if raw.lower() in {"/batal", "batal", "cancel"}:
        context.user_data.pop("awaiting_ai_repair_prompt", None)
        await message.reply_text("❌ Permintaan diagnosis dibatalkan. Tidak ada perubahan pada bot.")
        return True
    if len(raw) < 5:
        await message.reply_text("Jelaskan gejala minimal 5 karakter. Jangan kirim token, API key, password, atau data member.")
        return True
    context.user_data.pop("awaiting_ai_repair_prompt", None)
    await message.reply_text("🔎 AI sedang memeriksa keluhan dan status runtime. Mohon tunggu…")
    try:
        diagnosis = await generate_ai_repair_diagnosis(raw)
        log_admin_activity(user.id, "AI_REPAIR_DIAGNOSIS", None, f"chars={len(raw)}")
        await message.reply_text("🧠 <b>HASIL DIAGNOSIS AI</b>\n━━━━━━━━━━━━━━━━━━\n" + html.escape(diagnosis),
                                 parse_mode=ParseMode.HTML,
                                 reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🛠️ KEMBALI KE AI PERBAIKAN", callback_data="admin:repair")]]))
    except Exception as exc:
        logger.exception("AI repair diagnosis failed.")
        await message.reply_text(f"❌ Diagnosis gagal: {html.escape(str(exc)[:300])}", parse_mode=ParseMode.HTML,
                                 reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 KEMBALI", callback_data="admin:repair")]]))
    return True


async def admin_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.data:
        return
    if q.from_user.id not in ADMIN_IDS:
        await q.answer("Akses khusus admin.", show_alert=True)
        return
    if not q.message or q.message.chat.type != "private":
        await q.answer("Panel admin hanya tersedia di chat pribadi.", show_alert=True)
        return
    await q.answer()
    action = q.data.split(":", 1)[1]
    if action == "repair":
        context.user_data.pop("awaiting_ai_repair_prompt", None)
        await q.message.edit_text(
            "🛠️ <b>AI PERBAIKAN BOT BIOMETRIK DSE</b>\n━━━━━━━━━━━━━━━━━━\n"
            "AI membantu memeriksa gejala, membaca hasil audit internal, dan memberi langkah diagnosis.\n\n"
            "1. AUDIT BOT — pemeriksaan baca-saja database dan konfigurasi.\n"
            "2. DIAGNOSIS AI — tulis tombol/menu/error yang bermasalah.\n\n"
            "🔐 Batas keamanan: AI belum diberi akses mengubah kode, menjalankan perintah server, atau menyentuh transaksi. "
            "Perubahan kode nantinya harus diuji terpisah dan disetujui admin sebelum rilis produksi.\n\n"
            f"Status API AI: {'✅ TERPASANG' if OPENAI_API_KEY else '⚠️ BELUM TERPASANG'}",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔍 AUDIT BOT SEKARANG", callback_data="admin:repair_audit")],
                [InlineKeyboardButton("🧠 LAPORKAN KERUSAKAN KE AI", callback_data="admin:repair_describe")],
                [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")],
            ]),
        )
    elif action == "repair_audit":
        await q.message.reply_text(await ai_repair_audit_text(), parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 KEMBALI", callback_data="admin:repair")]]))
    elif action == "repair_describe":
        context.user_data["awaiting_ai_repair_prompt"] = True
        await q.message.reply_text(
            "🧠 <b>JELASKAN KERUSAKAN BOT</b>\n━━━━━━━━━━━━━━━━━━\n"
            "Contoh: tombol LANJUTKAN tidak merespons, bot berhenti setelah menerima LIST, atau muncul pesan error.\n\n"
            "Jangan kirim token, API key, password, nomor telepon, LIST member, atau data pribadi.\n"
            "Ketik /batal untuk membatalkan.", parse_mode=ParseMode.HTML)
    elif action == "ai_design":
        rows = []
        for slot, item in AI_COPY_SLOTS.items():
            rows.append([
                InlineKeyboardButton(f"✨ {item['label']}", callback_data=f"admin:ai_design_slot_{slot}"),
                InlineKeyboardButton("♻️ RESET", callback_data=f"admin:ai_design_reset_{slot}"),
            ])
        rows.append([InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")])
        await q.message.edit_text(
            "🤖 AI DESIGN MENU & TEKS\n━━━━━━━━━━━━━━━━━━\n"
            "AI hanya menyusun ulang tulisan pada area pilihan. Tombol, transaksi, saldo, order, "
            "verifikasi pembayaran, database, dan aturan bot tidak dapat diubah dari fitur ini.\n\n"
            "Alur: pilih area → tulis arahan gaya → tinjau hasil → tekan SIMPAN. "
            "Tidak ada perubahan sebelum admin menyetujuinya.\n\n"
            f"Model AI: {html.escape(OPENAI_MODEL)}\n"
            f"Status API: {'✅ API KEY TERPASANG' if OPENAI_API_KEY else '⚠️ API KEY BELUM DIPASANG'}",
            reply_markup=InlineKeyboardMarkup(rows),
        )
    elif action.startswith("ai_design_slot_"):
        slot = action.removeprefix("ai_design_slot_")
        if slot not in AI_COPY_SLOTS:
            await q.message.reply_text("Area teks tidak dikenal.")
            return
        context.user_data["ai_design_slot"] = slot
        context.user_data["awaiting_ai_design_prompt"] = True
        await q.message.reply_text(
            f"✨ AI DESIGN — {AI_COPY_SLOTS[slot]['label']}\n━━━━━━━━━━━━━━━━━━\n"
            f"Teks yang berlaku saat ini:\n\n{get_ai_copy_text(slot)}\n\n"
            "Kirim arahan gaya, misalnya: “buat lebih premium, rapi, mudah dibaca di layar HP, emoji secukupnya”.\n"
            "AI hanya membuat draf teks. Admin harus menekan SIMPAN setelah melihat pratinjau.\n\n"
            "Batas arahan 800 karakter. Ketik /batal untuk membatalkan."
        )
    elif action == "ai_design_save":
        draft = context.user_data.get("ai_design_draft")
        if not isinstance(draft, dict) or draft.get("slot") not in AI_COPY_SLOTS:
            await q.message.reply_text("Draf AI tidak ditemukan. Silakan buat draf baru.")
            return
        slot = draft["slot"]
        approved_text = str(draft.get("text") or "").strip()
        if not approved_text or len(approved_text) > 900:
            await q.message.reply_text("Draf tidak valid atau terlalu panjang. Silakan buat ulang.")
            return
        set_setting(f"ai_copy_{slot}", approved_text)
        log_admin_activity(q.from_user.id, "AI_UI_COPY_SAVED", None, f"slot={slot}; chars={len(approved_text)}")
        for key in ("ai_design_draft", "ai_design_slot", "awaiting_ai_design_prompt"):
            context.user_data.pop(key, None)
        await q.message.edit_text(
            f"✅ TEKS BERHASIL DISIMPAN\nArea: {AI_COPY_SLOTS[slot]['label']}\n"
            "Perubahan hanya berlaku pada teks tampilan area tersebut. Muat ulang menu untuk melihatnya.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🤖 KEMBALI KE AI DESIGN", callback_data="admin:ai_design")],
                [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")],
            ]),
        )
    elif action == "ai_design_retry":
        draft = context.user_data.get("ai_design_draft") or {}
        slot = draft.get("slot") or context.user_data.get("ai_design_slot")
        if slot not in AI_COPY_SLOTS:
            await q.message.reply_text("Pilih area teks terlebih dahulu.")
            return
        context.user_data["ai_design_slot"] = slot
        context.user_data["awaiting_ai_design_prompt"] = True
        await q.message.reply_text(f"Kirim arahan baru untuk {AI_COPY_SLOTS[slot]['label']}.\nKetik /batal untuk membatalkan.")
    elif action == "ai_design_cancel":
        for key in ("ai_design_draft", "ai_design_slot", "awaiting_ai_design_prompt"):
            context.user_data.pop(key, None)
        await q.message.edit_text(
            "❌ Draf AI dibatalkan. Tidak ada teks yang diubah.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🤖 KEMBALI KE AI DESIGN", callback_data="admin:ai_design")],
                [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")],
            ]),
        )
    elif action.startswith("ai_design_reset_"):
        slot = action.removeprefix("ai_design_reset_")
        if slot not in AI_COPY_SLOTS:
            await q.message.reply_text("Area teks tidak dikenal.")
            return
        set_setting(f"ai_copy_{slot}", "")
        log_admin_activity(q.from_user.id, "AI_UI_COPY_RESET", None, f"slot={slot}")
        await q.message.edit_text(
            f"♻️ Teks {AI_COPY_SLOTS[slot]['label']} dikembalikan ke teks bawaan. "
            "Tidak ada data transaksi atau saldo yang disentuh.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🤖 KEMBALI KE AI DESIGN", callback_data="admin:ai_design")],
                [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")],
            ]),
        )
    elif action == "notice":
        context.user_data.pop("admin_group_notice_draft", None)
        context.user_data["admin_group_notice_waiting"] = True
        await q.message.reply_text(
            "📢 <b>BUAT PEMBERITAHUAN GRUP</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Ketik isi pesan yang ingin diumumkan ke grup.\n"
            "Pesan akan dibungkus dengan desain BIOMETRIK DSE yang rapi.\n\n"
            "Batas 3.500 karakter. Ketik /batal untuk membatalkan.",
            parse_mode=ParseMode.HTML,
        )
    elif action == "notice_send":
        draft = context.user_data.get("admin_group_notice_draft")
        if not draft:
            await q.message.reply_text("Draft tidak ditemukan. Silakan buat pemberitahuan baru.", reply_markup=admin_main_keyboard())
            return
        if not PROMO_GROUP_ID:
            await q.message.reply_text("⚠️ ID grup belum dikonfigurasi. Pemberitahuan tidak dikirim.")
            return
        notice = (
            "📢 <b>PEMBERITAHUAN BIOMETRIK DSE</b>\n"
            "━━━━━━━━━━━━━━━━━━\n\n"
            f"{html.escape(str(draft))}\n\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "🤖 <b>BIOMETRIK DSE</b> · Informasi resmi grup"
        )
        try:
            sent = await context.bot.send_message(
                chat_id=int(PROMO_GROUP_ID), text=notice, parse_mode=ParseMode.HTML,
                disable_web_page_preview=True,
            )
        except Exception:
            logger.exception("Gagal mengirim pemberitahuan admin ke grup.")
            await q.message.reply_text("❌ Pemberitahuan gagal dikirim. Periksa izin bot di grup lalu coba lagi.")
            return
        context.user_data.pop("admin_group_notice_draft", None)
        log_admin_activity(q.from_user.id, "GROUP_NOTICE_SENT", None, f"message_id={sent.message_id}; chars={len(draft)}")
        await q.message.reply_text(
            f"✅ <b>PEMBERITAHUAN TERKIRIM</b>\nPesan berhasil dipublikasikan ke grup BIOMETRIK DSE.\nID pesan: <code>{sent.message_id}</code>",
            parse_mode=ParseMode.HTML, reply_markup=admin_main_keyboard(),
        )
    elif action == "notice_cancel":
        context.user_data.pop("admin_group_notice_waiting", None)
        context.user_data.pop("admin_group_notice_draft", None)
        await q.message.reply_text("❌ Pemberitahuan dibatalkan.", reply_markup=admin_main_keyboard())
    elif action in ("group_member", "group_provider", "group_order"):
        group_key = action.replace("group_", "", 1)
        group_description = None
        if group_key == "order":
            refresh_pending_orders_from_db()
            waiting_confirm = sum(1 for rec in PENDING_STAGE8_ORDERS.values() if str(rec.get("status") or "").upper() == "AWAITING_ADMIN_CONFIRMATION")
            active_orders = sum(1 for rec in PENDING_STAGE8_ORDERS.values() if str(rec.get("status") or "").upper() in ("WAITING_ADMIN", "ACCEPTED", "PROCESSING"))
            pending_payments = len(PENDING_STAGE6)
            group_description = (
                "📥 Order menunggu konfirmasi proses: "
                f"<b>{waiting_confirm}</b>\n"
                "⚙️ Order dalam antrean/pengerjaan: "
                f"<b>{active_orders}</b>\n"
                "💳 Bukti pembayaran menunggu verifikasi: "
                f"<b>{pending_payments}</b>\n\n"
                "Tindakan KONFIRMASI / TOLAK order dan INPUT NOMINAL / SETUJUI / TOLAK pembayaran "
                "tetap dilakukan dari kartu notifikasi pribadi admin yang dikirim bot."
            )
        group_titles = {
            "member": ("👥 PANEL MEMBER & KEUANGAN", "Data member, saldo, hadiah, laporan, riwayat, dan aktivitas admin."),
            "provider": ("⚙️ PANEL PROVIDER & PROMO", "Pengaturan harga, status layanan, mode darurat, dan promo provider."),
            "order": ("📋 PANEL ORDER & PEMBAYARAN", "Pantau order, rekap hasil, tagihan, pembayaran, dan pembersihan order aktif."),
        }
        title, description = group_titles[group_key]
        if group_description is not None:
            description = group_description
        await q.message.edit_text(
            f"<b>{title}</b>\n━━━━━━━━━━━━━━━━━━\n{description}\n\nPilih menu yang ingin dibuka:",
            parse_mode=ParseMode.HTML,
            reply_markup=admin_group_panel_keyboard(group_key),
        )
    elif action == "orders":
        await show_admin_orders_panel(q)
    elif action == "success_recap":
        rows = sorted(PENDING_STAGE8_ORDERS.items(), key=lambda item: str(item[1].get("queued_at") or ""), reverse=True)
        buttons = []
        lines = ["📋 REKAP SUKSES BIOMETRIK DSE", "━━━━━━━━━━━━━━━━━━",
                 "Pilih order untuk memasukkan hasil per nomor. Tambahkan ✅ pada nomor sukses; nomor tanpa ✅ dihitung gagal.", ""]
        for mid, order in rows[:20]:
            name = html.escape(str(order.get("name") or "Member"))
            qty = len(order.get("number_list", []))
            status = str(order.get("status") or "PROCESSING")
            lines.append(f"👤 {name} · ID {int(mid)} · {qty} nomor · {html.escape(status)}")
            buttons.append([InlineKeyboardButton(f"📝 BUAT REKAP — {name[:24]} ({qty})", callback_data=f"stage8:inputall:{int(mid)}")])
        if not rows:
            lines.append("Tidak ada order yang menunggu rekap hasil saat ini.")
        buttons.extend([
            [InlineKeyboardButton("💳 TAGIHAN & PELUNASAN MEMBER", callback_data="stage8:dues:0")],
            [InlineKeyboardButton("🔄 MUAT ULANG REKAP", callback_data="admin:success_recap")],
            [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")],
        ])
        await q.message.edit_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(buttons))
    elif action == "clear_orders":
        import sqlite3, json
        with db_connect() as conn:
            rows = conn.execute(
                "SELECT user_id,payload FROM pending_workflows WHERE kind='order'"
            ).fetchall()
        removable = 0
        processing = 0
        for _uid, payload in rows:
            try:
                status = str(json.loads(payload).get("status") or "WAITING_ADMIN").upper()
            except Exception:
                status = "WAITING_ADMIN"
            if status == "PROCESSING":
                processing += 1
            else:
                removable += 1
        await q.message.edit_text(
            "🧹 <b>BERSIHKAN ORDER AKTIF</b>\\n"
            "━━━━━━━━━━━━━━━━━━\\n"
            f"📥 Order tertunda/antrean yang akan dibersihkan: <b>{removable}</b>\\n"
            f"⚙️ Order yang sedang diproses dan akan dipertahankan: <b>{processing}</b>\\n\\n"
            "Order tertunda akan dibatalkan dan dikeluarkan dari antrean. "
            "Riwayat rekap selesai, saldo member, bukti/verifikasi pembayaran, dan catatan keuangan tidak dihapus.\\n\\n"
            "Lanjutkan pembersihan?",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ YA, BERSIHKAN ORDER AKTIF", callback_data="admin:clear_orders_confirm")],
                [InlineKeyboardButton("❌ BATAL", callback_data="admin:home")],
            ]),
        )
    elif action == "clear_orders_confirm":
        removed, preserved = clear_active_orders(q.from_user.id)
        await q.message.edit_text(
            "🧹 <b>PEMBERSIHAN ORDER SELESAI</b>\\n"
            "━━━━━━━━━━━━━━━━━━\\n"
            f"✅ Order tertunda dibersihkan: <b>{removed}</b>\\n"
            f"⚙️ Order yang sedang diproses dipertahankan: <b>{preserved}</b>\\n\\n"
            "Riwayat transaksi, saldo member, bukti pembayaran, dan rekap selesai tetap aman.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")],
            ]),
        )
    elif action == "workorders":
        await show_admin_workorders_panel(q)
    elif action.startswith("workorder:"):
        try:
            await show_admin_workorder_detail(q, int(action.split(":", 1)[1]))
        except (ValueError, IndexError):
            await q.message.reply_text("ID order tidak valid.")
    elif action == "member_search":
        context.user_data["admin_member_search_waiting"] = True
        await q.message.reply_text("🔎 <b>CARI MEMBER</b>\nKirim ID Telegram, username (dengan/tanpa @), atau nama member.\nKetik /batal untuk membatalkan.", parse_mode=ParseMode.HTML)
    elif action == "activity":
        import sqlite3
        with db_connect() as conn:
            rows = conn.execute("SELECT admin_id,action,target_member_id,detail,created_at FROM admin_activity_log ORDER BY id DESC LIMIT 30").fetchall()
        lines = ["🛡 <b>LOG AKTIVITAS ADMIN</b>", "━━━━━━━━━━━━━━━━━━"]
        if not rows:
            lines.append("Belum ada aktivitas admin yang tercatat.")
        for aid, act, target, detail, created in rows:
            lines.append(f"\n🕒 {html.escape(str(created))}\nAdmin: <code>{aid}</code> · {html.escape(str(act))}\nMember: <code>{target or '-'}</code>\n{html.escape(str(detail or '-'))}")
        await q.message.edit_text("\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔄 MUAT ULANG", callback_data="admin:activity")],[InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")]]))
    elif action == "payments":
        # Panel status saja; persetujuan tetap dilakukan dari kartu notifikasi foto bukti.
        pending_items = sorted(
            PENDING_STAGE6.items(),
            key=lambda item: str(item[1].get("received_at") or ""),
            reverse=True,
        )
        lines = [
            "💳 <b>PEMBAYARAN MENUNGGU VERIFIKASI</b>",
            "━━━━━━━━━━━━━━━━━━",
            f"⏳ Bukti menunggu pemeriksaan: <b>{len(pending_items)}</b>",
            "",
        ]
        for mid, payment in pending_items[:20]:
            kind = str(payment.get("kind") or "order")
            kind_label = (
                "TOP UP SALDO" if kind == "standalone_topup"
                else "PELUNASAN TAGIHAN" if kind == "dues_repayment"
                else "DP ORDER"
            )
            lines.append(
                f"👤 {html.escape(str(payment.get('name') or 'Member'))} · ID <code>{int(mid)}</code>\\n"
                f"Jenis: <b>{kind_label}</b> · Diterima: {html.escape(str(payment.get('received_at') or '-'))}\\n"
                f"Nominal acuan: <b>{rupiah(int(payment.get('minimum_due') or payment.get('requested_amount') or 0))}</b>"
            )
            lines.append("— — —")
        if not pending_items:
            lines.append("✅ Tidak ada bukti pembayaran yang menunggu verifikasi.")
        lines += [
            "",
            "📩 Foto bukti dan tombol INPUT NOMINAL / SETUJUI / TOLAK dikirim sebagai notifikasi pribadi admin.",
            "Buka kartu notifikasi terbaru untuk melakukan verifikasi. Panel ini hanya menampilkan status.",
        ]
        await q.message.edit_text(
            "\\n".join(lines),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🔄 MUAT ULANG STATUS", callback_data="admin:payments")],
                [InlineKeyboardButton("📜 RIWAYAT VERIFIKASI", callback_data="stage6:history")],
                [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")],
            ]),
        )
    elif action == "members":
        import sqlite3
        with db_connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM member_balances").fetchone()[0]
            rows = conn.execute("SELECT user_id,balance FROM member_balances ORDER BY balance DESC LIMIT 15").fetchall()
        text = f"👥 DATA MEMBER\nJumlah akun bersaldo: {count}\n\n" + ("\n".join(f"• {mid}: Rp{int(bal):,}".replace(",", ".") for mid, bal in rows) or "Belum ada data saldo.")
        await q.message.edit_text(text, reply_markup=admin_main_keyboard())
    elif action == "balance":
        import sqlite3
        with db_connect() as conn:
            total_balance = conn.execute("SELECT COALESCE(SUM(balance),0) FROM member_balances").fetchone()[0]
            member_count = conn.execute("SELECT COUNT(*) FROM member_balances").fetchone()[0]
            total_due = conn.execute("SELECT COALESCE(SUM(remaining_due),0) FROM stage8_recap WHERE is_paid=0 AND remaining_due>0").fetchone()[0]
            total_topup = conn.execute("SELECT COALESCE(SUM(amount),0) FROM finance_income WHERE category='TOP UP MEMBER'").fetchone()[0]
            total_usage = conn.execute("SELECT COALESCE(SUM(total_charge),0) FROM stage8_recap").fetchone()[0]
            ledger_rows = conn.execute("SELECT created_at,user_id,kind,amount,balance_before,balance_after,note FROM wallet_transactions ORDER BY id DESC LIMIT 15").fetchall()
            rows = conn.execute(
                "SELECT b.user_id,b.balance,COALESCE((SELECT SUM(r.remaining_due) FROM stage8_recap r WHERE r.member_id=b.user_id AND r.is_paid=0),0) "
                "FROM member_balances b ORDER BY b.balance DESC LIMIT 20"
            ).fetchall()
        lines = [
            "💰 SALDO MEMBER — RINGKASAN KEUANGAN", "",
            f"Jumlah member tercatat: {int(member_count)}",
            f"Total saldo tersedia: Rp{int(total_balance):,}".replace(",", "."),
            f"Total top up terverifikasi: Rp{int(total_topup):,}".replace(",", "."),
            f"Total pemakaian order: Rp{int(total_usage):,}".replace(",", "."),
            f"Total tagihan belum lunas: Rp{int(total_due):,}".replace(",", "."), "",
            "20 MEMBER DENGAN SALDO TERTINGGI:"
        ]
        lines.extend(
            f"• ID {int(mid)} | Saldo Rp{int(bal):,} | Tagihan Rp{int(due):,}".replace(",", ".")
            for mid, bal, due in rows
        )
        if not rows:
            lines.append("Belum ada data saldo member.")
        lines += ["", "15 TRANSAKSI SALDO TERBARU:"]
        if ledger_rows:
            lines.extend(
                f"• {created} | ID {mid} | {kind} Rp{int(amount):,} | sebelum Rp{int(before):,} → sesudah Rp{int(after):,} | {note}".replace(",", ".")
                for created,mid,kind,amount,before,after,note in ledger_rows
            )
        else:
            lines.append("Belum ada transaksi saldo tercatat.")
        lines += ["", "Riwayat perubahan saldo disimpan permanen di database SQLite."]
        await q.message.edit_text("\n".join(lines), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✏️ UBAH SALDO MEMBER", callback_data="adminwallet:start")],[InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")]]))
    elif action == "finance":
        total, count, rows = finance_report("all")
        await q.message.edit_text(
            f"📊 LAPORAN KEUANGAN\nTotal tercatat: Rp{total:,}\nJumlah transaksi: {count}".replace(",", "."),
            reply_markup=admin_main_keyboard(),
        )
    elif action == "history":
        await q.message.edit_text(
            transaction_history_text("all"),
            parse_mode=ParseMode.HTML,
            reply_markup=transaction_history_keyboard("all"),
        )
    elif action == "prices":
        await q.message.edit_text(
            provider_prices_panel_text(),
            parse_mode=ParseMode.HTML,
            reply_markup=provider_prices_panel_keyboard(),
        )
    elif action == "providers":
        await q.message.edit_text(
            provider_status_panel_text(),
            parse_mode=ParseMode.HTML,
            reply_markup=provider_status_panel_keyboard(),
        )
    elif action == "emergency":
        await q.message.edit_text(
            emergency_panel_text(),
            parse_mode=ParseMode.HTML,
            reply_markup=emergency_panel_keyboard(),
        )
    elif action == "home":
        await q.message.edit_text("⚙️ PANEL ADMIN", reply_markup=admin_main_keyboard())
    elif action == "rewards":
        await q.message.edit_text(
            admin_reward_panel_text(),
            parse_mode=ParseMode.HTML,
            reply_markup=admin_reward_panel_keyboard(),
        )
    elif action == "promos":
        await q.message.edit_text(
            "🎁 <b>KELOLA PROMO BIOMETRIK DSE</b>\n\n"
            "Pilih jenis promo yang ingin dikelola. Semua tombol pengelolaan hanya tersedia di chat pribadi admin.\n\n"
            "🎯 <b>PROMO PROVIDER</b> — atur provider, harga, minimal PCS, dan periode aktif. Hanya provider yang sedang aktif yang muncul di PANEL PROMO grup.\n\n"
            "⚡ <b>PROMO KHUSUS</b> — poster foto + caption yang tampil selama promo provider masih aktif.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🎯 PROMO PROVIDER", callback_data="adminpromo:list")],
                [InlineKeyboardButton("⚡ PROMO KHUSUS TERJADWAL", callback_data="admin:promo_special")],
                [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")],
            ]),
        )
    elif action in ("promo_special", "promo_toggle", "promo_delete"):
        if action == "promo_toggle":
            enabled_now = get_setting("special_promo_enabled", "0") == "1"
            has_photo = bool(get_setting("special_promo_photo_file_id", ""))
            if not enabled_now and not has_photo:
                await q.answer("Buat promo dengan foto dan caption terlebih dahulu.", show_alert=True)
                return
            set_setting("special_promo_enabled", "0" if enabled_now else "1")
        elif action == "promo_delete":
            set_setting("special_promo_enabled", "0")
            set_setting("special_promo_text", "")
            set_setting("special_promo_photo_file_id", "")
        current_special = get_setting("special_promo_text", "")
        has_photo = bool(get_setting("special_promo_photo_file_id", ""))
        special_enabled = get_setting("special_promo_enabled", "0") == "1"
        toggle_label = "⏸ NONAKTIFKAN PROMO KHUSUS" if special_enabled else "▶️ AKTIFKAN PROMO KHUSUS"
        state_label = "AKTIF" if special_enabled else "NONAKTIF"
        await q.message.edit_text(
            "⚡ <b>PENGELOLA PROMO KHUSUS</b>\n\n"
            "🟢 <b>PROMO DASAR — PERMANEN</b>\n"
            "Berjalan setiap 2 jam: 08.00, 10.00, 12.00, 14.00, 16.00, 18.00, 20.00, 22.00 WIB.\n"
            "Promo dasar tidak terpengaruh oleh pengaturan promo khusus.\n\n"
            f"⚡ <b>PROMO KHUSUS — {state_label}</b>\n"
            f"Poster: {'✅ Tersimpan' if has_photo else '❌ Belum ada'}\n"
            f"Caption: {html.escape(current_special)[:900] if current_special else 'Belum ada caption.'}\n\n"
            "Promo khusus hanya tampil selama ada promo provider yang masih aktif. "
            "Poster dan caption bergantian dengan GIF grup setiap 1 menit. "
            "Poster promo khusus dihapus otomatis setelah 1 menit; promo dasar tetap mengikuti jadwalnya.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("➕ BUAT PROMO KHUSUS (FOTO)", callback_data="admin:special_create")],
                [InlineKeyboardButton("✏️ EDIT PROMO KHUSUS (FOTO)", callback_data="admin:special_edit")],
                [InlineKeyboardButton(toggle_label, callback_data="admin:promo_toggle")],
                [InlineKeyboardButton("🗑 HAPUS PROMO KHUSUS", callback_data="admin:promo_delete")],
                [InlineKeyboardButton("⬅️ KELOLA PROMO", callback_data="admin:promos")],
            ]),
        )
    elif action in ("special_create", "special_edit"):
        context.user_data["awaiting_special_promo_photo"] = True
        context.user_data["special_promo_input_mode"] = "create" if action == "special_create" else "edit"
        title = "BUAT PROMO KHUSUS" if action == "special_create" else "EDIT PROMO KHUSUS"
        await q.message.reply_text(
            f"🎁 <b>{title}</b>\n\n"
            "Kirim <b>FOTO/POSTER</b> promo beserta caption dalam satu pesan.\n"
            "Caption wajib diisi dan maksimal 900 karakter.\n\n"
            "Bot akan menyimpan foto dan caption sebagai satu konten, lalu menampilkannya di grup. "
            "Promo khusus hanya berjalan saat periode promo provider aktif.\n\n"
            "Ketik /batal untuk membatalkan.",
            parse_mode=ParseMode.HTML,
            reply_markup=cancel_keyboard(),
        )


async def admin_reward_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.data or not q.message:
        return
    if q.from_user.id not in ADMIN_IDS or q.message.chat.type != "private":
        await q.answer("Pengelolaan hadiah hanya tersedia untuk admin di chat pribadi.", show_alert=True)
        return
    await q.answer()
    parts = q.data.split(":")
    action = parts[1] if len(parts) > 1 else "list"
    import sqlite3

    if action == "list":
        await q.message.edit_text(
            admin_reward_panel_text(), parse_mode=ParseMode.HTML,
            reply_markup=admin_reward_panel_keyboard(),
        )
        return

    if action in {"add", "edit"}:
        draft = {"mode": action}
        if action == "edit":
            if len(parts) < 3:
                await q.answer("Tingkatan hadiah tidak ditemukan.", show_alert=True)
                return
            tier_key = parts[2]
            with db_connect() as conn:
                row = conn.execute(
                    "SELECT label,target_success,free_pcs FROM member_reward_tiers WHERE tier_key=?",
                    (tier_key,),
                ).fetchone()
            if not row:
                await q.answer("Tingkatan hadiah sudah tidak tersedia.", show_alert=True)
                return
            draft.update({"tier_key":tier_key,"label":str(row[0]),"target":int(row[1]),"free_pcs":int(row[2])})
            prompt = (
                "✏️ <b>EDIT TINGKATAN HADIAH</b>\n\n"
                f"Data saat ini: <b>{html.escape(str(row[0]))}</b> · target {int(row[1])} PCS · bonus {int(row[2])} PCS\n\n"
            )
        else:
            prompt = "➕ <b>TAMBAH TINGKATAN HADIAH</b>\n\n"
        context.user_data["member_reward_draft"] = draft
        await q.message.reply_text(
            prompt
            + "Kirim dalam satu pesan dengan format:\n"
            "<code>NAMA HADIAH | TARGET PCS SUKSES | BONUS PCS GRATIS</code>\n\n"
            "Contoh: <code>🥇 BONUS 5 PCS | 50 | 5</code>\n"
            "Target dan bonus harus berupa angka positif.\n"
            "Ketik /batal untuk membatalkan.",
            parse_mode=ParseMode.HTML,
            reply_markup=cancel_keyboard(),
        )
        return

    if action == "toggle":
        if len(parts) < 3:
            await q.answer("Tingkatan hadiah tidak ditemukan.", show_alert=True)
            return
        tier_key = parts[2]
        with db_connect() as conn:
            row = conn.execute(
                "SELECT is_active FROM member_reward_tiers WHERE tier_key=?",
                (tier_key,),
            ).fetchone()
            if not row:
                await q.answer("Tingkatan hadiah tidak ditemukan.", show_alert=True)
                return
            new_state = 0 if int(row[0]) else 1
            if new_state:
                baseline = int(conn.execute("SELECT COALESCE(MAX(id),0) FROM stage8_recap").fetchone()[0] or 0)
                conn.execute(
                    "UPDATE member_reward_tiers SET is_active=1,effective_after_recap_id=?,updated_at=CURRENT_TIMESTAMP WHERE tier_key=?",
                    (baseline,tier_key),
                )
            else:
                conn.execute(
                    "UPDATE member_reward_tiers SET is_active=0,updated_at=CURRENT_TIMESTAMP WHERE tier_key=?",
                    (tier_key,),
                )
        
        await q.message.edit_text(
            ("⏸ Hadiah dinonaktifkan." if not new_state else "▶️ Hadiah diaktifkan.")
            + "\n\n" + admin_reward_panel_text(),
            parse_mode=ParseMode.HTML,
            reply_markup=admin_reward_panel_keyboard(),
        )
        return

    if action == "delete":
        if len(parts) < 3:
            await q.answer("Tingkatan hadiah tidak ditemukan.", show_alert=True)
            return
        tier_key = parts[2]
        with db_connect() as conn:
            row = conn.execute(
                "SELECT label,target_success,free_pcs FROM member_reward_tiers WHERE tier_key=?",
                (tier_key,),
            ).fetchone()
        if not row:
            await q.answer("Tingkatan hadiah tidak ditemukan.", show_alert=True)
            return
        await q.message.edit_text(
            "🗑 <b>HAPUS TINGKATAN HADIAH?</b>\n\n"
            f"{html.escape(str(row[0]))}\nTarget: {int(row[1])} PCS sukses · Bonus: {int(row[2])} PCS gratis\n\n"
            "Bonus yang sudah diberikan kepada member tidak akan ditarik kembali.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ YA, HAPUS", callback_data=f"adminreward:deleteyes:{tier_key}")],
                [InlineKeyboardButton("❌ BATAL", callback_data="adminreward:list")],
            ]),
        )
        return

    if action == "deleteyes":
        if len(parts) < 3:
            await q.answer("Tingkatan hadiah tidak ditemukan.", show_alert=True)
            return
        tier_key = parts[2]
        with db_connect() as conn:
            cur = conn.execute("DELETE FROM member_reward_tiers WHERE tier_key=?", (tier_key,))
        
        await q.message.edit_text(
            "✅ Tingkatan hadiah dihapus dari daftar aktif. Riwayat pemberian dan kuota gratis member tetap dipertahankan.\n\n"
            + admin_reward_panel_text(),
            parse_mode=ParseMode.HTML,
            reply_markup=admin_reward_panel_keyboard(),
        )
        return


async def receive_member_reward_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    message = update.effective_message
    user = update.effective_user
    draft = context.user_data.get("member_reward_draft")
    if not draft:
        return False
    if not message or not user or user.id not in ADMIN_IDS or not message.chat or message.chat.type != "private":
        return False
    raw = (message.text or "").strip()
    if raw.lower() in {"/batal", "batal", "cancel"}:
        context.user_data.pop("member_reward_draft", None)
        await message.reply_text("Pengaturan hadiah dibatalkan.")
        return True
    parts = [part.strip() for part in raw.split("|")]
    if len(parts) != 3:
        await message.reply_text(
            "Format belum tepat. Gunakan: NAMA HADIAH | TARGET PCS SUKSES | BONUS PCS GRATIS\n"
            "Contoh: 🥇 BONUS 5 PCS | 50 | 5, atau /batal."
        )
        return True
    label, target_raw, bonus_raw = parts
    if not label or len(label) > 40 or not target_raw.isdigit() or not bonus_raw.isdigit():
        await message.reply_text("Data tidak valid. Nama maksimal 40 karakter; target dan bonus harus berupa angka positif.")
        return True
    target, bonus = int(target_raw), int(bonus_raw)
    if not (1 <= target <= 1_000_000 and 1 <= bonus <= 100_000):
        await message.reply_text("Batas target 1–1.000.000 PCS dan bonus 1–100.000 PCS.")
        return True

    import sqlite3
    mode = draft.get("mode")
    tier_key = str(draft.get("tier_key") or "")
    with db_connect() as conn:
        duplicate = conn.execute(
            "SELECT tier_key FROM member_reward_tiers WHERE target_success=? AND tier_key<>?",
            (target, tier_key if mode == "edit" else ""),
        ).fetchone()
        if duplicate:
            await message.reply_text("Target tersebut sudah dipakai tingkatan hadiah lain. Gunakan target PCS yang berbeda.")
            return True
        if mode == "edit":
            baseline = int(conn.execute("SELECT COALESCE(MAX(id),0) FROM stage8_recap").fetchone()[0] or 0)
            cur = conn.execute(
                "UPDATE member_reward_tiers SET label=?,target_success=?,free_pcs=?,effective_after_recap_id=?,updated_at=CURRENT_TIMESTAMP WHERE tier_key=?",
                (label,target,bonus,baseline,tier_key),
            )
            if cur.rowcount == 0:
                await message.reply_text("Tingkatan hadiah tidak ditemukan. Buka ulang panel hadiah.")
                context.user_data.pop("member_reward_draft", None)
                return True
        else:
            tier_key = "tier_" + uuid.uuid4().hex[:12]
            baseline = int(conn.execute("SELECT COALESCE(MAX(id),0) FROM stage8_recap").fetchone()[0] or 0)
            conn.execute(
                "INSERT INTO member_reward_tiers(tier_key,label,target_success,free_pcs,is_active,effective_after_recap_id) VALUES(?,?,?,?,1,?)",
                (tier_key,label,target,bonus,baseline),
            )
    context.user_data.pop("member_reward_draft", None)
    
    await message.reply_text(
        "✅ <b>TINGKATAN HADIAH BERHASIL DISIMPAN</b>\n\n"
        f"{html.escape(label)}\nTarget: <b>{target} PCS sukses</b>\nBonus: <b>{bonus} PCS gratis</b>\n\n"
        "Bonus yang sudah pernah masuk ke member tetap aman.",
        parse_mode=ParseMode.HTML,
        reply_markup=admin_reward_panel_keyboard(),
    )
    return True


async def admin_provider_promo_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.data:
        return
    if q.from_user.id not in ADMIN_IDS:
        await q.answer("Khusus admin.", show_alert=True)
        return
    if not q.message or q.message.chat.type != "private":
        await q.answer("Pengelolaan promo hanya tersedia di chat pribadi admin.", show_alert=True)
        return
    await q.answer()
    parts = q.data.split(":")
    action = parts[1]

    if action == "list":
        promos = list_provider_promos()
        rows = [[InlineKeyboardButton(
            f"#{p['id']} · {PROVIDERS.get(p['provider_key'], (p['provider_key'],))[0]} · {provider_promo_state_label(p)}",
            callback_data=f"adminpromo:open:{int(p['id'])}"
        )] for p in promos]
        rows.append([InlineKeyboardButton("➕ BUAT PROMO BARU", callback_data="adminpromo:create")])
        rows.append([InlineKeyboardButton("⬅️ KELOLA PROMO", callback_data="admin:promos")])
        await q.message.edit_text(
            "🎁 <b>PROMO PROVIDER — KHUSUS ADMIN</b>\n\n"
            + provider_promo_admin_list_text(promos)
            + "\n\nPilih promo untuk mengedit, mengaktifkan, menonaktifkan, atau menghapus.",
            parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows)
        )
        return

    if action == "create":
        context.user_data["provider_promo_draft"] = {"mode":"create","step":"provider"}
        rows = [[InlineKeyboardButton(label, callback_data=f"adminpromo:newprovider:{key}")]
                for key,(label,_price) in PROVIDERS.items()]
        rows.append([InlineKeyboardButton("❌ BATAL", callback_data="adminpromo:cancel")])
        await q.message.edit_text(
            "➕ <b>BUAT PROMO PROVIDER</b>\n\nPilih provider yang akan diberi promo:",
            parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows)
        )
        return

    if action == "newprovider":
        key = parts[2] if len(parts) > 2 else ""
        draft = context.user_data.get("provider_promo_draft")
        if not draft or draft.get("mode") != "create" or key not in PROVIDERS:
            await q.answer("Sesi pembuatan promo tidak ditemukan.", show_alert=True)
            return
        draft.update({"provider_key":key,"step":"price"})
        await q.message.reply_text(
            f"Provider: <b>{html.escape(PROVIDERS[key][0])}</b>\n\n"
            "Kirim harga promo per PCS dalam angka rupiah.\nContoh: <code>3500</code>",
            parse_mode=ParseMode.HTML, reply_markup=cancel_keyboard()
        )
        return

    if action == "open":
        promo = get_provider_promo(int(parts[2]))
        if not promo:
            await q.message.edit_text("Promo tidak ditemukan.", reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ DAFTAR PROMO", callback_data="adminpromo:list")]]))
            return
        await q.message.edit_text(
            provider_promo_detail_text(promo), parse_mode=ParseMode.HTML,
            reply_markup=provider_promo_detail_keyboard(promo)
        )
        return

    if action == "edit":
        promo_id = int(parts[2])
        field = parts[3]
        promo = get_provider_promo(promo_id)
        if not promo:
            await q.answer("Promo tidak ditemukan.", show_alert=True)
            return
        if field == "provider":
            rows = [[InlineKeyboardButton(label, callback_data=f"adminpromo:setprovider:{promo_id}:{key}")]
                    for key,(label,_price) in PROVIDERS.items()]
            rows.append([InlineKeyboardButton("⬅️ KEMBALI", callback_data=f"adminpromo:open:{promo_id}")])
            await q.message.edit_text("Pilih provider baru untuk promo ini:", reply_markup=InlineKeyboardMarkup(rows))
            return
        prompts = {
            "price":("harga promo", "angka rupiah, contoh 3500"),
            "min_qty":("minimal PCS", "jumlah PCS, contoh 50"),
            "starts_at":("waktu mulai", "DD-MM-YYYY HH:MM, contoh 21-12-2026 08:00 WIB"),
            "ends_at":("waktu berakhir", "DD-MM-YYYY HH:MM, contoh 25-12-2026 23:00 WIB"),
        }
        if field not in prompts:
            await q.answer("Kolom tidak dikenal.", show_alert=True)
            return
        context.user_data["provider_promo_draft"] = {"mode":"edit","promo_id":promo_id,"field":field,"step":"value"}
        title, fmt = prompts[field]
        await q.message.reply_text(
            f"Kirim {title} yang baru ({fmt}).\nKetik /batal untuk membatalkan.",
            reply_markup=cancel_keyboard()
        )
        return

    if action == "setprovider":
        promo_id, key = int(parts[2]), parts[3]
        if key not in PROVIDERS:
            await q.answer("Provider tidak dikenal.", show_alert=True)
            return
        try:
            update_provider_promo_field(promo_id, "provider_key", key)
        except ValueError as exc:
            await q.answer(str(exc), show_alert=True)
            return
        promo = get_provider_promo(promo_id)
        await q.message.edit_text(
            "✅ Provider promo berhasil diperbarui.\n\n" + provider_promo_detail_text(promo),
            parse_mode=ParseMode.HTML, reply_markup=provider_promo_detail_keyboard(promo)
        )
        return

    if action == "toggle":
        promo_id = int(parts[2])
        try:
            enabled = toggle_provider_promo(promo_id)
        except ValueError as exc:
            await q.answer(str(exc), show_alert=True)
            return
        promo = get_provider_promo(promo_id)
        await q.message.edit_text(
            ("✅ Promo diaktifkan." if enabled else "⏸ Promo dinonaktifkan.")
            + "\n\n" + provider_promo_detail_text(promo),
            parse_mode=ParseMode.HTML, reply_markup=provider_promo_detail_keyboard(promo)
        )
        return

    if action == "delete":
        promo_id = int(parts[2])
        promo = get_provider_promo(promo_id)
        if not promo:
            await q.answer("Promo tidak ditemukan.", show_alert=True)
            return
        await q.message.edit_text(
            "🗑 <b>HAPUS PROMO?</b>\n\n" + provider_promo_detail_text(promo)
            + "\n\nPromo yang dihapus tidak dapat dipulihkan.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ YA, HAPUS", callback_data=f"adminpromo:deleteyes:{promo_id}")],
                [InlineKeyboardButton("❌ JANGAN HAPUS", callback_data=f"adminpromo:open:{promo_id}")],
            ])
        )
        return

    if action == "deleteyes":
        promo_id = int(parts[2])
        import sqlite3
        with db_connect() as conn:
            conn.execute("DELETE FROM provider_promos WHERE id=?", (promo_id,))
        await q.message.edit_text(
            "✅ Promo berhasil dihapus. Provider akan hilang dari PANEL PROMO grup jika tidak memiliki promo aktif lain.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📋 DAFTAR PROMO", callback_data="adminpromo:list")],
                [InlineKeyboardButton("⬅️ KELOLA PROMO", callback_data="admin:promos")],
            ])
        )
        return

    if action == "save":
        draft = context.user_data.get("provider_promo_draft")
        if not draft or draft.get("mode") != "create" or draft.get("step") != "confirm":
            await q.answer("Data promo belum lengkap.", show_alert=True)
            return
        try:
            promo_id = create_provider_promo(
                draft["provider_key"], int(draft["price"]), int(draft["min_qty"]),
                draft["starts_at"], draft["ends_at"], q.from_user.id
            )
        except (ValueError, KeyError) as exc:
            await q.answer(str(exc), show_alert=True)
            return
        context.user_data.pop("provider_promo_draft", None)
        promo = get_provider_promo(promo_id)
        await q.message.edit_text(
            "✅ <b>PROMO BERHASIL DISIMPAN DAN DIAKTIFKAN</b>\n\n"
            + provider_promo_detail_text(promo)
            + "\n\nProvider akan muncul di PANEL PROMO grup hanya selama periode aktifnya.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📋 DAFTAR PROMO", callback_data="adminpromo:list")],
                [InlineKeyboardButton("⬅️ KELOLA PROMO", callback_data="admin:promos")],
            ])
        )
        return

    if action == "cancel":
        context.user_data.pop("provider_promo_draft", None)
        await q.message.edit_text(
            "Pembuatan/perubahan promo dibatalkan.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📋 DAFTAR PROMO", callback_data="adminpromo:list")],
                [InlineKeyboardButton("⬅️ KELOLA PROMO", callback_data="admin:promos")],
            ])
        )
        return


async def receive_provider_promo_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    message = update.effective_message
    user = update.effective_user
    draft = context.user_data.get("provider_promo_draft")
    if not message or not user or not draft:
        return False
    if user.id not in ADMIN_IDS or not message.chat or message.chat.type != "private":
        context.user_data.pop("provider_promo_draft", None)
        return False

    raw = (message.text or "").strip()
    mode = draft.get("mode")
    step = draft.get("step")

    if mode == "create":
        if step == "price":
            normalized = raw.replace(".","").replace(",","")
            if not normalized.isdigit() or not (1 <= int(normalized) <= 10_000_000):
                await message.reply_text("Harga tidak valid. Kirim angka Rp1 sampai Rp10.000.000, contoh 3500.")
                return True
            draft["price"] = int(normalized)
            draft["step"] = "min_qty"
            await message.reply_text("Kirim minimal jumlah PCS untuk promo ini. Contoh: 50.")
            return True
        if step == "min_qty":
            if not raw.isdigit() or not (1 <= int(raw) <= 1_000_000):
                await message.reply_text("Minimal PCS tidak valid. Kirim bilangan bulat 1 sampai 1.000.000.")
                return True
            draft["min_qty"] = int(raw)
            draft["step"] = "starts_at"
            await message.reply_text(
                "Kirim waktu MULAI promo dengan format <code>DD-MM-YYYY HH:MM</code> WIB.\n"
                "Contoh: <code>21-12-2026 08:00</code>",
                parse_mode=ParseMode.HTML
            )
            return True
        if step == "starts_at":
            parsed = parse_provider_promo_datetime(raw)
            if not parsed:
                await message.reply_text("Format tanggal/jam salah. Gunakan DD-MM-YYYY HH:MM, contoh 21-12-2026 08:00.")
                return True
            draft["starts_at"] = parsed
            draft["step"] = "ends_at"
            await message.reply_text(
                "Kirim waktu BERAKHIR promo dengan format <code>DD-MM-YYYY HH:MM</code> WIB.\n"
                "Contoh: <code>25-12-2026 23:00</code>",
                parse_mode=ParseMode.HTML
            )
            return True
        if step == "ends_at":
            parsed = parse_provider_promo_datetime(raw)
            start = parse_jakarta_datetime(draft.get("starts_at"))
            end = parse_jakarta_datetime(parsed) if parsed else None
            if not end or not start or end <= start:
                await message.reply_text("Waktu berakhir harus valid dan lebih lambat daripada waktu mulai. Kirim ulang DD-MM-YYYY HH:MM.")
                return True
            draft["ends_at"] = parsed
            draft["step"] = "confirm"
            provider_label = PROVIDERS[draft["provider_key"]][0]
            preview = (
                "🧾 <b>KONFIRMASI PROMO BARU</b>\n\n"
                f"Provider: <b>{html.escape(provider_label)}</b>\n"
                f"Harga: <b>Rp{int(draft['price']):,}/PCS</b>\n".replace(",", ".") +
                f"Minimal: <b>{int(draft['min_qty'])} PCS</b>\n"
                f"Mulai: {provider_promo_time_label(draft['starts_at'])}\n"
                f"Berakhir: {provider_promo_time_label(draft['ends_at'])}\n\n"
                "Tekan SIMPAN & AKTIFKAN untuk menerbitkan promo."
            )
            await message.reply_text(
                preview, parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("✅ SIMPAN & AKTIFKAN", callback_data="adminpromo:save")],
                    [InlineKeyboardButton("❌ BATAL", callback_data="adminpromo:cancel")],
                ])
            )
            return True

    if mode == "edit" and step == "value":
        promo_id = int(draft.get("promo_id", 0))
        field = str(draft.get("field", ""))
        promo = get_provider_promo(promo_id)
        if not promo:
            context.user_data.pop("provider_promo_draft", None)
            await message.reply_text("Promo tidak ditemukan. Silakan buka daftar promo kembali.")
            return True
        try:
            if field == "price":
                normalized = raw.replace(".","").replace(",","")
                if not normalized.isdigit():
                    raise ValueError("Harga harus berupa angka rupiah.")
                value = int(normalized)
            elif field == "min_qty":
                if not raw.isdigit():
                    raise ValueError("Minimal PCS harus berupa bilangan bulat.")
                value = int(raw)
            elif field in {"starts_at","ends_at"}:
                value = parse_provider_promo_datetime(raw)
                if not value:
                    raise ValueError("Format tanggal/jam harus DD-MM-YYYY HH:MM.")
            else:
                raise ValueError("Kolom edit tidak dikenali.")
            update_provider_promo_field(promo_id, field, value)
        except ValueError as exc:
            await message.reply_text(str(exc) + " Kirim ulang atau gunakan /batal.")
            return True
        context.user_data.pop("provider_promo_draft", None)
        promo = get_provider_promo(promo_id)
        await message.reply_text(
            "✅ Promo berhasil diperbarui.\n\n" + provider_promo_detail_text(promo),
            parse_mode=ParseMode.HTML,
            reply_markup=provider_promo_detail_keyboard(promo)
        )
        return True
    return False




def rupiah(value: int) -> str:
    return "Rp" + f"{int(value):,}".replace(",", ".")


def provider_prices_panel_text() -> str:
    lines = ["⚙️ <b>HARGA PROVIDER</b>", "Pilih provider untuk mengatur harga NORMAL atau VIP.", "━━━━━━━━━━━━━━━━━━"]
    for key, (label, _price) in PROVIDERS.items():
        lines.append(
            f"\n<b>{html.escape(label)}</b>\n"
            f"🟢 NORMAL: {rupiah(get_price(key))}\n"
            f"🟣 VIP: {rupiah(get_price(key, True))}"
        )
    lines.append("\nPerubahan harga hanya berlaku untuk order baru. Order yang sudah masuk tetap memakai harga saat dibuat.")
    return "\n".join(lines)


def provider_prices_panel_keyboard() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(f"{label} · NORMAL {rupiah(get_price(key))} · VIP {rupiah(get_price(key, True))}",
                              callback_data=f"adminprice:provider:{key}")]
        for key, (label, _price) in PROVIDERS.items()
    ]
    rows.append([InlineKeyboardButton("📜 RIWAYAT PERUBAHAN HARGA", callback_data="adminprice:history")])
    rows.append([InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")])
    return InlineKeyboardMarkup(rows)


def provider_price_history_text(limit: int = 15) -> str:
    import sqlite3
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT provider_key,mode,old_price,new_price,changed_by,changed_at "
            "FROM provider_price_history ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
    lines = ["📜 <b>RIWAYAT PERUBAHAN HARGA</b>", "━━━━━━━━━━━━━━━━━━"]
    if not rows:
        lines.append("Belum ada perubahan harga yang tercatat.")
    for key, mode, old_price, new_price, admin_id, changed_at in rows:
        label = PROVIDERS.get(key, (key, 0))[0]
        lines.append(
            f"\n<b>{html.escape(label)} {str(mode).upper()}</b>\n"
            f"{rupiah(old_price)} → <b>{rupiah(new_price)}</b>\n"
            f"🕒 {html.escape(str(changed_at))}\n"
            f"👤 Admin ID: <code>{admin_id}</code>"
        )
    return "\n".join(lines)


async def admin_price_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.data:
        return
    if q.from_user.id not in ADMIN_IDS or not q.message or q.message.chat.type != "private":
        await q.answer("Khusus admin melalui chat pribadi.", show_alert=True)
        return
    await q.answer()
    parts = q.data.split(":")
    action = parts[1] if len(parts) > 1 else ""

    if action == "provider":
        key = parts[2] if len(parts) > 2 else ""
        if key not in PROVIDERS:
            await q.answer("Provider tidak dikenal.", show_alert=True)
            return
        label = PROVIDERS[key][0]
        rows = [
            [InlineKeyboardButton(f"🟢 NORMAL · {rupiah(get_price(key))}", callback_data=f"adminprice:mode:{key}:normal")],
            [InlineKeyboardButton(f"🟣 VIP · {rupiah(get_price(key, True))}", callback_data=f"adminprice:mode:{key}:vip")],
            [InlineKeyboardButton("⬅️ DAFTAR PROVIDER", callback_data="adminprice:list")],
        ]
        await q.message.edit_text(
            f"⚙️ <b>HARGA {html.escape(label)}</b>\nPilih jenis harga yang ingin diubah.",
            parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if action == "list":
        await q.message.edit_text(provider_prices_panel_text(), parse_mode=ParseMode.HTML, reply_markup=provider_prices_panel_keyboard())
        return

    if action == "history":
        await q.message.edit_text(
            provider_price_history_text(),
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ HARGA PROVIDER", callback_data="adminprice:list")],
                                               [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")]]),
        )
        return

    if action == "mode":
        key = parts[2] if len(parts) > 2 else ""
        mode = parts[3] if len(parts) > 3 else ""
        if key not in PROVIDERS or mode not in {"normal", "vip"}:
            await q.answer("Pilihan harga tidak valid.", show_alert=True)
            return
        context.user_data["price_edit_target"] = {"key": key, "mode": mode, "old_price": get_price(key, mode == "vip")}
        await q.message.edit_text(
            f"✏️ <b>UBAH HARGA {html.escape(PROVIDERS[key][0])} {mode.upper()}</b>\n"
            f"Harga saat ini: <b>{rupiah(get_price(key, mode == 'vip'))}</b>\n\n"
            "Kirim harga baru dalam angka rupiah. Contoh: <code>4500</code>.",
            parse_mode=ParseMode.HTML,
            reply_markup=cancel_keyboard(),
        )
        return

    if action == "confirm":
        draft = context.user_data.get("price_edit_target") or {}
        key, mode = draft.get("key"), draft.get("mode")
        new_price = draft.get("new_price")
        if key not in PROVIDERS or mode not in {"normal", "vip"} or not isinstance(new_price, int):
            await q.answer("Sesi perubahan harga tidak ditemukan. Ulangi dari panel harga.", show_alert=True)
            return
        old_price = get_price(key, mode == "vip")
        if old_price == new_price:
            context.user_data.pop("price_edit_target", None)
            await q.message.edit_text("Tidak ada perubahan. Harga tetap " + rupiah(old_price) + ".",
                                      reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ HARGA PROVIDER", callback_data="adminprice:list")]]))
            return
        set_price(key, mode, new_price)
        import sqlite3
        with db_connect() as conn:
            conn.execute(
                "INSERT INTO provider_price_history(provider_key,mode,old_price,new_price,changed_by,changed_at) VALUES(?,?,?,?,?,?)",
                (key, mode, old_price, new_price, q.from_user.id, now_jakarta_iso()),
            )
        context.user_data.pop("price_edit_target", None)
        await q.message.edit_text(
            f"✅ <b>HARGA BERHASIL DIPERBARUI</b>\n\n"
            f"Provider: <b>{html.escape(PROVIDERS[key][0])}</b>\nJenis: <b>{mode.upper()}</b>\n"
            f"Harga lama: {rupiah(old_price)}\nHarga baru: <b>{rupiah(new_price)}</b>\n\n"
            "Perubahan hanya berlaku untuk order berikutnya. Order yang sudah masuk tetap menggunakan harga saat dibuat.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ HARGA PROVIDER", callback_data="adminprice:list")],
                                               [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")]]),
        )
        return

    if action == "cancel":
        context.user_data.pop("price_edit_target", None)
        await q.message.edit_text(provider_prices_panel_text(), parse_mode=ParseMode.HTML, reply_markup=provider_prices_panel_keyboard())
        return

    await q.answer("Aksi harga tidak dikenali.", show_alert=True)


async def receive_price_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    target = context.user_data.get("price_edit_target")
    msg = update.effective_message
    if not target or not msg or not update.effective_user or update.effective_user.id not in ADMIN_IDS:
        return False
    if not isinstance(target, dict) or not msg.chat or msg.chat.type != "private":
        return False
    raw = (msg.text or "").strip().replace(".", "").replace(",", "")
    if not raw.isdigit() or not (1 <= int(raw) <= 10000000):
        await msg.reply_text("Harga tidak valid. Kirim angka rupiah antara 1 sampai 10.000.000.", reply_markup=cancel_keyboard())
        return True
    key, mode = target.get("key"), target.get("mode")
    if key not in PROVIDERS or mode not in {"normal", "vip"}:
        context.user_data.pop("price_edit_target", None)
        await msg.reply_text("Sesi perubahan harga tidak valid. Buka ulang panel harga.")
        return True
    new_price = int(raw)
    old_price = get_price(key, mode == "vip")
    target["new_price"] = new_price
    context.user_data["price_edit_target"] = target
    await msg.reply_text(
        "⚠️ <b>KONFIRMASI PERUBAHAN HARGA</b>\n\n"
        f"Provider: <b>{html.escape(PROVIDERS[key][0])}</b>\nJenis: <b>{mode.upper()}</b>\n"
        f"Harga lama: {rupiah(old_price)}\nHarga baru: <b>{rupiah(new_price)}</b>\n\n"
        "Harga baru hanya berlaku untuk order berikutnya. Order yang sudah masuk tidak berubah. Simpan perubahan?",
        parse_mode=ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ YA, SIMPAN HARGA", callback_data="adminprice:confirm")],
            [InlineKeyboardButton("❌ BATAL", callback_data="adminprice:cancel")],
        ]),
    )
    return True


def provider_status_panel_text() -> str:
    lines = [
        "🚦 <b>STATUS PROVIDER</b>",
        "Pilih provider untuk melihat detail dan mengubah status.",
        "━━━━━━━━━━━━━━━━━━",
    ]
    for key, (label, _price) in PROVIDERS.items():
        info = provider_status_info(key)
        status = info["status"]
        shown = {"normal": "🟢 NORMAL", "maintenance": "🟡 PEMELIHARAAN", "outage": "🔴 GANGGUAN", "inactive": "⚫ NONAKTIF"}.get(status, status.upper())
        lines.append(f"\n<b>{html.escape(label)}</b> — {shown}")
        changed = parse_jakarta_datetime(info.get("changed_at"))
        if changed:
            lines.append(f"🕒 Terakhir diubah: {changed.strftime('%d-%m-%Y %H:%M WIB')}")
        if info.get("note"):
            lines.append(f"ℹ️ Keterangan: {html.escape(info['note'])}")
    lines.append("\nOrder baru provider berstatus GANGGUAN ditutup. Provider lain tetap berjalan.")
    return "\n".join(lines)


def provider_status_panel_keyboard() -> InlineKeyboardMarkup:
    rows = []
    for key, (label, _price) in PROVIDERS.items():
        info = provider_status_info(key)
        shown = {"normal": "🟢 NORMAL", "maintenance": "🟡 PEMELIHARAAN", "outage": "🔴 GANGGUAN", "inactive": "⚫ NONAKTIF"}.get(info["status"], info["status"].upper())
        rows.append([InlineKeyboardButton(f"{label} — {shown}", callback_data=f"adminprov:select:{key}")])
    rows.append([InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")])
    return InlineKeyboardMarkup(rows)


def emergency_panel_text() -> str:
    active = emergency_active()
    reason = get_setting("emergency_reason", "")
    started_raw = get_setting("emergency_started_at", "")
    ended_raw = get_setting("emergency_ended_at", "")
    started = parse_jakarta_datetime(started_raw)
    ended = parse_jakarta_datetime(ended_raw)
    started_label = started.strftime("%d-%m-%Y %H:%M WIB") if started else "Belum tercatat"
    ended_label = ended.strftime("%d-%m-%Y %H:%M WIB") if ended else "Belum pernah dinonaktifkan"
    lines = [
        "🚨 <b>PANEL MODE DARURAT BIOMETRIK DSE</b>",
        "━━━━━━━━━━━━━━━━━━",
        ("🔴 <b>STATUS: AKTIF</b>" if active else "🟢 <b>STATUS: NONAKTIF</b>"),
    ]
    if active:
        lines.extend([
            f"Alasan: {html.escape(reason or 'Tidak tercatat')}",
            f"Mulai: {started_label}",
            "",
            "⛔ Semua order BARU dihentikan.",
            "📥 Order yang sudah masuk tetap tersimpan.",
            "⚙️ Order yang sedang dikerjakan tidak dibatalkan otomatis.",
            "📡 Status setiap provider tidak diubah.",
            "🎁 Pengaturan dan jadwal promo tetap tersimpan.",
        ])
    else:
        if reason:
            lines.extend([
                f"Alasan terakhir: {html.escape(reason)}",
                f"Terakhir diaktifkan: {started_label}",
                f"Terakhir dinonaktifkan: {ended_label}",
            ])
        lines.extend([
            "",
            "Order baru mengikuti status masing-masing provider.",
            "Mode darurat hanya digunakan saat layanan perlu dihentikan sementara.",
        ])
    return "\n".join(lines)


def emergency_panel_keyboard() -> InlineKeyboardMarkup:
    rows = []
    if emergency_active():
        rows.append([InlineKeyboardButton("✅ NONAKTIFKAN MODE DARURAT", callback_data="adminemergency:off")])
    else:
        rows.append([InlineKeyboardButton("🚨 AKTIFKAN MODE DARURAT", callback_data="adminemergency:on")])
    rows.append([InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")])
    return InlineKeyboardMarkup(rows)


def emergency_confirmation_keyboard(action: str) -> InlineKeyboardMarkup:
    label = "✅ YA, AKTIFKAN" if action == "confirm_on" else "✅ YA, NONAKTIFKAN"
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(label, callback_data=f"adminemergency:{action}")],
        [InlineKeyboardButton("❌ BATAL", callback_data="adminemergency:cancel")],
    ])


async def show_emergency_confirmation(message, action: str, reason: str = "") -> None:
    if action == "confirm_on":
        body = (
            "⚠️ <b>KONFIRMASI AKTIFKAN MODE DARURAT</b>\n\n"
            f"Alasan: <b>{html.escape(reason)}</b>\n\n"
            "Semua order BARU akan dihentikan. Order yang sudah masuk tetap tersimpan, "
            "order yang sedang dikerjakan tidak dibatalkan otomatis, dan status provider serta jadwal promo tidak diubah. "
            "Pemberitahuan akan dikirim ke grup.\n\nLanjutkan?"
        )
    else:
        started = parse_jakarta_datetime(get_setting("emergency_started_at", ""))
        started_label = started.strftime("%d-%m-%Y %H:%M WIB") if started else "Tidak tercatat"
        old_reason = get_setting("emergency_reason", "") or "Tidak tercatat"
        body = (
            "⚠️ <b>KONFIRMASI NONAKTIFKAN MODE DARURAT</b>\n\n"
            f"Alasan saat ini: <b>{html.escape(old_reason)}</b>\n"
            f"Mulai dihentikan: {started_label}\n\n"
            "Order baru akan kembali mengikuti status tiap provider. Provider yang masih GANGGUAN tetap tertutup. "
            "Antrean lama tetap tersimpan.\n\nLanjutkan?"
        )
    await message.edit_text(
        body,
        parse_mode=ParseMode.HTML,
        reply_markup=emergency_confirmation_keyboard(action),
    )


async def admin_emergency_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.data:
        return
    if q.from_user.id not in ADMIN_IDS:
        await q.answer("Khusus admin.", show_alert=True)
        return
    if not q.message or q.message.chat.type != "private":
        await q.answer("Mode darurat hanya dapat diatur melalui chat pribadi admin.", show_alert=True)
        return
    await q.answer()
    callback_parts = q.data.split(":")
    action = callback_parts[1] if len(callback_parts) > 1 else ""

    if action == "on":
        if emergency_active():
            await q.message.edit_text(emergency_panel_text(), parse_mode=ParseMode.HTML, reply_markup=emergency_panel_keyboard())
            return
        rows = [
            [InlineKeyboardButton("🖥 Gangguan sistem/bot", callback_data="adminemergency:reason:system")],
            [InlineKeyboardButton("📡 Gangguan jaringan/provider menyeluruh", callback_data="adminemergency:reason:network")],
            [InlineKeyboardButton("🔐 Pemeriksaan keamanan/transaksi", callback_data="adminemergency:reason:security")],
            [InlineKeyboardButton("🛠 Pemeliharaan layanan", callback_data="adminemergency:reason:maintenance")],
            [InlineKeyboardButton("✍️ Alasan lainnya", callback_data="adminemergency:reason:other")],
            [InlineKeyboardButton("❌ BATAL", callback_data="adminemergency:cancel")],
        ]
        await q.message.edit_text(
            "🚨 <b>AKTIFKAN MODE DARURAT</b>\nPilih alasan penghentian layanan. Alasan akan dicantumkan pada pengumuman grup.",
            parse_mode=ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if action == "reason":
        code = callback_parts[2] if len(callback_parts) > 2 else ""
        reason_map = {
            "system": "Gangguan sistem/bot",
            "network": "Gangguan jaringan/provider menyeluruh",
            "security": "Pemeriksaan keamanan/transaksi",
            "maintenance": "Pemeliharaan layanan",
        }
        if code == "other":
            context.user_data["emergency_pending"] = {"action": "custom_reason", "step": "custom_reason"}
            await q.message.edit_text(
                "✍️ <b>ALASAN MODE DARURAT</b>\nKirim alasan singkat 3–200 karakter. Alasan ini akan ditampilkan pada pengumuman grup.",
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ BATAL", callback_data="adminemergency:cancel")]]),
            )
            return
        reason = reason_map.get(code)
        if not reason:
            await q.answer("Alasan tidak dikenali.", show_alert=True)
            return
        context.user_data["emergency_pending"] = {"action": "confirm_on", "reason": reason}
        await show_emergency_confirmation(q.message, "confirm_on", reason)
        return

    if action == "off":
        if not emergency_active():
            await q.message.edit_text(emergency_panel_text(), parse_mode=ParseMode.HTML, reply_markup=emergency_panel_keyboard())
            return
        context.user_data["emergency_pending"] = {"action": "confirm_off"}
        await show_emergency_confirmation(q.message, "confirm_off")
        return

    if action == "cancel":
        context.user_data.pop("emergency_pending", None)
        await q.message.edit_text(emergency_panel_text(), parse_mode=ParseMode.HTML, reply_markup=emergency_panel_keyboard())
        return

    if action in {"confirm_on", "confirm_off"}:
        pending = context.user_data.get("emergency_pending") or {}
        if pending.get("action") != action:
            await q.answer("Konfirmasi sudah tidak berlaku. Buka ulang panel mode darurat.", show_alert=True)
            return
        now = now_jakarta_iso()
        now_label = dt_datetime.now(JAKARTA_TZ).strftime("%d-%m-%Y %H:%M WIB")
        if action == "confirm_on":
            reason = str(pending.get("reason") or "").strip()
            if not reason:
                await q.answer("Alasan wajib diisi.", show_alert=True)
                return
            set_setting("emergency_mode", "1")
            set_setting("emergency_reason", reason)
            set_setting("emergency_started_at", now)
            set_setting("emergency_started_by", str(q.from_user.id))
            set_setting("emergency_ended_at", "")
            set_setting("emergency_ended_by", "")
            announce = (
                "🚨 <b>PEMBERITAHUAN MODE DARURAT</b>\n"
                "━━━━━━━━━━━━━━━━━━\n"
                "🔴 <b>LAYANAN SEMENTARA DIHENTIKAN</b>\n"
                f"Alasan: {html.escape(reason)}\n"
                f"Mulai: {now_label}\n\n"
                "Semua order baru sementara ditutup. Order yang sudah masuk tetap tersimpan. "
                "Order yang sedang dikerjakan tidak dibatalkan otomatis. Status tiap provider dan jadwal promo tetap tersimpan."
            )
            admin_message = "✅ MODE DARURAT berhasil diaktifkan."
        else:
            if not emergency_active():
                context.user_data.pop("emergency_pending", None)
                await q.message.edit_text(emergency_panel_text(), parse_mode=ParseMode.HTML, reply_markup=emergency_panel_keyboard())
                return
            started = parse_jakarta_datetime(get_setting("emergency_started_at", ""))
            old_reason = get_setting("emergency_reason", "") or "Tidak tercatat"
            duration = format_queue_duration((dt_datetime.now(JAKARTA_TZ) - started).total_seconds()) if started else "Tidak diketahui"
            set_setting("emergency_mode", "0")
            set_setting("emergency_ended_at", now)
            set_setting("emergency_ended_by", str(q.from_user.id))
            announce = (
                "✅ <b>LAYANAN BIOMETRIK DSE KEMBALI DIBUKA</b>\n"
                "━━━━━━━━━━━━━━━━━━\n"
                "🟢 <b>MODE DARURAT NONAKTIF</b>\n"
                f"Alasan penghentian: {html.escape(old_reason)}\n"
                f"Mulai: {started.strftime('%d-%m-%Y %H:%M WIB') if started else 'Tidak tercatat'}\n"
                f"Berakhir: {now_label}\n"
                f"Durasi: {duration}\n\n"
                "Order baru kembali mengikuti status setiap provider. Provider yang masih GANGGUAN tetap tidak menerima order. Antrean lama tetap tersimpan."
            )
            admin_message = "✅ MODE DARURAT berhasil dinonaktifkan."
        context.user_data.pop("emergency_pending", None)

        group_notice = ""
        if PROMO_GROUP_ID:
            try:
                await context.bot.send_message(
                    chat_id=int(PROMO_GROUP_ID),
                    text=announce,
                    parse_mode=ParseMode.HTML,
                )
            except Exception:
                logger.exception("Gagal mengirim pengumuman mode darurat ke grup")
                group_notice = "\n⚠️ Pengumuman grup gagal dikirim. Periksa ID grup dan izin bot."
        else:
            group_notice = "\n⚠️ ID grup belum tersedia; pengumuman tidak dikirim."
        await q.message.edit_text(
            f"{admin_message}{group_notice}\n\n{emergency_panel_text()}",
            parse_mode=ParseMode.HTML,
            reply_markup=emergency_panel_keyboard(),
        )
        return

    await q.answer("Aksi mode darurat tidak dikenali.", show_alert=True)


async def receive_emergency_reason(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    pending = context.user_data.get("emergency_pending") or {}
    message = update.effective_message
    user = update.effective_user
    if pending.get("step") != "custom_reason":
        return False
    if not message or not user or user.id not in ADMIN_IDS or not message.chat or message.chat.type != "private":
        return False
    reason = (message.text or "").strip()
    if not 3 <= len(reason) <= 200:
        await message.reply_text("Alasan harus 3–200 karakter. Kirim ulang atau tekan BATAL pada panel.")
        return True
    context.user_data["emergency_pending"] = {"action": "confirm_on", "reason": reason}
    prompt = (
        "⚠️ <b>KONFIRMASI AKTIFKAN MODE DARURAT</b>\n\n"
        f"Alasan: <b>{html.escape(reason)}</b>\n\n"
        "Semua order BARU akan dihentikan. Order yang sudah masuk tetap tersimpan, "
        "order yang sedang dikerjakan tidak dibatalkan otomatis. Status provider dan jadwal promo tidak diubah. "
        "Pemberitahuan akan dikirim ke grup.\n\nLanjutkan?"
    )
    await message.reply_text(
        prompt,
        parse_mode=ParseMode.HTML,
        reply_markup=emergency_confirmation_keyboard("confirm_on"),
    )
    return True




async def admin_transaction_history_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.data or not q.message:
        return
    if q.from_user.id not in ADMIN_IDS or q.message.chat.type != "private":
        await q.answer("Khusus admin.", show_alert=True)
        return
    period = q.data.split(":", 1)[1]
    if period not in {"all", "today", "yesterday", "7days", "month"}:
        await q.answer("Filter periode tidak dikenal.", show_alert=True)
        return
    await q.answer()
    await q.message.edit_text(
        transaction_history_text(period),
        parse_mode=ParseMode.HTML,
        reply_markup=transaction_history_keyboard(period),
    )

async def admin_provider_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.data:
        return
    if q.from_user.id not in ADMIN_IDS:
        await q.answer("Khusus admin.", show_alert=True)
        return
    if not q.message or q.message.chat.type != "private":
        await q.answer("Pengaturan status provider hanya tersedia di chat pribadi admin.", show_alert=True)
        return
    await q.answer()
    parts = q.data.split(":")
    action = parts[1]
    key = parts[2] if len(parts) > 2 else ""
    if action == "list":
        await q.message.edit_text(provider_status_panel_text(), parse_mode=ParseMode.HTML, reply_markup=provider_status_panel_keyboard())
        return
    if key not in PROVIDERS:
        await q.message.edit_text("Provider tidak dikenal.", reply_markup=provider_status_panel_keyboard())
        return
    label = PROVIDERS[key][0]
    info = provider_status_info(key)
    current = info["status"]

    if action == "select":
        changed = parse_jakarta_datetime(info.get("changed_at"))
        detail = (
            "🚦 <b>DETAIL STATUS PROVIDER</b>\n\n"
            f"Provider: <b>{html.escape(label)}</b>\n"
            f"Status: {'🟢 NORMAL' if current == 'normal' else '🔴 GANGGUAN' if current == 'outage' else '🟡 ' + html.escape(current.upper())}\n"
            f"Keterangan: {html.escape(info.get('note') or 'Belum ada keterangan.')}\n"
            f"Waktu perubahan: {changed.strftime('%d-%m-%Y %H:%M WIB') if changed else 'Belum tercatat'}"
        )
        rows = []
        if current == "normal":
            rows.append([InlineKeyboardButton("🚨 TANDAI GANGGUAN", callback_data=f"adminprov:outage:{key}")])
        else:
            rows.append([InlineKeyboardButton("✅ KEMBALI NORMAL", callback_data=f"adminprov:restore:{key}")])
        rows.append([InlineKeyboardButton("⬅️ DAFTAR PROVIDER", callback_data="adminprov:list")])
        await q.message.edit_text(detail, parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))
        return

    if action == "outage":
        rows = [
            [InlineKeyboardButton("📡 Gangguan jaringan/provider", callback_data=f"adminprov:reason:{key}:network")],
            [InlineKeyboardButton("📝 Registrasi sementara ditutup", callback_data=f"adminprov:reason:{key}:registration")],
            [InlineKeyboardButton("🛠 Pemeliharaan sistem", callback_data=f"adminprov:reason:{key}:maintenance")],
            [InlineKeyboardButton("✍️ Alasan lainnya", callback_data=f"adminprov:reason:{key}:other")],
            [InlineKeyboardButton("⬅️ KEMBALI", callback_data=f"adminprov:select:{key}")],
        ]
        await q.message.edit_text(
            f"🚨 <b>ALASAN GANGGUAN — {html.escape(label)}</b>\nPilih keterangan yang akan ditampilkan kepada member di grup.",
            parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows),
        )
        return

    if action == "reason":
        reason_code = parts[3] if len(parts) > 3 else ""
        reasons = {
            "network": "Gangguan jaringan/provider",
            "registration": "Registrasi sementara ditutup oleh provider",
            "maintenance": "Pemeliharaan sistem (maintenance)",
        }
        if reason_code == "other":
            context.user_data["provider_status_pending"] = {"key": key, "status": "outage", "step": "custom_note"}
            await q.message.edit_text(
                f"✍️ <b>KETERANGAN GANGGUAN — {html.escape(label)}</b>\nKirim alasan singkat (3–200 karakter). Gunakan tombol BATAL untuk membatalkan.",
                parse_mode=ParseMode.HTML,
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("❌ BATAL", callback_data=f"adminprov:cancel:{key}")]]),
            )
            return
        note = reasons.get(reason_code)
        if not note:
            await q.answer("Alasan tidak dikenali.", show_alert=True)
            return
        context.user_data["provider_status_pending"] = {"key": key, "status": "outage", "note": note, "step": "confirm"}
        await show_provider_status_confirmation(q.message, key, "outage", note)
        return

    if action == "restore":
        context.user_data["provider_status_pending"] = {"key": key, "status": "normal", "note": "", "step": "confirm"}
        await show_provider_status_confirmation(q.message, key, "normal", "")
        return

    if action == "cancel":
        context.user_data.pop("provider_status_pending", None)
        await q.message.edit_text(provider_status_panel_text(), parse_mode=ParseMode.HTML, reply_markup=provider_status_panel_keyboard())
        return

    if action == "confirm":
        pending = context.user_data.get("provider_status_pending") or {}
        if pending.get("key") != key or pending.get("status") not in {"normal", "outage"} or pending.get("step") != "confirm":
            await q.answer("Konfirmasi sudah tidak berlaku. Buka ulang detail provider.", show_alert=True)
            return
        new_status = pending["status"]
        note = str(pending.get("note") or "")
        set_provider_status(key, new_status, note)
        context.user_data.pop("provider_status_pending", None)
        changed_at = dt_datetime.now(ZoneInfo("Asia/Jakarta")).strftime("%d-%m-%Y %H:%M WIB")

        if PROMO_GROUP_ID:
            try:
                if new_status == "outage":
                    group_text = (
                        "🚨 <b>INFORMASI GANGGUAN PROVIDER</b>\n"
                        "━━━━━━━━━━━━━━━━━━\n"
                        f"Provider: <b>{html.escape(label)}</b>\n"
                        "Status: 🔴 <b>GANGGUAN</b>\n"
                        f"Alasan: {html.escape(note)}\n"
                        f"Mulai: {changed_at}\n\n"
                        "Order baru untuk provider ini sementara ditutup. Provider lain tetap dapat menerima pesanan."
                    )
                else:
                    group_text = (
                        "✅ <b>PROVIDER KEMBALI NORMAL</b>\n"
                        "━━━━━━━━━━━━━━━━━━\n"
                        f"Provider: <b>{html.escape(label)}</b>\n"
                        "Status: 🟢 <b>NORMAL</b>\n"
                        f"Waktu pemulihan: {changed_at}\n\n"
                        "Order baru untuk provider ini sudah dapat dilakukan kembali."
                    )
                await context.bot.send_message(chat_id=int(PROMO_GROUP_ID), text=group_text, parse_mode=ParseMode.HTML)
            except Exception:
                logger.exception("Gagal mengumumkan perubahan status provider ke grup")
                await q.message.reply_text("⚠️ Status berhasil diubah, tetapi pemberitahuan grup gagal dikirim. Periksa ID grup dan izin bot.")
        else:
            await q.message.reply_text("⚠️ Status berhasil diubah, tetapi ID_PROMO_GROUP belum tersedia sehingga pemberitahuan grup tidak dikirim.")

        if new_status == "outage":
            # Order yang belum mulai diproses mengikuti perilaku lama; order yang sedang diproses tidak disentuh.
            cancelled = []
            for mid, rec in list(PENDING_STAGE8_ORDERS.items()):
                if key in rec.get("providers", []) and rec.get("status", "WAITING_ADMIN") == "WAITING_ADMIN" and not rec.get("processing_notified"):
                    try:
                        await context.bot.send_message(
                            chat_id=mid,
                            text=(f"⚠️ ORDER DITUNDA / DIBATALKAN\nProvider {label} mengalami gangguan: {note}. "
                                  "Order belum mulai dikerjakan dan saldo belum dipotong. Hubungi admin untuk penjadwalan ulang atau pembatalan."),
                        )
                        cancelled.append(mid)
                    except Exception:
                        logger.exception("Gagal memberi tahu member %s tentang gangguan provider", mid)
            for mid in cancelled:
                PENDING_STAGE8_ORDERS.pop(mid, None)
                persist_pending("order", mid, None)

        await q.message.edit_text(
            f"✅ Status <b>{html.escape(label)}</b> berhasil diubah menjadi "
            f"{'🟢 NORMAL' if new_status == 'normal' else '🔴 GANGGUAN'}\n"
            + (f"Keterangan: {html.escape(note)}\n" if note else "")
            + f"Waktu: {changed_at}\n\n"
            + provider_status_panel_text(),
            parse_mode=ParseMode.HTML,
            reply_markup=provider_status_panel_keyboard(),
        )
        return

    await q.answer("Perintah status provider tidak dikenali.", show_alert=True)


async def show_provider_status_confirmation(message, key: str, status: str, note: str, edit: bool = True) -> None:
    label = PROVIDERS[key][0]
    status_label = "🔴 GANGGUAN" if status == "outage" else "🟢 NORMAL"
    text = (
        "⚠️ <b>KONFIRMASI PERUBAHAN STATUS</b>\n\n"
        f"Provider: <b>{html.escape(label)}</b>\n"
        f"Status baru: {status_label}\n"
        + (f"Alasan: {html.escape(note)}\n" if note else "")
        + "\nPerubahan akan memengaruhi penerimaan order baru dan mengirim pemberitahuan ke grup. Lanjutkan?"
    )
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ YA, KONFIRMASI", callback_data=f"adminprov:confirm:{key}")],
        [InlineKeyboardButton("❌ BATAL", callback_data=f"adminprov:cancel:{key}")],
    ])
    if edit:
        await message.edit_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)
    else:
        await message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=keyboard)


async def receive_provider_status_note(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    pending = context.user_data.get("provider_status_pending") or {}
    message = update.effective_message
    user = update.effective_user
    if not pending or pending.get("step") != "custom_note":
        return False
    if not message or not user or user.id not in ADMIN_IDS or not message.chat or message.chat.type != "private":
        return False
    note = (message.text or "").strip()
    if not 3 <= len(note) <= 200:
        await message.reply_text("Keterangan harus 3–200 karakter. Kirim ulang atau tekan Batal pada panel.")
        return True
    key = pending.get("key")
    if key not in PROVIDERS:
        context.user_data.pop("provider_status_pending", None)
        await message.reply_text("Provider tidak ditemukan. Buka ulang panel status provider.")
        return True
    pending.update({"note": note, "step": "confirm"})
    context.user_data["provider_status_pending"] = pending
    await show_provider_status_confirmation(message, key, "outage", note, edit=False)
    return True


async def provider_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None or not query.data or query.message is None:
        return

    await query.answer()
    # Pastikan notifikasi promo aktif ikut dibersihkan saat member menekan tombol provider.
    if query.message.chat.type == "private":
        await clear_member_tutorial_notification(context, query.from_user.id)
        await clear_member_notification(context, query.from_user.id)
        register_member(query.from_user.id)
    action = query.data.split(":", 1)[1]
    chat_id = query.message.chat_id
    # Bersihkan menu/tombol lama sebelum menampilkan menu berikutnya.
    # Hanya pesan bot yang menjadi sumber callback yang dihapus.
    try:
        await query.message.delete()
    except Exception:
        logger.warning("Menu lama tidak dapat dihapus; lanjutkan menampilkan menu baru.")
    selected = context.user_data.setdefault("selected_providers", [])

    if action == "unavailable":
        await context.bot.send_message(
            chat_id=chat_id,
            text="🚨 LAYANAN SEMENTARA TIDAK TERSEDIA.\n\nSemua order baru sedang dihentikan sementara. Silakan coba kembali nanti atau hubungi admin.",
            reply_markup=member_main_keyboard(query.from_user.id),
        )
        return

    if action == "vip":
        context.user_data["vip_requested"] = True
        context.user_data["selected_providers"] = []
        vip_kb = provider_keyboard(query.from_user.id, vip=True)
        if VIP_POSTER_PATH.is_file():
            with VIP_POSTER_PATH.open("rb") as poster:
                await context.bot.send_photo(chat_id=chat_id, photo=poster, caption=VIP_TEXT, parse_mode=ParseMode.HTML, reply_markup=vip_kb)
        else:
            await context.bot.send_message(chat_id=chat_id, text=VIP_TEXT, parse_mode=ParseMode.HTML, reply_markup=vip_kb)
        return

    if action == "balance":
        balance = get_balance(query.from_user.id)
        await context.bot.send_message(chat_id=chat_id, text=
            f"💰 SALDO ANDA SAAT INI: Rp{balance:,}".replace(",", "."),
            reply_markup=provider_keyboard(query.from_user.id),
        )
        return

    if action == "topup":
        if not context.user_data.get("awaiting_payment"):
            await query.answer("Tidak ada tagihan top up yang menunggu.", show_alert=True)
            return
        context.user_data["awaiting_payment"] = False
        context.user_data["awaiting_transfer_proof"] = True
        payment_caption = (
            "💳 <b>METODE PEMBAYARAN</b>\n\n"
            f"<b>DANA:</b> <code>{DANA_NUMBER}</code>\n"
            "<b>QRIS DSE STORE:</b> silakan scan kode QRIS pada gambar ini.\n\n"
            "Setelah membayar, kirim <b>FOTO BUKTI TRANSFER</b> di chat ini.\n"
            "<i>Bukti akan diperiksa dan diteruskan ke admin. Jangan pernah mengirim PIN atau OTP.</i>"
        )
        if QRIS_PATH.is_file():
            with QRIS_PATH.open("rb") as qris:
                await context.bot.send_photo(chat_id=chat_id, 
                    photo=qris,
                    caption=payment_caption,
                    parse_mode=ParseMode.HTML,
                    reply_markup=cancel_keyboard(),
                )
        else:
            await context.bot.send_message(chat_id=chat_id, 
                text=payment_caption,
                parse_mode=ParseMode.HTML,
                reply_markup=cancel_keyboard(),
            )
        return

    if action == "cancel":
        context.user_data.pop("selected_providers", None)
        context.user_data.pop("vip_requested", None)
        context.user_data.pop("awaiting_number_list", None)
        context.user_data.pop("submitted_number_list", None)
        context.user_data.pop("awaiting_payment", None)
        context.user_data.pop("awaiting_transfer_proof", None)
        context.user_data.pop("awaiting_standalone_topup_amount", None)
        context.user_data.pop("standalone_topup_requested", None)
        context.user_data.pop("payment_kind", None)
        await context.bot.send_message(chat_id=chat_id, text=
            "❌ <b>PROSES DIBATALKAN</b>\n\n"
            "Pilihan provider telah dihapus. Ketik /start jika ingin memulai kembali.",
            parse_mode=ParseMode.HTML,
        )
        return

    if action == "add":
        await context.bot.send_message(chat_id=chat_id, text=
            "➕ <b>TAMBAH PROVIDER</b>\n\n"
            "Silakan pilih provider tambahan. Provider yang sudah dipilih tidak ditampilkan lagi.",
            parse_mode=ParseMode.HTML,
            reply_markup=add_provider_keyboard(selected, vip=bool(context.user_data.get("vip_requested"))),
        )
        return

    if action == "done":
        if not selected:
            await context.bot.send_message(chat_id=chat_id, text="Belum ada provider yang dipilih. Silakan pilih provider terlebih dahulu.")
            return
        context.user_data["awaiting_number_list"] = True
        # Tutorial baru dikirim sesudah member menyelesaikan pilihan provider.
        set_member_notice_state(query.from_user.id, True)
        await send_member_tutorial_notice(
            context, query.from_user.id, selected[0], vip=bool(context.user_data.get("vip_requested"))
        )
        return

    provider = PROVIDERS.get(action)
    if provider is not None and (emergency_active() or provider_status(action) != "normal"):
        await context.bot.send_message(chat_id=chat_id, text="⚠️ Provider sedang gangguan/maintenance atau layanan darurat aktif. Silakan pilih provider lain.", reply_markup=provider_keyboard(query.from_user.id, vip=bool(context.user_data.get("vip_requested"))))
        return
    if provider is None:
        await context.bot.send_message(chat_id=chat_id, text="Pilihan provider tidak dikenali. Silakan ketik /start.")
        return

    if action in selected:
        await context.bot.send_message(chat_id=chat_id, text=
            f"ℹ️ {provider[0]} sudah ada dalam daftar pilihan Anda.",
            reply_markup=selected_provider_keyboard(vip=bool(context.user_data.get("vip_requested"))),
        )
        return

    selected.append(action)
    label, price = provider
    shown_price = f"Rp{get_price(action, bool(context.user_data.get('vip_requested'))):,}".replace(",", ".")
    chosen = "\n".join(
        f"• {PROVIDERS[key][0]} — Rp{get_price(key, bool(context.user_data.get('vip_requested'))):,}/PCS".replace(",", ".")
        for key in selected
    )
    await context.bot.send_message(chat_id=chat_id, text=
        f"✅ <b>{label} BERHASIL DIPILIH</b>\n"
        f"💳 Tarif: <b>{shown_price}/PCS</b>\n\n"
        "<b>DAFTAR PROVIDER ANDA:</b>\n"
        f"{chosen}\n\n"
        "Anda dapat menambahkan provider lain atau menyelesaikan pilihan.",
        parse_mode=ParseMode.HTML,
        reply_markup=selected_provider_keyboard(vip=bool(context.user_data.get("vip_requested"))),
    )
    if query.message.chat.type == "private" and query.from_user.id not in ADMIN_IDS:
        # Keikutsertaan ini hanya untuk pemberitahuan promo terjadwal; tidak ada GIF sambutan pribadi.
        set_member_notice_state(query.from_user.id, True)


def extract_document_text(filename: str, data: bytes) -> str:
    """Baca dokumen daftar; Excel dibaca dari semua sheet."""
    import csv
    import io as _io
    ext = Path(filename).suffix.lower()
    if ext == ".txt":
        return data.decode("utf-8-sig", errors="replace")
    if ext == ".csv":
        rows = csv.reader(_io.StringIO(data.decode("utf-8-sig", errors="replace")))
        return "\n".join(" ".join(str(cell).strip() for cell in row if str(cell).strip()) for row in rows)
    if ext == ".xlsx":
        from openpyxl import load_workbook
        wb = load_workbook(_io.BytesIO(data), read_only=True, data_only=True)
        values = []
        for ws in wb.worksheets:
            for row in ws.iter_rows(values_only=True):
                cells = [str(v).strip() for v in row if v is not None and str(v).strip()]
                if cells:
                    values.append(" ".join(cells))
        wb.close()
        return "\n".join(values)
    if ext == ".xls":
        import xlrd
        book = xlrd.open_workbook(file_contents=data)
        values = []
        for sheet in book.sheets():
            for row_idx in range(sheet.nrows):
                cells = [str(sheet.cell_value(row_idx, col)).strip() for col in range(sheet.ncols)
                         if str(sheet.cell_value(row_idx, col)).strip()]
                if cells:
                    values.append(" ".join(cells))
        return "\n".join(values)
    if ext == ".docx":
        from docx import Document
        doc = Document(_io.BytesIO(data))
        values = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                values.append(" ".join(cell.text.strip() for cell in row.cells if cell.text.strip()))
        return "\n".join(values)
    if ext == ".pdf":
        from pypdf import PdfReader
        reader = PdfReader(_io.BytesIO(data))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    raise ValueError("Format dokumen tidak didukung. Gunakan XLSX, XLS, CSV, TXT, DOCX, atau PDF.")


def normalize_phone_for_validation(phone: str) -> str:
    """Normalize Indonesian 628... to 08... for prefix checks, preserving local format internally."""
    phone = re.sub(r"\D", "", str(phone))
    if phone.startswith("628"):
        return "0" + phone[2:]
    return phone


def parse_member_list_line(line: str) -> tuple[str, str] | None:
    """Parse nomor HP 08/628 + 4 digit ICCID; separators: space, #, comma, slash."""
    match = re.fullmatch(r"((?:08|628)\d{8,11})[\s#,/]+(\d{4})(?:\s*[✅☑✔️]+)?", line.strip())
    if not match:
        return None
    return normalize_phone_for_validation(match.group(1)), match.group(2)


async def receive_admin_rejection_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    msg = update.effective_message
    user = update.effective_user
    member_id = context.user_data.get("reject_order_member")
    if msg is None or user is None or user.id not in ADMIN_IDS or member_id is None:
        return False
    reason = (msg.text or "").strip()
    if not reason:
        await msg.reply_text("Keterangan penolakan tidak boleh kosong. Kirim alasan penolakan atau /batal.", reply_markup=cancel_keyboard())
        return True
    order = PENDING_STAGE8_ORDERS.get(int(member_id))
    context.user_data.pop("reject_order_member", None)
    if not order:
        await msg.reply_text("Order sudah tidak tersedia atau telah diproses.")
        return True
    import sqlite3
    with db_connect() as conn:
        conn.execute("INSERT INTO order_audit(order_ref,member_id,actor_id,action,detail) VALUES(?,?,?,'REJECT',?)",
                     (str(order.get("order_ref", "")), int(member_id), int(user.id), reason[:500]))
    notice = None
    try:
        notice = await context.bot.send_message(
            chat_id=int(member_id),
            text=f"❌ ORDER DITOLAK\n\nID Order: {str(order.get('order_ref',''))[:12]}\nAlasan: {reason}\n\nSaldo order yang belum digunakan tidak dipotong. Hubungi admin jika memerlukan penjelasan."
        )
    except Exception:
        logger.exception("Gagal mengirim pemberitahuan penolakan kepada member %s", member_id)
    # Best-effort cleanup: user list source + bot order cards in admin chats.
    source_id = int(order.get("source_message_id", 0) or 0)
    if source_id:
        try: await safe_delete_message(context.bot,chat_id=int(member_id), message_id=source_id)
        except Exception: logger.info("Pesan list member %s tidak dapat dihapus.", member_id)
    for item in order.get("admin_message_ids", []):
        try: await safe_delete_message(context.bot,chat_id=int(item["chat_id"]), message_id=int(item["message_id"]))
        except Exception: logger.info("Pesan order admin tidak dapat dihapus: %s", item)
    # Keep the rejection notice briefly so the member can read the reason, then remove it.
    if notice is not None and context.job_queue:
        context.job_queue.run_once(
            delete_message_job, when=30,
            data={"chat_id": int(member_id), "message_id": int(notice.message_id)},
            name=f"delete_reject_{notice.message_id}",
        )
    elif notice is not None:
        try: await notice.delete()
        except Exception: pass
    mark_order_queue_closed(str(order.get("order_ref") or ""), "REJECTED")
    PENDING_STAGE8_ORDERS.pop(int(member_id), None)
    persist_pending("order", int(member_id), None)
    remove_stage8_draft(int(member_id))
    release_order_claim(int(member_id))
    prompt_id = context.user_data.pop("reject_prompt_message_id", None)
    for message_id in (prompt_id, msg.message_id):
        if message_id:
            try: await safe_delete_message(context.bot,chat_id=msg.chat_id, message_id=int(message_id))
            except Exception: logger.info("Pesan input alasan admin tidak dapat dihapus otomatis.")
    admin_ack = await msg.reply_text("Penolakan dicatat. Pesan terkait dibersihkan sejauh diizinkan Telegram.")
    if context.job_queue:
        context.job_queue.run_once(delete_message_job, when=15,
            data={"chat_id": int(admin_ack.chat_id), "message_id": int(admin_ack.message_id)},
            name=f"delete_reject_admin_{admin_ack.message_id}")
    else:
        try: await admin_ack.delete()
        except Exception: pass
    return True


async def delete_message_job(context: ContextTypes.DEFAULT_TYPE) -> None:
    data = context.job.data or {}
    try:
        await safe_delete_message(context.bot,chat_id=data["chat_id"], message_id=data["message_id"])
    except Exception:
        logger.info("Pesan penolakan tidak dapat dihapus otomatis: %s", data)


async def receive_special_promo_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Save an admin-supplied poster and its caption as one special-promo media item."""
    message = update.effective_message
    user = update.effective_user
    if not message or not user or not context.user_data.get("awaiting_special_promo_photo"):
        return False
    if user.id not in ADMIN_IDS or not message.chat or message.chat.type != "private":
        return False
    if not message.photo:
        await message.reply_text("⚠️ Promo khusus wajib berupa FOTO/POSTER. Kirim foto beserta caption dalam satu pesan.")
        return True
    caption = (message.caption or "").strip()
    if not caption:
        await message.reply_text("⚠️ Caption promo wajib disertakan bersama foto. Kirim ulang foto dengan caption maksimal 900 karakter.")
        return True
    if len(caption) > 900:
        await message.reply_text("⚠️ Caption terlalu panjang. Maksimal 900 karakter. Kirim ulang foto dengan caption yang lebih singkat.")
        return True
    file_id = message.photo[-1].file_id
    set_setting("special_promo_photo_file_id", file_id)
    set_setting("special_promo_text", caption)
    set_setting("special_promo_enabled", "1")
    input_mode = context.user_data.pop("special_promo_input_mode", "edit")
    context.user_data.pop("awaiting_special_promo_photo", None)
    set_setting("group_rotation_last_type", "gif")
    await post_special_group_promo(context)
    action_label = "dibuat" if input_mode == "create" else "diperbarui"
    await message.reply_text(
        f"✅ Promo khusus berhasil {action_label}. Foto dan caption tersimpan sebagai satu konten dan sudah diproses untuk grup.\n"
        "Promo hanya ditampilkan selama promo provider masih aktif; rotasi dengan GIF setiap 1 menit. "
        "Pesan promo khusus dihapus otomatis setelah 1 menit.",
        reply_markup=admin_main_keyboard(),
    )
    return True



async def receive_admin_member_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    msg = update.effective_message
    user = update.effective_user
    if not context.user_data.get("admin_member_search_waiting") or not msg or not user or user.id not in ADMIN_IDS or msg.chat.type != "private":
        return False
    raw = (msg.text or "").strip()
    if raw.lower() in {"/batal", "batal", "cancel"}:
        context.user_data.pop("admin_member_search_waiting", None)
        await msg.reply_text("Pencarian member dibatalkan.")
        return True
    import sqlite3
    term = raw.lstrip("@").strip()
    with db_connect() as conn:
        if term.isdigit():
            rows = conn.execute("SELECT d.user_id,d.full_name,d.username,COALESCE(b.balance,0) FROM member_directory d LEFT JOIN member_balances b ON b.user_id=d.user_id WHERE d.user_id=? LIMIT 10", (int(term),)).fetchall()
        else:
            like = "%" + term.replace("%", "")[:80] + "%"
            rows = conn.execute("SELECT d.user_id,d.full_name,d.username,COALESCE(b.balance,0) FROM member_directory d LEFT JOIN member_balances b ON b.user_id=d.user_id WHERE d.full_name LIKE ? OR d.username LIKE ? ORDER BY d.updated_at DESC LIMIT 15", (like, like)).fetchall()
    context.user_data.pop("admin_member_search_waiting", None)
    if not rows:
        await msg.reply_text("Member belum ditemukan. Nama dan username tersimpan setelah member berinteraksi dengan bot.")
        return True
    lines = ["🔎 HASIL PENCARIAN MEMBER", "━━━━━━━━━━━━━━━━━━"]
    for mid, name, username, balance in rows:
        lines.append(f"\n👤 {html.escape(name or 'Member')}\n🆔 <code>{mid}</code>\nUsername: @{html.escape(username) if username else '-'}\n💰 Saldo: {rupiah(int(balance))}")
    await msg.reply_text("\n".join(lines), parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("💰 SALDO MEMBER", callback_data="admin:balance")],[InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")]]))
    return True


async def receive_ai_design_prompt(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Handle an admin-only AI copy prompt before the ordinary text/order handlers."""
    if not context.user_data.get("awaiting_ai_design_prompt"):
        return False
    message, user, chat = update.effective_message, update.effective_user, update.effective_chat
    if not message or not user or not chat or user.id not in ADMIN_IDS or chat.type != "private":
        return False
    instruction = (message.text or "").strip()
    if not instruction or instruction.startswith("/"):
        await message.reply_text("Kirim arahan teks biasa, atau gunakan /batal untuk membatalkan.")
        return True
    if len(instruction) > 800:
        await message.reply_text("Arahan maksimal 800 karakter. Ringkas arahan lalu kirim ulang.")
        return True
    slot = context.user_data.get("ai_design_slot")
    if slot not in AI_COPY_SLOTS:
        context.user_data.pop("awaiting_ai_design_prompt", None)
        await message.reply_text("Area teks tidak ditemukan. Buka ulang menu AI DESIGN.")
        return True
    if not OPENAI_API_KEY:
        context.user_data.pop("awaiting_ai_design_prompt", None)
        await message.reply_text(
            "⚠️ AI BELUM TERHUBUNG\nFitur ini memerlukan OPENAI_API_KEY pada Environment Variables Railway. "
            "Jangan kirim API key ke chat bot. Tambahkan key melalui pengaturan Variables Railway, "
            "lalu lakukan redeploy. Setelah itu buka kembali AI DESIGN."
        )
        return True
    context.user_data["awaiting_ai_design_prompt"] = False
    status = await message.reply_text("🤖 AI sedang menyusun draf teks…")
    try:
        generated = await generate_ai_copy(slot, instruction)
    except Exception as exc:
        logger.exception("AI menu text generation failed for admin %s.", user.id)
        await status.edit_text(f"❌ AI belum berhasil membuat draf. {str(exc)}\nCoba lagi dengan arahan lebih sederhana atau ketik /batal.")
        context.user_data["awaiting_ai_design_prompt"] = True
        return True
    context.user_data["ai_design_draft"] = {"slot": slot, "text": generated}
    preview = (
        f"🧾 PRATINJAU TEKS AI — {AI_COPY_SLOTS[slot]['label']}\n━━━━━━━━━━━━━━━━━━\n"
        f"{generated}\n\nPeriksa kembali ejaan dan isi. Teks belum diterapkan sampai Anda menekan SIMPAN."
    )
    await status.edit_text(
        preview,
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("✅ SIMPAN & TERAPKAN", callback_data="admin:ai_design_save")],
            [InlineKeyboardButton("🔄 BUAT ULANG", callback_data="admin:ai_design_retry")],
            [InlineKeyboardButton("❌ BATALKAN", callback_data="admin:ai_design_cancel")],
        ]),
    )
    return True


async def receive_number_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if await maybe_answer_group_question(update, context):
        return
    if await receive_ai_repair_prompt(update, context):
        return
    if await receive_ai_design_prompt(update, context):
        return
    if await receive_admin_group_notice(update, context):
        return
    if await receive_admin_member_search(update, context):
        return
    if await receive_member_reward_input(update, context):
        return
    if await receive_emergency_reason(update, context):
        return
    if await receive_provider_status_note(update, context):
        return
    if await receive_provider_promo_input(update, context):
        return
    if await receive_admin_rejection_text(update, context):
        return
    if await receive_stage8_admin_text(update, context):
        return
    if await receive_price_input(update, context):
        return
    if await receive_admin_wallet_adjust(update, context):
        return
    if await receive_admin_amount(update, context):
        return
    message = update.effective_message
    if message is None:
        return
    if context.user_data.get("awaiting_standalone_topup_amount") and update.effective_user.id not in ADMIN_IDS:
        raw_amount = (message.text or "").strip().replace(".", "").replace(",", "")
        if not raw_amount.isdigit() or not (1000 <= int(raw_amount) <= 100000000):
            await message.reply_text("Nominal top up tidak valid. Kirim angka Rp1.000 sampai Rp100.000.000, atau tekan Batal.", reply_markup=cancel_keyboard())
            return
        amount = int(raw_amount)
        context.user_data["standalone_topup_requested"] = amount
        context.user_data["awaiting_standalone_topup_amount"] = False
        context.user_data["awaiting_transfer_proof"] = True
        context.user_data["payment_kind"] = "standalone_topup"
        context.user_data["payment_total"] = amount
        context.user_data["minimum_topup_required"] = amount
        caption = (f"💳 <b>TOP UP SALDO BIOMETRIK DSE</b>\n\nNominal: <b>Rp{amount:,}</b>\n".replace(",", ".") + f"\nDANA: <code>{DANA_NUMBER}</code>\nQRIS: scan gambar QRIS DSE STORE.\n\nSetelah transfer, kirim FOTO bukti pembayaran di chat ini. Saldo masuk setelah diverifikasi admin.")
        if QRIS_PATH.is_file():
            with QRIS_PATH.open("rb") as qris:
                await message.reply_photo(photo=qris, caption=caption, parse_mode=ParseMode.HTML, reply_markup=cancel_keyboard())
        else:
            await message.reply_text(caption, parse_mode=ParseMode.HTML, reply_markup=cancel_keyboard())
        return
    if not context.user_data.get("awaiting_number_list"):
        return

    # Mengirim teks/dokumen LIST dianggap menyelesaikan tahap tutorial.
    await clear_member_tutorial_notification(context, update.effective_user.id)
    raw = (message.text or "").strip()
    progress = None
    # Beri respons langsung untuk daftar teks maupun dokumen agar member tidak menunggu tanpa kabar.
    if raw and not message.document:
        try:
            progress = await message.reply_text(
                "⏳ <b>LIST SEDANG DIPROSES</b>\n\nBIOMETRIK DSE sedang membaca dan memeriksa daftar Anda. Mohon tunggu...",
                parse_mode=ParseMode.HTML,
                reply_markup=cancel_keyboard(),
            )
        except Exception as exc:
            # Gangguan koneksi Telegram saat mengirim pesan progres tidak boleh
            # menghentikan validasi LIST; lanjutkan pemrosesan dan kirim hasil di akhir.
            logger.warning("Gagal mengirim pesan progres LIST; validasi tetap dilanjutkan: %s", exc)
            progress = None
    if message.document:
        filename = message.document.file_name or "dokumen"
        allowed = {".xlsx", ".csv", ".txt", ".docx", ".pdf"}
        if Path(filename).suffix.lower() not in allowed:
            await message.reply_text("Format tidak didukung. Kirim XLSX, CSV, TXT, DOCX, atau PDF.", reply_markup=cancel_keyboard())
            return
        progress = await message.reply_text("⏳ <b>LIST SEDANG DIPROSES</b>\n\nMohon tunggu, BIOMETRIK DSE sedang membaca dokumen Anda...", parse_mode=ParseMode.HTML, reply_markup=cancel_keyboard())
        try:
            file_obj = await message.document.get_file()
            payload = bytes(await file_obj.download_as_bytearray())
            if len(payload) > 15 * 1024 * 1024:
                raise ValueError("Ukuran dokumen melebihi batas 15 MB.")
            raw = await asyncio.to_thread(extract_document_text, filename, payload)
            if not raw.strip():
                raise ValueError("Dokumen kosong atau teks tidak dapat dibaca. Pastikan PDF bukan hasil scan gambar.")
            await progress.edit_text("✅ Dokumen terbaca. Melanjutkan validasi daftar...", reply_markup=cancel_keyboard())
        except Exception as exc:
            logger.exception("Gagal membaca dokumen daftar")
            await progress.edit_text(f"❌ Dokumen gagal dibaca: {str(exc)[:500]}", reply_markup=cancel_keyboard())
            return
    if not raw:
        return

    import re
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    parsed = []
    errors = []
    seen = set()
    selected = context.user_data.get("selected_providers", [])

    if len(lines) < 3:
        error_text = (
            "⚠️ <b>JUMLAH NOMOR BELUM CUKUP</b>\n\n"
            f"Anda mengirim <b>{len(lines)}</b> nomor. Minimal <b>3 nomor</b> dalam satu pesan.\n"
            "Silakan edit daftar dan kirim ulang.\n\n"
            "Format: <code>nomorHP spasi 4digitICCID</code>"
        )
        if progress:
            await progress.edit_text(error_text, parse_mode=ParseMode.HTML, reply_markup=cancel_keyboard())
        else:
            await message.reply_text(error_text, parse_mode=ParseMode.HTML, reply_markup=cancel_keyboard())
        return

    for line_no, line in enumerate(lines, start=1):
        parsed_line = parse_member_list_line(line)
        if not parsed_line:
            errors.append(f"Baris {line_no}: format tidak sesuai. Gunakan nomor 08/628 lalu spasi, #, koma, atau / dan 4 digit ICCID.")
            continue
        phone, iccid4 = parsed_line
        if phone in seen:
            errors.append(f"Baris {line_no}: nomor duplikat ({phone}).")
            continue
        seen.add(phone)

        matched_provider = next(
            (key for key, prefixes in PROVIDER_PREFIXES.items() if phone.startswith(prefixes)),
            None,
        )
        if matched_provider is None:
            errors.append(f"Baris {line_no}: prefix nomor {phone} tidak dikenali.")
            continue
        if matched_provider not in selected:
            expected = ", ".join(PROVIDERS[key][0] for key in selected)
            errors.append(
                f"Baris {line_no}: {phone} terdeteksi {PROVIDERS[matched_provider][0]}, "
                f"bukan provider pilihan ({expected})."
            )
            continue
        parsed.append((phone, iccid4))

    if errors or len(parsed) < 3:
        detail = "\n".join(errors) if errors else "Jumlah nomor valid kurang dari 3."
        error_text = (
            "⚠️ <b>LIST PERLU DIEDIT</b>\n\n"
            f"{detail}\n\n"
            "<b><i>Silakan perbaiki daftar lalu kirim ulang minimal 3 nomor.</i></b>\n"
            "<i>Format: <code>nomorHP spasi 4digitICCID</code>, satu nomor per baris.</i>"
        )
        if progress:
            await progress.edit_text(error_text[:4000], parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✏️ PERBAIKI LIST", callback_data="list:edit")],[InlineKeyboardButton("❌ BATAL", callback_data="list:cancel")]]))
        else:
            await message.reply_text(error_text[:4000], parse_mode=ParseMode.HTML, reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("✏️ PERBAIKI LIST", callback_data="list:edit")],[InlineKeyboardButton("❌ BATAL", callback_data="list:cancel")]]))
        return

    # Hitung jumlah per provider dari prefix yang terdeteksi, lalu kalikan tarif.
    counts = {key: 0 for key in selected}
    for phone, _iccid4 in parsed:
        detected = next(
            (key for key, prefixes in PROVIDER_PREFIXES.items() if phone.startswith(prefixes)),
            None,
        )
        if detected in counts:
            counts[detected] += 1

    qty_total = sum(counts.values())
    if context.user_data.get("vip_requested") and qty_total < 50:
        rejection = await message.reply_text(
            "🚫 <b>LIST PROMO VIP DITOLAK</b>\n\n"
            f"Jumlah list Anda: <b>{qty_total} PCS</b>.\n"
            "Minimal PROMO VIP adalah <b>50 PCS dalam satu list</b>.\n"
            "Silakan kirim ulang list minimal 50 PCS atau tekan BATAL.",
            parse_mode=ParseMode.HTML, reply_markup=cancel_keyboard()
        )
        await asyncio.sleep(10)
        for item in (rejection, message):
            try:
                await item.delete()
            except Exception:
                logger.info("Tidak dapat menghapus pesan penolakan/list; periksa izin Telegram.")
        return
    promo_id = context.user_data.get("active_provider_promo_id")
    promo_record = get_provider_promo(int(promo_id)) if promo_id else None
    if promo_id and not provider_promo_is_current(promo_record):
        context.user_data.pop("active_provider_promo_id", None)
        context.user_data.pop("active_provider_promo_price", None)
        context.user_data.pop("active_provider_promo_min_qty", None)
        expired_text = "⚠️ <b>PROMO SUDAH TIDAK AKTIF</b>\n\nPromo berakhir atau dinonaktifkan sebelum LIST dikirim. Silakan pilih promo yang masih aktif dari PANEL PROMO grup."
        if progress:
            await progress.edit_text(expired_text, parse_mode=ParseMode.HTML)
        else:
            await message.reply_text(expired_text, parse_mode=ParseMode.HTML)
        context.user_data["awaiting_number_list"] = False
        return

    vip_applied = bool(context.user_data.get("vip_requested")) and qty_total >= 50
    if promo_record:
        promo_provider = str(promo_record["provider_key"])
        promo_min_qty = int(promo_record["min_qty"])
        promo_qty = int(counts.get(promo_provider, 0))
        if promo_qty < promo_min_qty:
            rejection = await message.reply_text(
                "🚫 <b>MINIMAL PROMO BELUM TERCAPAI</b>\n\n"
                f"Jumlah {html.escape(PROVIDERS[promo_provider][0])}: <b>{promo_qty} PCS</b>\n"
                f"Minimal promo: <b>{promo_min_qty} PCS</b>\n"
                "Silakan kirim ulang LIST dengan jumlah yang memenuhi minimal promo.",
                parse_mode=ParseMode.HTML, reply_markup=cancel_keyboard()
            )
            await asyncio.sleep(8)
            try:
                await rejection.delete()
            except Exception:
                pass
            return
        vip_applied = False
        active_prices = {key: (int(promo_record["price"]) if key == promo_provider else get_price(key, False)) for key in selected}
    else:
        active_prices = {key: get_price(key, vip_applied) for key in selected}
    total = sum(counts[key] * active_prices[key] for key in counts)
    summary = "\n".join(
        f"• {PROVIDERS[key][0]}: <b>{counts[key]} nomor × Rp{active_prices[key]:,}/PCS</b>".replace(",", ".")
        for key in selected if counts[key]
    )
    if promo_record:
        summary += f"\n🎁 <b>HARGA PROMO AKTIF</b> — minimal {int(promo_record['min_qty'])} PCS"
    elif context.user_data.get("vip_requested") and not vip_applied:
        summary += f"\n\n<i>Order baru {qty_total} PCS; minimal 50 PCS untuk harga VIP. Tarif normal digunakan.</i>"

    context.user_data["submitted_number_list"] = parsed
    context.user_data["provider_counts"] = counts
    context.user_data["payment_total"] = total
    context.user_data["awaiting_number_list"] = False

    member_id = update.effective_user.id
    member_balance = get_balance(member_id)
    minimum_half = (total + 1) // 2
    minimum_topup = max(0, minimum_half - member_balance)
    remaining = max(0, total - member_balance)
    context.user_data["minimum_topup_required"] = minimum_topup
    order_record = {
        "name": update.effective_user.full_name,
        "number_list": parsed,
        "providers": list(selected),
        "total": total,
        "balance": member_balance,
        "remaining": remaining,
        "vip": vip_applied,
        "prices": dict(active_prices),
        "quantity": qty_total,
        "provider_counts": dict(counts),
        "provider_summary": summary,
        "minimum_dp": (total + 1) // 2,
        "promo_id": int(promo_record["id"]) if promo_record else None,
        "promo_provider": str(promo_record["provider_key"]) if promo_record else None,
        "promo_min_qty": int(promo_record["min_qty"]) if promo_record else None,
        "order_ref": uuid.uuid4().hex,
        "source_message_id": int(message.message_id),
    }
    context.user_data["vip_requested"] = False
    context.user_data.pop("active_provider_promo_id", None)
    context.user_data.pop("active_provider_promo_price", None)
    context.user_data.pop("active_provider_promo_min_qty", None)
    context.user_data["stage5_order"] = order_record

    await submit_validated_list(update, context)


async def submit_validated_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    order_record = context.user_data.get("stage5_order")
    message = update.effective_message
    user = update.effective_user
    if not order_record or message is None or user is None:
        if message:
            await message.reply_text("Draf LIST tidak ditemukan. Silakan kirim ulang LIST.")
        return
    member_id = int(user.id)
    outstanding_due = get_member_outstanding_due(member_id)
    if outstanding_due > 0:
        await message.reply_text(
            f"⚠️ ORDER BARU DIKUNCI\nTagihan sebelumnya belum lunas: {rupiah(outstanding_due)}. Silakan lunasi terlebih dahulu.",
            reply_markup=cancel_keyboard(),
        )
        return
    if member_has_pending_order(member_id):
        await message.reply_text(
            "⚠️ Anda masih memiliki order atau DP yang menunggu penyelesaian. Selesaikan dahulu sebelum membuat order baru.",
            reply_markup=cancel_keyboard(),
        )
        return
    if emergency_active() or any(provider_status(k) != "normal" for k in order_record.get("providers", [])):
        await message.reply_text(
            "⚠️ Order belum dapat diteruskan karena MODE DARURAT aktif atau provider mengalami gangguan. Silakan coba kembali nanti.",
            reply_markup=cancel_keyboard(),
        )
        return

    total = int(order_record.get("total", 0))
    member_balance = get_balance(member_id)
    minimum_dp = (total + 1) // 2
    minimum_topup = max(0, minimum_dp - member_balance)
    remaining = max(0, total - member_balance)
    order_record["minimum_dp"] = minimum_dp
    order_record["balance"] = member_balance
    order_record["remaining"] = remaining
    context.user_data["minimum_topup_required"] = minimum_topup
    context.user_data["awaiting_list_review"] = False
    context.user_data["awaiting_number_list"] = False

    provider_summary = str(order_record.get("provider_summary") or "Tarif provider sudah dihitung.")
    recap = (
        "📋 <b>REKAP ORDER BIOMETRIK DSE</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"Referensi: <code>{html.escape(str(order_record.get('order_ref') or '-'))}</code>\n"
        f"Provider:\n{provider_summary}\n"
        f"Jumlah nomor: <b>{int(order_record.get('quantity') or len(order_record.get('number_list', [])))} PCS</b>\n"
        f"Total biaya: <b>{rupiah(total)}</b>\n"
        f"Saldo tersedia: <b>{rupiah(member_balance)}</b>\n"
        f"Minimal pembayaran awal 50%: <b>{rupiah(minimum_dp)}</b>\n"
    )
    if member_balance < minimum_dp:
        context.user_data["awaiting_payment"] = True
        context.user_data["payment_kind"] = "order_dp"
        context.user_data["awaiting_transfer_proof"] = False
        await message.reply_text(
            recap
            + f"Masih perlu dibayar: <b>{rupiah(minimum_topup)}</b>\n\n"
            "💳 Silakan tekan <b>TOP UP SEKARANG</b>, bayar minimal kekurangan tersebut melalui DANA/QRIS, lalu kirim foto bukti pembayaran. "
            "Admin akan memeriksa bukti. Setelah DP disetujui, admin mengonfirmasi proses sebelum LIST masuk antrean.",
            parse_mode=ParseMode.HTML,
            reply_markup=topup_keyboard(),
        )
        return

    queued_for_confirmation = await dispatch_order_to_admin(
        update.get_bot(), member_id, order_record, member_balance, total, remaining
    )
    if queued_for_confirmation:
        await message.reply_text(
            recap
            + "✅ <b>DP 50% SUDAH TERPENUHI</b>\n"
            "Status: <b>MENUNGGU KONFIRMASI PROSES DARI ADMIN</b>\n"
            "LIST belum masuk antrean. Antrean baru dimulai setelah admin menekan KONFIRMASI PROSES.",
            parse_mode=ParseMode.HTML,
        )
        context.user_data.pop("stage5_order", None)
        context.user_data.pop("submitted_number_list", None)
    else:
        await message.reply_text(
            "⚠️ <b>ORDER BELUM DITERUSKAN</b>\n"
            "Saldo tidak dipotong. Periksa status provider atau hubungi admin.",
            parse_mode=ParseMode.HTML,
            reply_markup=cancel_keyboard(),
        )




async def list_review_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or q.message is None:
        return
    if q.message.chat.type != "private" or q.from_user.id != q.message.chat_id:
        await q.answer("Gunakan chat pribadi.", show_alert=True); return
    await q.answer()
    await clear_member_notification(context, q.from_user.id)
    action = q.data.split(":",1)[1]
    if action == "edit":
        context.user_data["awaiting_number_list"] = True
        context.user_data["awaiting_list_review"] = False
        context.user_data.pop("stage5_order", None)
        await q.message.reply_text("✏️ Kirim ulang seluruh list yang sudah diperbaiki. Format: nomorHP spasi 4 digit ICCID, satu nomor per baris.", reply_markup=cancel_keyboard())
    elif action == "send":
        if not context.user_data.get("awaiting_list_review"):
            await q.answer("List tidak sedang menunggu konfirmasi.", show_alert=True); return
        await submit_validated_list(update, context)
    elif action == "cancel":
        for key in ("awaiting_number_list","awaiting_list_review","stage5_order","submitted_number_list","provider_counts","payment_total","awaiting_payment"):
            context.user_data.pop(key,None)
        await q.message.reply_text("❌ Pengiriman list dibatalkan. Tidak ada saldo yang dipotong.")



async def send_processing_status(context: ContextTypes.DEFAULT_TYPE, member_id: int, remaining: int | None = None) -> None:
    """Kirim GIF proses ke chat pribadi member; hormati batas kirim Telegram dan cache file_id."""
    import asyncio

    gif_path = BASE_DIR / "ORDERAN DIPROSES.gif"
    caption = (
        "💎 <b>MOHON TUNGGU</b>\n"
        "<b>ORDERAN ANDA SEDANG DALAM PROSES</b>"
    )
    if not gif_path.is_file():
        logger.error("GIF status proses tidak ditemukan: %s", gif_path)
        raise FileNotFoundError(f"File GIF tidak ditemukan: {gif_path.name}")

    cache_key = "processing_status_animation_file_id"
    animation_file_id = get_setting(cache_key, "")
    for attempt in range(1, 4):
        try:
            if animation_file_id:
                sent = await context.bot.send_animation(
                    chat_id=int(member_id),
                    animation=animation_file_id,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                )
            else:
                with gif_path.open("rb") as gif_file:
                    sent = await context.bot.send_animation(
                        chat_id=int(member_id),
                        animation=gif_file,
                        caption=caption,
                        parse_mode=ParseMode.HTML,
                    )
            animation = getattr(sent, "animation", None)
            new_file_id = getattr(animation, "file_id", None)
            if new_file_id:
                set_setting(cache_key, new_file_id)
            logger.info("GIF status proses berhasil dikirim ke member %s (attempt=%s).", member_id, attempt)
            return
        except Exception as exc:
            retry_after = getattr(exc, "retry_after", None)
            if retry_after is None or attempt >= 3:
                raise
            wait_seconds = max(1, int(retry_after) + 1)
            logger.warning(
                "Telegram membatasi pengiriman GIF proses ke member %s; coba ulang dalam %s detik (attempt=%s/3).",
                member_id, wait_seconds, attempt,
            )
            await asyncio.sleep(wait_seconds)

async def dispatch_order_to_admin(bot, member_id: int, record: dict, balance: int, total: int, remaining: int) -> bool:
    """Kirim rekap dan seluruh list ke admin; saldo belum dipotong di tahap ini."""
    unavailable = [key for key in record.get("providers", []) if key in PROVIDERS and provider_status(key) != "normal"]
    if emergency_active() or unavailable:
        reason = "MODE DARURAT aktif" if emergency_active() else "provider sedang gangguan/maintenance: " + ", ".join(PROVIDERS[k][0] for k in unavailable)
        try:
            await bot.send_message(chat_id=member_id, text=f"⚠️ ORDER BELUM DITERUSKAN\n{reason}. Pesanan yang belum dikerjakan dibatalkan. Saldo Anda tidak dipotong dan tetap tersedia di dompet BIOMETRIK DSE.")
        except Exception:
            logger.exception("Gagal memberi tahu member %s tentang order yang tidak dapat diteruskan", member_id)
        return
    if not ADMIN_IDS:
        logger.error("ADMIN_IDS kosong; order %s belum dapat dikirim ke admin", member_id)
        return
    rows = record.get("number_list", [])
    providers = record.get("providers", [])
    existing = PENDING_STAGE8_ORDERS.get(int(member_id))
    if existing:
        # Never overwrite a member's unfinished order.
        await bot.send_message(chat_id=member_id, text="⚠️ Anda masih memiliki order yang belum selesai. Selesaikan atau minta admin membatalkannya sebelum membuat order baru.")
        return False
    PENDING_STAGE8_ORDERS[member_id] = {
        "name": record.get("name", "Member"),
        "number_list": rows,
        "providers": providers,
        "total": int(total),
        "balance": int(balance),
        "remaining": int(remaining),
        "vip": bool(record.get("vip", False)),
        "prices": dict(record.get("prices", {})),
        "quantity": int(record.get("quantity", len(rows))),
        "promo_id": record.get("promo_id"),
        "promo_provider": record.get("promo_provider"),
        "promo_min_qty": record.get("promo_min_qty"),
        "order_ref": str(record.get("order_ref") or uuid.uuid4().hex),
        "processing_notified": False,
        "status": "AWAITING_ADMIN_CONFIRMATION",
        "minimum_dp": int(record.get("minimum_dp") or ((int(total) + 1) // 2)),
        "submitted_at": now_jakarta_iso(),
        "queue_started_at": None,
        "member_source_chat_id": int(member_id),
        "source_message_id": int(record.get("source_message_id", 0) or 0),
        "admin_message_ids": [],
    }
    # Queue timestamp and order_queue row are created only after an admin confirms processing.
    persist_pending("order", member_id, PENDING_STAGE8_ORDERS[member_id])
    provider_text = ", ".join(PROVIDERS[k][0] for k in providers if k in PROVIDERS) or "-"
    list_text = "\n".join(f"{i}. {phone} {iccid4}" for i, (phone, iccid4) in enumerate(rows, 1))
    caption = (
        "📥 <b>PENGAJUAN ORDER BIOMETRIK DSE</b>\n\n"
        f"Member: {record.get('name', 'Member')}\n"
        f"Telegram ID: <code>{member_id}</code>\n"
        f"Provider: {provider_text}\n"
        f"Jumlah nomor: <b>{len(rows)}</b>\n" +
        ("👑 <b>HARGA VIP AKTIF</b>\n" if record.get("vip") else "") +
        (f"🎁 <b>PROMO PROVIDER AKTIF</b> — {html.escape(PROVIDERS.get(record.get('promo_provider'), ('-',))[0])}\n" if record.get("promo_id") else "") +
        f"Total order: <b>Rp{total:,}</b>\n".replace(",", ".") +
        f"Saldo member saat pengajuan: <b>Rp{balance:,}</b>\n".replace(",", ".") +
        f"Minimal DP 50%: <b>{rupiah(int(record.get('minimum_dp') or ((int(total)+1)//2)))}</b>\n" +
        f"Sisa pembayaran: <b>Rp{remaining:,}</b>\n".replace(",", ".") +
        "Status: MENUNGGU KONFIRMASI PROSES ADMIN\n\n" +
        "<b>LIST MEMBER:</b>\n" + (list_text[:3000] if list_text else "List tidak tersedia")
    )
    # Seluruh tindakan order dilakukan langsung dari kartu notifikasi privat admin,
    # bukan melalui navigasi PANEL ADMIN.
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ KONFIRMASI PROSES & MASUKKAN ANTREAN", callback_data=f"stage5:confirm:{member_id}")],
        [InlineKeyboardButton("❌ TOLAK ORDER", callback_data=f"stage5:reject:{member_id}")],
        [InlineKeyboardButton("📋 SALIN LIST BERSIH", callback_data=f"stage5:copy:{member_id}")],
    ])
    sent_admins = 0
    for admin_id in ADMIN_IDS:
        try:
            sent_msg = await safe_send_message(bot, chat_id=admin_id, text=caption, parse_mode=ParseMode.HTML,
                                               reply_markup=keyboard)
            if sent_msg is not None:
                PENDING_STAGE8_ORDERS[member_id].setdefault("admin_message_ids", []).append(
                    {"chat_id": int(admin_id), "message_id": int(sent_msg.message_id)}
                )
                persist_pending("order", member_id, PENDING_STAGE8_ORDERS[member_id])
            sent_admins += 1
        except Exception:
            logger.exception("Gagal mengirim pengajuan order ke admin %s", admin_id)
    if sent_admins == 0:
        # Keep the durable queue; inform member that the admin notification needs retry.
        await bot.send_message(chat_id=member_id, text="⚠️ Order tersimpan, tetapi notifikasi admin gagal dikirim. Silakan hubungi admin; saldo belum dipotong.")
        return False
    return True


async def remove_clicked_admin_notification(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Remove one-shot private admin notification cards after any action button is used."""
    query = update.callback_query
    if not query or not query.data or not query.message:
        return
    if query.from_user.id not in ADMIN_IDS or query.message.chat.type != "private":
        return
    data = str(query.data)
    # These prefixes are only the actionable notification cards for an order,
    # result recap, or payment proof. Admin navigation panels stay persistent.
    one_shot = (
        data.startswith("stage5:"),
        data.startswith("stage6:amount:"),
        data.startswith("stage6:approve:"),
        data.startswith("stage6:reject:"),
        data.startswith("stage8:send:"),
        data.startswith("stage8:cancel:"),
        data.startswith("stage8:inputall:"),
        data.startswith("stage8:allok:"),
        data.startswith("stage8:allfail:"),
        data.startswith("stage8:preview:"),
        data.startswith("stage8:copy:"),
        data.startswith("stage8:history:"),
        data.startswith("stage8:resend:"),
    )
    if not any(one_shot):
        return
    try:
        await query.message.delete()
    except Exception as exc:
        logger.info(
            "Notifikasi admin sudah diproses; gagal menghapus pesan %s: %s",
            getattr(query.message, "message_id", None), exc,
        )


async def stage5_admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None or not query.data:
        return
    if query.from_user.id not in ADMIN_IDS or not query.message or query.message.chat.type != "private":
        logger.warning(
            "Callback order ditolak: user_id=%s chat_id=%s ADMIN_IDS=%s data=%s",
            query.from_user.id, getattr(query.message, "chat_id", None), sorted(ADMIN_IDS), query.data,
        )
        await query.answer("Tindakan order hanya tersedia dari notifikasi pribadi admin.", show_alert=True)
        return
    # Ack segera agar Telegram tidak membiarkan tombol terlihat macet.
    await query.answer()
    try:
        _, action, raw_member_id = query.data.split(":", 2)
        member_id = int(raw_member_id)
    except (ValueError, TypeError):
        logger.exception("Callback order admin tidak valid: %r", query.data)
        await query.message.reply_text("⚠️ Tombol order tidak valid. Gunakan notifikasi order terbaru dari bot.")
        return
    if action == "reject":
        if member_id not in PENDING_STAGE8_ORDERS:
            await query.message.reply_text("Order tidak tersedia atau sudah selesai.")
            return
        context.user_data["reject_order_member"] = member_id
        prompt = await query.message.reply_text("Kirim alasan penolakan order. Bot akan menghapus pesan order terkait secara otomatis sejauh diizinkan Telegram. Ketik /batal untuk membatalkan.", reply_markup=cancel_keyboard())
        context.user_data["reject_prompt_message_id"] = int(prompt.message_id)
        return
    if action == "copy":
        order = PENDING_STAGE8_ORDERS.get(member_id)
        if not order:
            await query.message.reply_text("Data order tidak tersedia.")
            return
        clean_list = "\n".join(f"{phone} {iccid4}" for phone, iccid4 in order.get("number_list", []))
        # Pesan ini sengaja hanya berisi list agar admin dapat menyalinnya sekaligus.
        await context.bot.send_message(chat_id=query.from_user.id, text=clean_list or " ")
        return
    if action == "confirm":
        order = PENDING_STAGE8_ORDERS.get(member_id)
        if not order:
            await query.message.reply_text("Order tidak tersedia atau sudah selesai.")
            return
        if order.get("status") != "AWAITING_ADMIN_CONFIRMATION":
            await query.message.reply_text(
                "⚠️ Konfirmasi tidak diproses karena status order sudah berubah. "
                "Gunakan kartu notifikasi order terbaru agar tidak terjadi konfirmasi ganda."
            )
            return
        minimum_dp = int(order.get("minimum_dp") or ((int(order.get("total") or 0) + 1) // 2))
        current_balance = get_balance(member_id)
        if current_balance < minimum_dp:
            await query.message.reply_text(
                f"⚠️ DP belum memenuhi syarat. Minimal: {rupiah(minimum_dp)}; saldo terverifikasi: {rupiah(current_balance)}. "
                "Minta member menyelesaikan pembayaran DP terlebih dahulu."
            )
            return
        queued_at = now_jakarta_iso()
        order["status"] = "WAITING_ADMIN"
        order["confirmed_at"] = queued_at
        order["confirmed_by"] = int(query.from_user.id)
        order["queue_started_at"] = queued_at
        order["balance"] = current_balance
        order["remaining"] = max(0, int(order.get("total") or 0) - current_balance)
        save_order_queue_started(
            str(order.get("order_ref") or ""), member_id,
            str(order.get("name") or "Member"), queued_at,
        )
        persist_pending("order", member_id, order)
        await post_group_queue_status(context.bot)
        log_admin_activity(query.from_user.id, "ORDER_PROCESS_CONFIRMED", member_id, str(order.get("order_ref") or ""))
        # GIF dikirim pada tahap KONFIRMASI, bukan menunggu tombol MULAI PROSES.
        if not order.get("processing_notified"):
            try:
                await send_processing_status(context, member_id)
                order["processing_notified"] = True
                STAGE5_PROCESS_NOTIFIED.add(member_id)
                persist_pending("order", member_id, order)
                await query.message.reply_text(
                    "✅ GIF status proses berhasil dikirim ke chat pribadi member."
                )
            except Exception as exc:
                logger.exception("GIF konfirmasi gagal dikirim ke member %s", member_id)
                await query.message.reply_text(
                    "⚠️ Order sudah masuk antrean, tetapi GIF belum berhasil dikirim ke member. "
                    f"Detail: {str(exc)[:220]}"
                )
        try:
            await context.bot.edit_message_reply_markup(
                chat_id=int(query.message.chat_id),
                message_id=int(query.message.message_id),
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("▶️ MULAI PROSES", callback_data=f"stage5:process:{member_id}")],
                    [InlineKeyboardButton("📋 SALIN LIST BERSIH", callback_data=f"stage5:copy:{member_id}")],
                ]),
            )
        except Exception:
            logger.warning("Tombol konfirmasi order %s tersimpan, tetapi kartu admin tidak dapat diperbarui.", member_id)
        await query.message.reply_text(
            "✅ <b>ORDER DIKONFIRMASI DAN MASUK ANTREAN</b>\n"
            "Waktu antrean sudah mulai dihitung. Admin dapat menekan MULAI PROSES saat siap mengerjakan.",
            parse_mode=ParseMode.HTML,
        )
        return
    if action == "process":
        order_state = PENDING_STAGE8_ORDERS.get(member_id)
        if not order_state:
            await query.message.reply_text("Data order tidak tersedia.")
            return
        if order_state.get("status") not in ("WAITING_ADMIN", "ACCEPTED", "PROCESSING"):
            await query.answer("Konfirmasi admin dan antrekan order terlebih dahulu.", show_alert=True)
            return
        if member_id not in PENDING_STAGE8_ORDERS:
            await query.message.reply_text("Data order tidak tersedia.")
            return
        if not claim_order(member_id, query.from_user.id):
            await query.message.reply_text("⚠️ Order sedang ditangani admin lain. Silakan minta admin tersebut menyelesaikan atau membatalkan prosesnya.")
            return
        blocked = [k for k in PENDING_STAGE8_ORDERS[member_id].get("providers", []) if provider_status(k) != "normal"]
        if blocked:
            release_order_claim(member_id, query.from_user.id)
            await query.message.reply_text("⚠️ Order belum dapat diproses karena provider sedang gangguan: " + ", ".join(PROVIDERS[k][0] for k in blocked) + ". Order tetap tersimpan; admin dapat melanjutkan setelah provider normal.")
            return
        if member_id in PENDING_STAGE8_COLLECTING:
            await query.answer("Hasil order sedang diinput. Lanjutkan pada pesan sebelumnya.", show_alert=True)
            return
        order = PENDING_STAGE8_ORDERS[member_id]
        if not order.get("process_started_at"):
            order["process_started_at"] = now_jakarta_iso()
            log_admin_activity(query.from_user.id, "ORDER_PROCESS_STARTED", member_id, str(order.get("order_ref") or ""))
            mark_order_queue_processing(str(order.get("order_ref") or ""), order["process_started_at"])
            persist_pending("order", member_id, order)
        # Fallback satu kali: bila GIF gagal pada konfirmasi, coba lagi saat admin mulai mengerjakan.
        if not PENDING_STAGE8_ORDERS[member_id].get("processing_notified"):
            try:
                await send_processing_status(context, member_id)
                PENDING_STAGE8_ORDERS[member_id]["processing_notified"] = True
                STAGE5_PROCESS_NOTIFIED.add(member_id)
                persist_pending("order", member_id, PENDING_STAGE8_ORDERS[member_id])
                await query.message.reply_text("✅ GIF status proses berhasil dikirim ke chat pribadi member.")
            except Exception as exc:
                logger.exception("Pengiriman ulang GIF proses gagal untuk member %s", member_id)
                await query.message.reply_text(
                    "⚠️ GIF belum dapat dikirim ke member. "
                    f"Detail: {str(exc)[:220]}"
                )
        PENDING_STAGE8_COLLECTING.add(member_id)
        PENDING_STAGE8_ORDERS[member_id]["status"] = "PROCESSING"
        persist_pending("order", member_id, PENDING_STAGE8_ORDERS[member_id])
        context.user_data["stage8_collect_member"] = member_id
        context.user_data["stage8_success"] = []
        context.user_data["stage8_failed"] = []
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("📋 INPUT HASIL SELURUH NOMOR", callback_data=f"stage8:inputall:{member_id}")],
            [InlineKeyboardButton("❌ BATAL", callback_data=f"stage8:cancel:{member_id}")],
        ])
        await query.message.reply_text(
            "📋 INPUT HASIL ORDER\n"
            "Admin cukup kirim SATU DAFTAR untuk seluruh nomor, satu nomor per baris.\n"
            "Tambahkan ✅ pada nomor yang sukses. Nomor tanpa ✅ otomatis dianggap gagal.\n"
            "Bot akan menentukan jenis rekap secara otomatis: SUKSES, GAGAL, atau GABUNGAN.",
            reply_markup=kb
        )
    elif action == "cancel":
        await context.bot.send_message(chat_id=member_id,
            text="❌ Pengajuan order dibatalkan admin. Saldo belum dipotong.")
        order_to_cancel = PENDING_STAGE8_ORDERS.get(member_id, {})
        mark_order_queue_closed(str(order_to_cancel.get("order_ref") or ""), "CANCELLED")
        PENDING_STAGE8_ORDERS.pop(member_id, None)
        persist_pending("order", member_id, None)
        remove_stage8_draft(member_id)
        release_order_claim(member_id)
        await query.message.reply_text("Pengajuan dibatalkan. Saldo tidak dipotong.")






def stage8_order_key(line: str) -> str | None:
    # Hasil admin menerima nomor 08/628 dan pemisah spasi, #, koma, atau slash.
    match = re.match(r"^((?:08|628)\d{8,11})[\s#,/]+(\d{4})", line.strip())
    if not match:
        return None
    phone = normalize_phone_for_validation(match.group(1))
    return f"{phone} {match.group(2)}"


async def receive_stage8_admin_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    message = update.effective_message
    if message is None or not update.effective_user:
        return False
    admin_id = update.effective_user.id
    if admin_id not in ADMIN_IDS:
        return False
    member_id = context.user_data.get("stage8_collect_member")
    if member_id is None:
        member_id = PENDING_STAGE8_ADMIN_INPUT.get(admin_id)
    if member_id is None:
        return False

    order = PENDING_STAGE8_ORDERS.get(int(member_id))
    if not order:
        context.user_data.pop("stage8_collect_member", None)
        context.user_data.pop("stage8_input_section", None)
        await message.reply_text("Data order tidak ditemukan. Minta admin membuka PROSES kembali.")
        return True

    lines = [line.strip() for line in (message.text or "").splitlines() if line.strip()]
    if not lines:
        await message.reply_text("Daftar hasil kosong. Kirim semua nomor, satu nomor per baris.")
        return True

    expected = {f"{phone} {iccid}" for phone, iccid in order["number_list"]}
    parsed = [(line, stage8_order_key(line)) for line in lines]
    if any(key is None for _, key in parsed):
        await message.reply_text(
            "Ada baris yang formatnya tidak terbaca. Format: nomor spasi 4 digit ICCID. "
            "Tambahkan ✅ pada nomor sukses; tanpa ✅ dihitung gagal."
        )
        return True

    keys = [key for _, key in parsed]
    if len(keys) != len(set(keys)):
        await message.reply_text("Ada nomor yang ditulis lebih dari sekali. Hapus duplikat lalu kirim ulang.")
        return True
    unknown = set(keys) - expected
    missing = expected - set(keys)
    if unknown or missing:
        await message.reply_text(
            f"Daftar belum cocok dengan order. Nomor belum dimasukkan: {len(missing)}; "
            f"nomor tidak dikenal: {len(unknown)}. Pastikan seluruh nomor dari order yang sama dimasukkan."
        )
        return True

    success = [line for line, _ in parsed if "✅" in line]
    failed = [line for line, _ in parsed if "✅" not in line]
    recap_mode = "success" if success and not failed else ("failed" if failed and not success else "combined")
    draft = {"member_id": int(member_id), "success": success, "failed": failed, "all_lines": lines,
             "recap_mode": recap_mode}
    context.user_data["stage8_draft"] = draft
    save_stage8_draft(int(member_id), draft)
    recap_label = "REKAP SUKSES" if recap_mode == "success" else ("REKAP GAGAL" if recap_mode == "failed" else "REKAP GABUNGAN")
    panel_state = {
        "member_id": int(member_id),
        "member_name": str((PENDING_STAGE8_ORDERS.get(int(member_id)) or {}).get("name") or "Member"),
        "success_count": len(success),
        "failed_count": len(failed),
        "recap_title": recap_label,
        "results_validated": True,
        "recap_created": True,
        "recap_sent": False,
        "due": 0,
        "paid": False,
        "order_ref": str((PENDING_STAGE8_ORDERS.get(int(member_id)) or {}).get("order_ref") or ""),
    }
    await message.reply_text(
        stage8_admin_panel_text(panel_state),
        parse_mode=ParseMode.HTML,
        reply_markup=stage8_admin_panel_keyboard(int(member_id), recap_sent=False),
    )
    context.user_data.pop("stage8_collect_member", None)
    context.user_data.pop("stage8_input_section", None)
    PENDING_STAGE8_COLLECTING.discard(int(member_id))
    return True


async def stage8_admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q:
        return
    if q.from_user.id not in ADMIN_IDS or not q.message or q.message.chat.type != "private":
        await q.answer("Tindakan rekap hanya tersedia dari notifikasi pribadi admin.", show_alert=True); return
    # Callback Telegram bisa kedaluwarsa ketika admin menekan tombol dari notifikasi lama.
    # Jangan biarkan kegagalan menjawab callback menghentikan proses rekap yang sah.
    try:
        await q.answer()
    except Exception as callback_exc:
        logger.warning(
            "Callback rekap kedaluwarsa/tidak dapat dijawab; tetap memproses aksi secara idempoten: %s",
            callback_exc,
        )
    try:
        _, action, raw_id = q.data.split(":")
        member_id = int(raw_id)
    except (ValueError, TypeError):
        logger.exception("Callback rekap admin tidak valid: %r", q.data)
        try:
            await q.message.reply_text("⚠️ Tombol rekap tidak valid. Buka notifikasi rekap terbaru.")
        except Exception:
            logger.exception("Gagal memberi tahu admin tentang callback rekap yang tidak valid.")
        return
    if action == "resend":
        import sqlite3
        with db_connect() as conn:
            row = conn.execute("SELECT order_ref,member_name,total_charge,wallet_used,remaining_due,success_count,failed_count,details,is_paid FROM stage8_recap WHERE member_id=? ORDER BY id DESC LIMIT 1", (member_id,)).fetchone()
        if not row:
            await q.message.reply_text("Rekap tersimpan tidak ditemukan.")
            return
        ref, name, charge, wallet, due, ok_count, fail_count, details, paid = row
        sections = details.split("\\nGAGAL\\n", 1)
        ok_text = sections[0].removeprefix("SUKSES\\n")
        fail_text = sections[1] if len(sections) > 1 else "Tidak ada"
        body = (
            "📋 <b>REKAP ORDER BIOMETRIK DSE — KIRIM ULANG</b>\\n"
            f"Referensi: <code>{html.escape(str(ref or '-'))}</code>\\n"
            f"Member: {html.escape(str(name or 'Member'))} · ID: {member_id}\\n"
            f"✅ <b>SUKSES ({ok_count})</b>\\n{html.escape(ok_text or 'Tidak ada')}\\n"
            f"❌ <b>GAGAL ({fail_count})</b>\\n{html.escape(fail_text)}\\n"
            "━━━━━━━━━━━━━━━━━━\\n"
            "💳 <b>RINCIAN PEMBAYARAN</b>\\n"
            f"Biaya setelah bonus: {rupiah(charge)}\\nSaldo terpakai: {rupiah(wallet)}\\n"
            f"Sisa pembayaran: {rupiah(due)}\\nStatus: {'✅ LUNAS' if paid else '⚠️ BELUM LUNAS'}"
        )
        await context.bot.send_message(chat_id=member_id, text=body, parse_mode=ParseMode.HTML)
        await q.message.reply_text("✅ Rekap terakhir berhasil dikirim ulang.")
        return
    if action == "paidconfirm":
        await q.message.reply_text(
            "Pelunasan tidak dapat ditandai manual dari menu ini. Member harus mengirim bukti pembayaran; "
            "admin memeriksanya melalui menu VERIFIKASI DP."
        )
        return
    if action == "cancelpaid":
        await q.message.reply_text("Pelunasan tidak diubah.")
        return
    if action in ("allok", "allfail"):
        order = PENDING_STAGE8_ORDERS.get(member_id)
        if not order:
            await q.message.reply_text("Data order tidak ditemukan."); return
        all_lines = [f"{phone} {iccid}" for phone,iccid in order["number_list"]]
        if action == "allok":
            success = [line + " ✅" for line in all_lines]; failed=[]
        else:
            success=[]; failed=all_lines
        draft={"member_id":member_id,"success":success,"failed":failed,"all_lines":all_lines,
               "recap_mode":"success" if action == "allok" else "failed"}
        context.user_data["stage8_draft"]=draft
        save_stage8_draft(member_id, draft)
        kb=InlineKeyboardMarkup([
            [InlineKeyboardButton("🔍 CEK ULANG HASIL",callback_data=f"stage8:preview:{member_id}")],
            [InlineKeyboardButton("📋 SALIN SEMUA HASIL",callback_data=f"stage8:copy:{member_id}")],
            [InlineKeyboardButton("✏️ EDIT HASIL PER NOMOR",callback_data=f"stage8:inputall:{member_id}")],
            [InlineKeyboardButton("📨 KIRIM REKAP KE MEMBER",callback_data=f"stage8:send:{member_id}")],
            [InlineKeyboardButton("📜 RIWAYAT HASIL ORDER",callback_data=f"stage8:history:{member_id}")],
            [InlineKeyboardButton("❌ BATAL",callback_data=f"stage8:cancel:{member_id}")]
        ])
        await q.message.reply_text(f"📋 HASIL SIAP DIPERIKSA\nSukses: {len(success)}\nGagal: {len(failed)}\nPeriksa daftar lengkap sebelum mengirim.",reply_markup=kb)
        return
    if action in ("preview", "copy"):
        draft = PENDING_STAGE8_DRAFTS.get(member_id) or context.user_data.get("stage8_draft")
        if not draft or draft.get("member_id") != member_id:
            await q.message.reply_text("Draf hasil belum tersedia. Masukkan hasil terlebih dahulu.")
            return
        numbered = []
        for idx, line in enumerate(draft.get("all_lines", []), 1):
            status = "✅ SUKSES" if "✅" in line else "❌ GAGAL"
            numbered.append(f"{idx}. {line} — {status}")
        preview = ("🔍 CEK ULANG HASIL ORDER\n" + f"Member ID: {member_id}\nSukses: {len(draft.get('success', []))} | Gagal: {len(draft.get('failed', []))}\n\n" + "\n".join(numbered))
        if action == "copy":
            await context.bot.send_message(chat_id=q.from_user.id, text=preview[:4000])
        else:
            await q.message.reply_text(preview[:4000])
        return
    if action == "history":
        import sqlite3
        with db_connect() as conn:
            rows = conn.execute("SELECT created_at,success_count,failed_count,total_charge,remaining_due FROM stage8_recap WHERE member_id=? ORDER BY id DESC LIMIT 10", (member_id,)).fetchall()
        if not rows:
            await q.message.reply_text("📜 Belum ada riwayat rekap untuk member ini.")
            return
        history = [f"📜 RIWAYAT HASIL ORDER — MEMBER {member_id}"]
        for idx, row in enumerate(rows, 1):
            history.append(f"{idx}. {row[0]} | ✅ {row[1]} | ❌ {row[2]} | Biaya {rupiah(row[3])} | Sisa {rupiah(row[4])}")
        await q.message.reply_text("\n".join(history)[:4000])
        return
    if action == "inputall":
        if member_id not in PENDING_STAGE8_ORDERS:
            await q.message.reply_text("Data order tidak ditemukan.")
            return
        context.user_data["stage8_collect_member"] = member_id
        context.user_data["stage8_input_section"] = "all"
        prompt = (
            "Kirim SELURUH HASIL dalam satu pesan, satu nomor per baris.\n"
            "Beri emoji ✅ pada nomor yang sukses. Nomor tanpa emoji ✅ dihitung gagal.\n"
            "Untuk nomor gagal, admin boleh menambahkan alasan setelah tanda |.\n\n"
            "Contoh:\n"
            "085712345678 1234✅\n"
            "085812345678 5678 | Data tidak sesuai\n"
            "085834567890 9012✅"
        )
        await q.message.reply_text(prompt)
        return
    if action == "cancel":
        PENDING_STAGE8_COLLECTING.discard(member_id)
        release_order_claim(member_id, q.from_user.id)
        remove_stage8_draft(member_id)
        context.user_data.pop("stage8_collect_member", None)
        context.user_data.pop("stage8_input_section", None)
        context.user_data.pop("stage8_success", None)
        context.user_data.pop("stage8_failed", None)
        context.user_data.pop("stage8_draft", None)
        await q.message.reply_text("Pengiriman rekap dibatalkan.")
        return
    draft = PENDING_STAGE8_DRAFTS.get(member_id) or context.user_data.get("stage8_draft")
    order = PENDING_STAGE8_ORDERS.get(member_id)
    if not draft or draft.get("member_id") != member_id or not order:
        await q.message.reply_text("Draf/order tidak tersedia. Tekan PROSES lagi.")
        return
    success, failed = draft["success"], draft["failed"]
    price_map = dict(order.get("prices") or {key: get_price(key, bool(order.get("vip"))) for key in order.get("providers", [])})
    phone_provider = {}
    for phone, iccid in order["number_list"]:
        phone_provider[phone] = next((k for k in order["providers"] if phone.startswith(PROVIDER_PREFIXES.get(k, ()))), None)
    raw_charge = sum(price_map.get(phone_provider.get((stage8_order_key(item) or " ").split()[0]), 0) for item in success)
    free_available = get_free_registration_balance(member_id)
    free_pcs_used = min(free_available, len(success))
    free_discount = 0
    for item in success[:free_pcs_used]:
        phone = (stage8_order_key(item) or " ").split()[0]
        provider_key = phone_provider.get(phone)
        free_discount += int(price_map.get(provider_key, 0))
    charge = max(0, raw_charge - free_discount)
    bal = get_balance(member_id)
    wallet_used = min(bal, charge)
    due = charge - wallet_used
    order_ref = str(order.get("order_ref") or f"order:{member_id}:{q.message.message_id}")
    details = "SUKSES\n" + "\n".join(success) + "\nGAGAL\n" + "\n".join(failed)
    if free_pcs_used:
        details += f"\nBONUS_GRATIS_DIPAKAI={free_pcs_used} PCS; POTONGAN={free_discount}"
    if success and not failed:
        result_message = (
            "🎉 SELURUH NOMOR BERHASIL DIPROSES.\n"
            "TERIMA KASIH TELAH MENGGUNAKAN LAYANAN BIOMETRIK DSE. 🙏"
        )
    elif failed and not success:
        result_message = (
            "❌ SELURUH NOMOR BELUM BERHASIL.\n"
            "Silakan perbaiki data dan lakukan REGISTRASI ULANG DARI AWAL.\n"
            "Saldo untuk seluruh nomor yang gagal TIDAK DIPOTONG.\n"
            "Terima kasih telah menggunakan layanan BIOMETRIK DSE. 🙏"
        )
    else:
        result_message = (
            "✅ Nomor yang berhasil telah diproses. Terima kasih telah menggunakan layanan BIOMETRIK DSE. 🙏\n\n"
            "❌ Untuk nomor yang gagal, silakan perbaiki data dan lakukan REGISTRASI ULANG DARI AWAL.\n"
            "Saldo untuk nomor yang gagal TIDAK DIPOTONG. 🙏"
        )
    payment_message = (
        "✅ PEMBAYARAN LUNAS."
        if due == 0
        else "⚠️ SEGERA LUNASI PEMBAYARAN ANDA."
    )
    format_rupiah = lambda amount: f"Rp{int(amount):,}".replace(",", ".")
    remaining_balance = max(0, bal - wallet_used)
    success_list = "\n".join(html.escape(str(item)) for item in success) or "Tidak ada"
    failed_list = "\n".join(html.escape(str(item)) for item in failed) or "Tidak ada"
    thank_you = (
        "\n\n🎉 <b>PEMBAYARAN ANDA SUDAH LUNAS.</b>\n"
        "Terima kasih telah mempercayakan layanan BIOMETRIK DSE kepada kami. 🙏"
        if due == 0 else
        "\n\n⚠️ Pelunasan masih diperlukan. Terima kasih atas kerja sama Anda."
    )
    recap_mode = draft.get("recap_mode", "combined")
    recap_title = {
        "success": "REKAP SUKSES",
        "failed": "REKAP GAGAL",
        "combined": "REKAP GABUNGAN",
    }.get(recap_mode, "REKAP GABUNGAN")
    if recap_mode == "success":
        result_sections = f"✅ <b>SUKSES ({len(success)})</b>\n{success_list}\n"
    elif recap_mode == "failed":
        result_sections = f"❌ <b>GAGAL ({len(failed)})</b>\n{failed_list}\n"
    else:
        result_sections = (
            f"✅ <b>SUKSES ({len(success)})</b>\n{success_list}\n\n"
            f"❌ <b>GAGAL ({len(failed)})</b>\n{failed_list}\n"
        )
    text = (
        f"📋 <b>{recap_title} ORDER BIOMETRIK DSE</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"Referensi: <code>{html.escape(order_ref)}</code>\n"
        f"Waktu selesai: {html.escape(now_jakarta_iso())} WIB\n"
        f"Provider: {html.escape(', '.join(PROVIDERS[k][0] for k in order.get('providers', []) if k in PROVIDERS) or '-')}\n"
        f"Mode: {'VIP' if order.get('vip') else 'NORMAL'}\n"
        f"Jumlah diproses: {len(success) + len(failed)} PCS\n"
        "━━━━━━━━━━━━━━━━━━\n"
        + result_sections +
        "━━━━━━━━━━━━━━━━━━\n"
        "💳 <b>RINCIAN PEMBAYARAN</b>\n"
        f"Biaya normal PCS sukses: {format_rupiah(raw_charge)}\n"
        f"Bonus gratis dipakai: {free_pcs_used} PCS\n"
        f"Potongan bonus: {format_rupiah(free_discount)}\n"
        f"Biaya setelah bonus: {format_rupiah(charge)}\n"
        f"Saldo terpakai: {format_rupiah(wallet_used)}\n"
        f"Sisa pembayaran: {format_rupiah(due)}\n"
        f"💰 Sisa saldo: <b>{format_rupiah(remaining_balance)}</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        + payment_message
        + thank_you
    )
    # Jangan potong saldo sebelum Telegram mengonfirmasi rekap terkirim.
    if member_id in STAGE8_SENDING:
        await q.message.reply_text("⏳ Rekap untuk member ini sedang dikirim. Tunggu sebentar.")
        return
    STAGE8_SENDING.add(member_id)
    try:
        await safe_send_message(context.bot, chat_id=member_id, text=text, parse_mode=ParseMode.HTML)
    except Exception as exc:
        logger.exception("Gagal mengirim rekap ke member %s", member_id)
        await q.message.reply_text(
            "❌ REKAP BELUM TERKIRIM. Saldo belum dipotong dan draf tetap disimpan. "
            f"Periksa chat pribadi member (/start) lalu coba lagi. Telegram: {str(exc)[:250]}"
        )
        return
    finally:
        STAGE8_SENDING.discard(member_id)

    # GIF sukses selalu dikirim di atas teks rekap pribadi member.
    if success:
        success_gif = BASE_DIR / "pengerjaan sukses.gif"
        try:
            if not success_gif.is_file():
                raise FileNotFoundError(success_gif.name)
            with success_gif.open("rb") as gif_file:
                await context.bot.send_animation(chat_id=member_id, animation=gif_file)
        except Exception as exc:
            logger.exception("GIF sukses gagal dikirim ke member %s", member_id)
            await q.message.reply_text("⚠️ GIF sukses gagal dikirim; rekap teks tetap dilanjutkan. " + str(exc)[:160])
    # Hanya setelah pengiriman sukses, saldo dipotong dan rekap disimpan.
    try:
        _new_balance, finalized = finalize_order_once(
            f"debit:{order_ref}", member_id, wallet_used,
            (member_id, order["name"], charge, wallet_used, due, len(success), len(failed), details, int(due == 0)),
            free_pcs_used=free_pcs_used,
        )
    except ValueError:
        await q.message.reply_text("❌ Saldo berubah dan tidak mencukupi. Rekap tidak diselesaikan; periksa saldo dan hubungi admin.")
        return
    if not finalized:
        PENDING_STAGE8_ORDERS.pop(member_id, None)
        persist_pending("order", member_id, None)
        remove_stage8_draft(member_id)
        release_order_claim(member_id)
        await q.message.reply_text("⚠️ Order ini sudah pernah diselesaikan. Tidak ada pemotongan saldo ulang.")
        return
    # Kirim satu notifikasi grup setelah rekap pribadi terkirim dan saldo berhasil difinalisasi.
    await send_group_order_recap_once(
        context.bot, order_ref, member_id, len(success), len(failed), int(_new_balance)
    )
    # Tandai antrean selesai hanya setelah finalisasi saldo dan rekap berhasil.
    mark_order_queue_completed(order_ref, now_jakarta_iso())
    await post_group_queue_status(context.bot)
    import sqlite3
    with db_connect() as conn:
        recap_row = conn.execute("SELECT id FROM stage8_recap WHERE order_ref=?", (order_ref,)).fetchone()
    recap_id = int(recap_row[0]) if recap_row else 0
    if due > 0:
        await context.bot.send_message(
            chat_id=member_id,
            text=f"💳 Untuk melunasi sisa tagihan {format_rupiah(due)}, tekan tombol di bawah. Pembayaran akan diverifikasi admin.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("💳 BAYAR SISA TAGIHAN", callback_data=f"stage8:paydue:{recap_id}")]]),
        )
    panel_state = {
        "member_id": int(member_id),
        "member_name": str(order.get("name") or "Member"),
        "success_count": len(success),
        "failed_count": len(failed),
        "recap_title": recap_title,
        "results_validated": True,
        "recap_created": True,
        "recap_sent": True,
        "due": int(due),
        "paid": int(due) == 0,
        "order_ref": order_ref,
        "recap_id": int(recap_id),
        "chat_id": int(q.message.chat_id),
        "message_id": int(q.message.message_id),
    }
    persist_pending("stage8_panel", int(member_id), panel_state)
    await q.message.edit_text(
        stage8_admin_panel_text(panel_state),
        parse_mode=ParseMode.HTML,
        reply_markup=stage8_admin_panel_keyboard(int(member_id), recap_sent=True),
    )
    try:
        await process_member_reward_milestones(context.bot, member_id)
    except Exception:
        logger.exception("Gagal memproses reward member %s; rekap order tetap berhasil.", member_id)
    context.user_data.pop("stage8_draft", None)
    remove_stage8_draft(member_id)
    release_order_claim(member_id)
    PENDING_STAGE8_ORDERS.pop(member_id, None)
    persist_pending("order", member_id, None)



async def send_group_order_recap_once(bot, order_ref: str, member_id: int,
                                      success_count: int, failed_count: int,
                                      remaining_balance: int) -> None:
    """Send one cumulative daily success GIF recap in the group, safely retryable."""
    import sqlite3

    if int(success_count) <= 0:
        logger.info("Tidak ada nomor sukses pada order %s; rekap sukses grup dilewati.", order_ref)
        return
    if not PROMO_GROUP_ID:
        logger.warning("Rekap grup tidak dikirim: PROMO_GROUP_ID belum diatur.")
        return

    now = dt_datetime.now(JAKARTA_TZ)
    if not (8 <= now.hour <= 23):
        logger.info("Di luar jadwal rekap sukses grup 08.00-23.59 WIB.")
        return

    gif = BASE_DIR / "pengerjaan sukses.gif"
    if not gif.is_file():
        logger.error("GIF rekap sukses grup tidak ditemukan: %s", gif)
        return

    day_key = now.strftime("%Y-%m-%d")
    chat_id = int(PROMO_GROUP_ID)

    async with GROUP_SUCCESS_RECAP_LOCK:
        try:
            with db_connect(timeout=30) as conn:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(
                    "SELECT status, created_at FROM group_order_recap_notices WHERE order_ref=?",
                    (str(order_ref),),
                ).fetchone()

                if existing and existing[0] == "sent":
                    logger.info("Rekap grup order %s sudah terkirim; duplikasi dilewati.", order_ref)
                    return

                if existing and existing[0] == "sending":
                    age = conn.execute(
                        "SELECT (julianday('now') - julianday(?)) * 86400",
                        (existing[1],),
                    ).fetchone()[0]
                    if age is not None and float(age) < 300:
                        logger.info("Pengiriman rekap order %s masih berlangsung; duplikasi dilewati.", order_ref)
                        return
                    conn.execute(
                        "UPDATE group_order_recap_notices SET status='sending', chat_id=?, "
                        "created_at=CURRENT_TIMESTAMP, sent_at=NULL, message_id=NULL WHERE order_ref=?",
                        (chat_id, str(order_ref)),
                    )
                elif existing:
                    conn.execute(
                        "UPDATE group_order_recap_notices SET status='sending', chat_id=?, "
                        "created_at=CURRENT_TIMESTAMP, sent_at=NULL, message_id=NULL WHERE order_ref=?",
                        (chat_id, str(order_ref)),
                    )
                else:
                    conn.execute(
                        "INSERT INTO group_order_recap_notices(order_ref,status,chat_id) "
                        "VALUES(?,'sending',?)",
                        (str(order_ref), chat_id),
                    )

                conn.execute(
                    "INSERT OR IGNORE INTO daily_success_recap_items"
                    "(order_ref,member_id,success_count,failed_count,remaining_balance,day_key) "
                    "VALUES(?,?,?,?,?,?)",
                    (str(order_ref), int(member_id), int(success_count), int(failed_count),
                     int(remaining_balance), day_key),
                )
                rows = conn.execute(
                    "SELECT member_id,success_count,failed_count,remaining_balance "
                    "FROM daily_success_recap_items WHERE day_key=? ORDER BY created_at,order_ref",
                    (day_key,),
                ).fetchall()
                old = conn.execute(
                    "SELECT day_key,chat_id,message_id FROM daily_success_recap_message WHERE slot=1"
                ).fetchone()

            total_ok = sum(int(row[1]) for row in rows)
            total_bad = sum(int(row[2]) for row in rows)
            lines = [
                "📢 <b>REKAP SUKSES HARIAN BIOMETRIK DSE</b>",
                "━━━━━━━━━━━━━━━━━━",
            ]
            for uid, ok, bad, balance in rows:
                lines.extend([
                    f"🆔 ID MEMBER: <code>{int(uid)}</code>",
                    f"✅ JUMLAH SUKSES: <b>{int(ok)}</b>",
                    f"❌ JUMLAH GAGAL: <b>{int(bad)}</b>",
                    f"💰 SISA SALDO: <b>{rupiah(int(balance))}</b>",
                    "━━━━━━━━━━━━━━━━━━",
                ])
            lines.extend([
                "📊 <b>TOTAL HARI INI</b>",
                f"✅ TOTAL SUKSES: <b>{total_ok}</b>",
                f"❌ TOTAL GAGAL: <b>{total_bad}</b>",
                f"📅 TANGGAL: <b>{day_key}</b>",
                "BIOMETRIK DSE",
            ])

            # Kirim GIF baru dahulu. Rekap lama tetap ada sampai Telegram
            # mengonfirmasi pesan pengganti berhasil dikirim.
            with gif.open("rb") as gif_file:
                sent = await bot.send_animation(
                    chat_id=chat_id,
                    animation=gif_file,
                    caption="\n".join(lines),
                    parse_mode=ParseMode.HTML,
                )

            # Simpan ID pesan baru dan status terkirim setelah Telegram sukses.
            with db_connect(timeout=30) as conn:
                conn.execute(
                    "INSERT INTO daily_success_recap_message(slot,day_key,chat_id,message_id) "
                    "VALUES(1,?,?,?) ON CONFLICT(slot) DO UPDATE SET "
                    "day_key=excluded.day_key,chat_id=excluded.chat_id,message_id=excluded.message_id",
                    (day_key, int(sent.chat_id), int(sent.message_id)),
                )
                conn.execute(
                    "UPDATE group_order_recap_notices SET status='sent',message_id=?,"
                    "sent_at=CURRENT_TIMESTAMP WHERE order_ref=?",
                    (int(sent.message_id), str(order_ref)),
                )

            # Hapus pesan lama hanya setelah pesan baru tersimpan.
            if old and old[0] == day_key and (
                int(old[1]) != int(sent.chat_id) or int(old[2]) != int(sent.message_id)
            ):
                try:
                    await safe_delete_message(bot,chat_id=int(old[1]), message_id=int(old[2]))
                except Exception:
                    logger.warning(
                        "Rekap GIF grup lama %s tidak dapat dihapus; rekap baru sudah terkirim.",
                        old[2],
                        exc_info=True,
                    )

            logger.info(
                "GIF rekap sukses grup terkirim: order=%s, message_id=%s, total_sukses=%s, total_gagal=%s.",
                order_ref, sent.message_id, total_ok, total_bad,
            )
        except Exception:
            try:
                with db_connect(timeout=30) as conn:
                    conn.execute(
                        "UPDATE group_order_recap_notices SET status='failed' "
                        "WHERE order_ref=? AND status!='sent'",
                        (str(order_ref),),
                    )
            except Exception:
                logger.exception("Gagal memperbarui status rekap grup order %s.", order_ref)
            logger.exception(
                "GIF rekap sukses grup gagal untuk order %s; order dapat dicoba ulang.",
                order_ref,
            )


async def cleanup_daily_success_recap(context: ContextTypes.DEFAULT_TYPE) -> None:
    import sqlite3
    with db_connect() as conn:
        row=conn.execute("SELECT chat_id,message_id FROM daily_success_recap_message WHERE slot=1").fetchone()
        if row:
            try: await safe_delete_message(context.bot,chat_id=int(row[0]),message_id=int(row[1]))
            except Exception: logger.info("Pesan rekap sukses harian sudah tidak ada.")
        conn.execute("DELETE FROM daily_success_recap_message")
        conn.execute("DELETE FROM daily_success_recap_items")
        conn.execute("DELETE FROM group_order_recap_notices WHERE status IN ('sent','failed')")
    logger.info("Rekap sukses harian dihapus; pesan grup lain tetap.")


async def retry_pending_group_success_recaps(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Retry failed or abandoned group recap GIF sends without creating duplicate daily items."""
    import sqlite3

    if not PROMO_GROUP_ID:
        return
    now = dt_datetime.now(JAKARTA_TZ)
    if not (8 <= now.hour <= 23):
        return

    try:
        with db_connect(timeout=30) as conn:
            rows = conn.execute(
                "SELECT n.order_ref, i.member_id, i.success_count, i.failed_count, i.remaining_balance "
                "FROM group_order_recap_notices AS n "
                "JOIN daily_success_recap_items AS i ON i.order_ref=n.order_ref "
                "WHERE n.status='failed' "
                "OR (n.status='sending' AND n.created_at <= datetime('now','-5 minutes')) "
                "ORDER BY n.created_at LIMIT 5"
            ).fetchall()
    except Exception:
        logger.exception("Gagal membaca antrean percobaan ulang rekap GIF grup.")
        return

    for order_ref, member_id, success_count, failed_count, remaining_balance in rows:
        logger.warning("Mencoba ulang GIF rekap grup untuk order %s.", order_ref)
        await send_group_order_recap_once(
            context.bot,
            str(order_ref),
            int(member_id),
            int(success_count),
            int(failed_count),
            int(remaining_balance),
        )


def stage8_dues_keyboard(rows: list[tuple], page: int = 0) -> InlineKeyboardMarkup:
    page_size = 6
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton("⬅️ Sebelumnya", callback_data=f"stage8:dues:{page-1}"))
    if (page + 1) * page_size < len(rows):
        nav.append(InlineKeyboardButton("Berikutnya ➡️", callback_data=f"stage8:dues:{page+1}"))
    buttons = []
    if nav:
        buttons.append(nav)
    buttons.append([InlineKeyboardButton("📜 RIWAYAT PELUNASAN", callback_data="stage8:dues:history")])
    buttons.append([InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")])
    return InlineKeyboardMarkup(buttons)


async def stage8_dues_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.data or not q.message:
        return
    if q.from_user.id not in ADMIN_IDS or q.message.chat.type != "private":
        await q.answer("Khusus admin melalui chat pribadi.", show_alert=True)
        return
    await q.answer()
    import sqlite3
    action = q.data.split(":")[2] if len(q.data.split(":")) > 2 else "0"
    if action == "history":
        with db_connect() as conn:
            rows = conn.execute(
                "SELECT recap_id,member_id,amount,admin_id,paid_at FROM stage8_dues_payments ORDER BY id DESC LIMIT 30"
            ).fetchall()
        lines = ["📜 RIWAYAT PELUNASAN TAGIHAN", "━━━━━━━━━━━━━━━━━━"]
        if not rows:
            lines.append("Belum ada pelunasan yang tercatat.")
        for recap_id, member_id, amount, admin_id, paid_at in rows:
            lines.append(
                f"\n✅ Rekap #{recap_id} · Member {member_id}"
                f"\nNominal: {format_rupiah(int(amount))}"
                f"\nWaktu: {paid_at} WIB"
                f"\nAdmin: {admin_id}"
            )
        await q.message.edit_text(
            "\n".join(lines),
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("⬅️ KEMBALI KE TAGIHAN", callback_data="stage8:dues:0")],
                [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")],
            ]),
        )
        return
    try:
        page = max(0, int(action))
    except ValueError:
        page = 0
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT id,member_id,member_name,remaining_due,created_at FROM stage8_recap "
            "WHERE is_paid=0 AND remaining_due>0 ORDER BY id DESC"
        ).fetchall()
        total_due = sum(int(row[3] or 0) for row in rows)
    if not rows:
        await q.message.edit_text(
            "🧾 TAGIHAN MEMBER\n━━━━━━━━━━━━━━━━━━\n"
            "✅ Tidak ada tagihan yang belum lunas.\n\n"
            "Semua pembayaran yang tercatat sudah diselesaikan.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📜 RIWAYAT PELUNASAN", callback_data="stage8:dues:history")],
                [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")],
            ]),
        )
        return
    page_size = 6
    page = min(page, max(0, (len(rows)-1)//page_size))
    lines = [
        "🧾 TAGIHAN MEMBER",
        "━━━━━━━━━━━━━━━━━━",
        f"Belum lunas: {len(rows)} tagihan",
        f"Total sisa tagihan: {format_rupiah(total_due)}",
        "",
        "Daftar ini hanya untuk melihat tagihan. Member membayar melalui tombol BAYAR SISA TAGIHAN dan mengirim foto bukti; admin memverifikasinya di menu VERIFIKASI DP.",
    ]
    for rid, member_id, name, due, created_at in rows[page*page_size:(page+1)*page_size]:
        lines.append(
            f"\n👤 {name or 'Member'} · ID {member_id}"
            f"\n🧾 Rekap #{rid} · {created_at}"
            f"\n💳 Sisa: {format_rupiah(int(due))}"
        )
    lines.append(f"\nHalaman {page+1} · Total {len(rows)} tagihan")
    await q.message.edit_text(
        "\n".join(lines),
        reply_markup=stage8_dues_keyboard(rows, page),
    )


async def stage8_dues_callback_refresh(q, context) -> None:
    import sqlite3
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT id,member_id,member_name,remaining_due,created_at FROM stage8_recap "
            "WHERE is_paid=0 AND remaining_due>0 ORDER BY id DESC"
        ).fetchall()
        total_due = sum(int(row[3] or 0) for row in rows)
    if not rows:
        await q.message.reply_text(
            "🧾 TAGIHAN MEMBER\n━━━━━━━━━━━━━━━━━━\n"
            "✅ Tidak ada tagihan yang belum lunas.",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("📜 RIWAYAT PELUNASAN", callback_data="stage8:dues:history")],
                [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")],
            ]),
        )
        return
    await q.message.reply_text(
        f"🧾 TAGIHAN MEMBER\nBelum lunas: {len(rows)}\nTotal: {format_rupiah(total_due)}",
        reply_markup=stage8_dues_keyboard(rows, 0),
    )


async def stage8_member_paydue_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.message:
        return
    member_id = int(q.from_user.id)
    try:
        recap_id = int(q.data.split(":")[2])
    except (ValueError, IndexError):
        await q.answer("Referensi tagihan tidak valid.", show_alert=True)
        return
    import sqlite3
    with db_connect() as conn:
        row = conn.execute(
            "SELECT remaining_due,is_paid,order_ref FROM stage8_recap WHERE id=? AND member_id=?",
            (recap_id, member_id),
        ).fetchone()
    if not row or row[1] or int(row[0] or 0) <= 0:
        await q.answer("Tagihan tidak ditemukan atau sudah lunas.", show_alert=True)
        return
    if member_id in PENDING_STAGE6:
        await q.answer("Bukti pembayaran sebelumnya masih menunggu admin.", show_alert=True)
        return
    due = int(row[0])
    context.user_data["awaiting_transfer_proof"] = True
    context.user_data["payment_kind"] = "dues_repayment"
    context.user_data["payment_total"] = due
    context.user_data["minimum_topup_required"] = due
    context.user_data["payment_recap_id"] = recap_id
    context.user_data["payment_order_ref"] = str(row[2] or "")
    await q.answer()
    await q.message.reply_text(
        "💳 <b>PELUNASAN TAGIHAN ORDER</b>\n"
        f"Referensi: <code>{html.escape(str(row[2] or recap_id))}</code>\n"
        f"Nominal yang harus dibayar: <b>{rupiah(due)}</b>\n\n"
        f"DANA: <code>{DANA_NUMBER}</code>\n"
        "Atau scan QRIS DSE Store yang ditampilkan berikut.\n"
        "Setelah transfer, kirim foto bukti pembayaran yang jelas di chat ini. "
        "Status baru berubah LUNAS setelah admin memverifikasi pembayaran.",
        parse_mode=ParseMode.HTML,
    )
    if QRIS_PATH.is_file():
        with QRIS_PATH.open("rb") as qris:
            await context.bot.send_photo(chat_id=member_id, photo=qris, caption="QRIS DSE STORE — pastikan nominal sesuai tagihan.")


async def stage8_paid_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q:
        return
    if q.from_user.id not in ADMIN_IDS:
        await q.answer("Khusus admin.", show_alert=True); return
    await q.answer()
    rid = int(q.data.split(":")[2])
    import sqlite3
    with db_connect(timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT member_id,is_paid,remaining_due,member_name FROM stage8_recap WHERE id=?", (rid,)).fetchone()
        if not row or row[1]:
            conn.rollback()
            await q.message.reply_text("Tagihan tidak ditemukan atau sudah lunas."); return
        paid_amount = int(row[2] or 0)
        conn.execute("UPDATE stage8_recap SET is_paid=1,remaining_due=0 WHERE id=? AND is_paid=0", (rid,))
        if paid_amount > 0:
            conn.execute(
                "INSERT OR IGNORE INTO stage8_dues_payments(recap_id,member_id,amount,admin_id,paid_at) VALUES(?,?,?,?,?)",
                (rid, int(row[0]), paid_amount, int(q.from_user.id), now_jakarta_iso()),
            )
            conn.execute("INSERT OR IGNORE INTO finance_income(ref,member_id,member_name,amount,category,note) VALUES(?,?,?,?,?,?)",
                         (f"dues:{rid}", int(row[0]), row[3] or "Member", paid_amount, "PELUNASAN ORDER", f"Pelunasan rekap #{rid}"))
        conn.commit()
    remaining_balance = get_balance(int(row[0]))
    await context.bot.send_message(
        chat_id=row[0],
        text=(
            "✅ PEMBAYARAN PELUNASAN BERHASIL DIVERIFIKASI\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"Nominal pelunasan: {format_rupiah(paid_amount)}\n"
            "Status tagihan: ✅ LUNAS\n"
            "Sisa tagihan: Rp0\n"
            f"💰 Sisa saldo akun Anda: {format_rupiah(remaining_balance)}\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Terima kasih telah menggunakan layanan BIOMETRIK DSE. 🙏"
        ).replace(",", ".")
    )
    await q.message.reply_text(
        f"Member {row[0]} ditandai LUNAS. Pemasukan tercatat {format_rupiah(paid_amount)}. "
        f"Sisa saldo akun: {format_rupiah(remaining_balance)}.".replace(",", ".")
    )
    await stage8_dues_callback_refresh(q, context)


def extract_ocr_amount(text: str) -> int | None:
    """Ambil kandidat nominal rupiah dari teks OCR; hasil tetap perlu validasi admin."""
    import re
    candidates = []
    patterns = (
        r"(?:rp\s*)?([0-9]{1,3}(?:[.,][0-9]{3})+)",
        r"(?:rp\s*)?([0-9]{4,})",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, text.lower()):
            raw = re.sub(r"[^0-9]", "", match.group(1))
            if raw:
                value = int(raw)
                if 1000 <= value <= 100_000_000:
                    candidates.append(value)
    # OCR dapat menangkap saldo/nomor referensi; jangan menebak bila ambigu.
    unique = sorted(set(candidates))
    return unique[0] if len(unique) == 1 else None


async def receive_payment_proof(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if message is not None and await receive_special_promo_photo(update, context):
        return
    if message is None or not context.user_data.get("awaiting_transfer_proof"):
        return

    if not message.photo:
        await message.reply_text(
            "⚠️ <b>BUKTI TRANSFER HARUS BERUPA FOTO</b>\n\n"
            "Silakan kirim screenshot/foto bukti transfer yang jelas.\n"
            "❌ Ketik /batal atau gunakan tombol Batal untuk membatalkan.",
            parse_mode=ParseMode.HTML,
            reply_markup=cancel_keyboard(),
        )
        return

    progress = await message.reply_text(
        "⌛ <b>MOHON TUNGGU</b>\n\n<i>BUKTI TRANSFER SEDANG DIPERIKSA...</i> ·",
        parse_mode=ParseMode.HTML,
        reply_markup=cancel_keyboard(),
    )

    # Unduh foto Telegram. Jika decoder/OCR gagal, jangan langsung menolak:
    # bukti tetap diteruskan ke admin untuk pemeriksaan manual.
    photo_file = await message.photo[-1].get_file()
    image_bytes = bytes(await photo_file.download_as_bytearray())
    image_width = image_height = 0
    image_format = "Tidak dapat diidentifikasi otomatis"
    ocr_text = ""
    image_read_error = None
    try:
        with Image.open(io.BytesIO(image_bytes)) as proof_image:
            proof_image.load()
            image_width, image_height = proof_image.size
            image_format = proof_image.format or "Tidak diketahui"
            proof_image = proof_image.convert("RGB")
            if pytesseract:
                try:
                    ocr_text = pytesseract.image_to_string(proof_image, lang="eng+ind")
                except Exception as exc:
                    image_read_error = f"OCR gagal: {type(exc).__name__}: {exc}"
                    logger.exception("OCR gagal membaca bukti transfer")
            else:
                image_read_error = "Pytesseract tidak tersedia"
    except Exception as exc:
        image_read_error = f"Gambar gagal didekode: {type(exc).__name__}: {exc}"
        logger.exception("Gambar bukti transfer tidak dapat didekode; lanjutkan pemeriksaan manual")
    for dots in ("··", "···", "····"):
        await message.get_bot().send_chat_action(chat_id=message.chat_id, action=ChatAction.TYPING)
        await asyncio.sleep(0.6)
        try:
            await progress.edit_text(
                "⌛ <b>MOHON TUNGGU</b>\n\n<i>BUKTI TRANSFER SEDANG DIPERIKSA...</i> " + dots,
                parse_mode=ParseMode.HTML,
                reply_markup=cancel_keyboard(),
            )
        except Exception:
            logger.debug("Tidak dapat memperbarui animasi bukti", exc_info=True)

    total = int(context.user_data.get("payment_total", 0) or 0)
    payment_kind = context.user_data.get("payment_kind", "order_dp")
    minimum_payment = int(context.user_data.get("minimum_topup_required", (total + 1) // 2))  # kekurangan untuk mencapai DP 50%
    ocr_amount = extract_ocr_amount(ocr_text) if ocr_text else None
    normalized_ocr = " ".join((ocr_text or "").lower().split())
    recipient_dana = any(token in normalized_ocr for token in ("089673476666", "89673476666"))
    recipient_qris = "dse store" in normalized_ocr or "dse store service" in normalized_ocr
    recipient_found = recipient_dana or recipient_qris

    # Tolak otomatis hanya jika OCR menemukan satu nominal secara tidak ambigu
    # dan nilainya jelas di bawah 50%. Ketidakjelasan diarahkan ke admin, bukan ditebak.
    if payment_kind != "standalone_topup" and ocr_amount is not None and ocr_amount < minimum_payment:
        minimum_label = "Nominal pelunasan harus tepat sebesar sisa tagihan" if payment_kind == "dues_repayment" else "Minimal pembayaran 50%"
        instruction = (
            "Silakan transfer tepat sebesar sisa tagihan dan kirim bukti yang benar."
            if payment_kind == "dues_repayment"
            else "Silakan bayar minimal 50% dari total tagihan lalu kirim bukti yang benar."
        )
        await progress.edit_text(
            "❌ <b>BUKTI TRANSFER DITOLAK</b>\n\n"
            f"Nominal yang terbaca: <b>Rp{ocr_amount:,}</b>\n".replace(",", ".") +
            f"{minimum_label}: <b>Rp{minimum_payment:,}</b>\n\n".replace(",", ".") +
            instruction + "\n"
            "Jika hasil pembacaan OCR keliru, hubungi admin untuk pemeriksaan manual.",
            parse_mode=ParseMode.HTML,
            reply_markup=cancel_keyboard(),
        )
        return

    if not ADMIN_IDS:
        await progress.edit_text(
            "⚠️ <b>ADMIN BELUM TERHUBUNG</b>\n\n"
            "Bukti belum dapat diteruskan. Admin perlu mengatur ADMIN_IDS pada server bot.",
            parse_mode=ParseMode.HTML,
            reply_markup=cancel_keyboard(),
        )
        return

    user = update.effective_user
    providers = context.user_data.get("selected_providers", [])
    counts = context.user_data.get("provider_counts", {})
    total = context.user_data.get("payment_total", 0)
    provider_text = ", ".join(PROVIDERS[k][0] for k in providers if k in PROVIDERS) or "Tidak tersedia"
    payment_ref = "DSE-" + uuid.uuid4().hex[:10].upper()
    received_at = dt_datetime.now(ZoneInfo("Asia/Jakarta")).strftime("%d-%m-%Y %H:%M:%S WIB")
    requested_amount = int(context.user_data.get("standalone_topup_requested", 0) or 0)
    admin_caption = (
        "🧾 BUKTI TRANSFER BARU — PERLU PEMERIKSAAN ADMIN\n"
        "━━━━━━━━━━━━━━━━━━\n"
        f"🆔 ID TRANSAKSI: {payment_ref}\n"
        f"🕒 Waktu diterima: {received_at}\n\n"
        f"Jenis: {'TOP UP SALDO MANDIRI' if payment_kind == 'standalone_topup' else 'PELUNASAN TAGIHAN' if payment_kind == 'dues_repayment' else 'DP ORDER'}\n"
        f"Member: {user.full_name if user else 'Tidak diketahui'}\n"
        f"Telegram ID: {user.id if user else message.from_user.id}\n"
        f"Username: @{user.username if user and user.username else '-'}\n"
        f"Provider: {provider_text}\n"
        f"Jumlah nomor: {len(context.user_data.get('submitted_number_list', []))}\n"
        f"Total tagihan: Rp{total:,}.\n".replace(",", ".") +
        (f"Nominal top up diminta: Rp{requested_amount:,}\n".replace(",", ".") if payment_kind == "standalone_topup" else f"{'Sisa tagihan' if payment_kind == 'dues_repayment' else 'Kekurangan untuk mencapai DP 50%'}: Rp{minimum_payment:,}\n".replace(",", ".")) +
        f"File bukti: {image_format}, {image_width} × {image_height} px, {len(image_bytes):,} byte.\n".replace(",", ".") +
        f"Nominal kandidat OCR: {('Rp' + format(ocr_amount, ',d').replace(',', '.')) if ocr_amount is not None else 'Tidak terbaca/ambigu'}.\n" +
        f"Penerima terdeteksi OCR: {'indikasi DANA/QRIS DSE' if recipient_found else 'belum terkonfirmasi; periksa foto'}.\n" +
        f"Teks OCR: {(ocr_text[:900] if ocr_text else 'OCR tidak tersedia')}\n"
        f"Status pembacaan: {image_read_error or 'Gambar berhasil dibuka'}\n\n"
        "Periksa nama penerima, nominal, tanggal/waktu, ID/referensi transaksi, dan mutasi rekening. "
        "Jangan menyetujui hanya berdasarkan tampilan gambar."
    )

    if user.id in PENDING_STAGE6:
        await progress.edit_text("⚠️ Bukti pembayaran Anda sebelumnya masih menunggu verifikasi admin. Jangan kirim ulang bukti yang sama.", reply_markup=cancel_keyboard())
        return
    PENDING_STAGE6[user.id] = {
        "chat_id": message.chat_id,
        "name": user.full_name if user else "Member",
        "total": int(total),
        "proof_file_id": message.photo[-1].file_id,
        "number_list": context.user_data.get("submitted_number_list", []),
        "providers": context.user_data.get("selected_providers", []),
        "vip": bool(context.user_data.get("stage5_order", {}).get("vip", False)),
        "prices": dict(context.user_data.get("stage5_order", {}).get("prices", {})),
        "promo_id": context.user_data.get("stage5_order", {}).get("promo_id"),
        "promo_provider": context.user_data.get("stage5_order", {}).get("promo_provider"),
        "promo_min_qty": context.user_data.get("stage5_order", {}).get("promo_min_qty"),
        "minimum_due": int(context.user_data.get("minimum_topup_required", 0) or 0),
        "quantity": len(context.user_data.get("submitted_number_list", [])),
        "kind": payment_kind,
        "requested_amount": int(context.user_data.get("standalone_topup_requested", 0) or 0),
        "proof_ref": payment_ref,
        "payment_ref": payment_ref,
        "received_at": received_at,
        "ocr_amount": int(ocr_amount) if ocr_amount is not None else 0,
        "ocr_recipient_found": bool(recipient_found),
        "order_ref": str(context.user_data.get("stage5_order", {}).get("order_ref") or context.user_data.get("payment_order_ref") or uuid.uuid4().hex),
        "recap_id": int(context.user_data.get("payment_recap_id") or 0),
    }
    persist_pending("payment", user.id, PENDING_STAGE6[user.id])
    admin_keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("💰 INPUT NOMINAL SALDO", callback_data=f"stage6:amount:{user.id}")],
        [InlineKeyboardButton("❌ BATAL / TOLAK", callback_data=f"stage6:reject:{user.id}")],
    ])
    sent = 0
    for admin_id in ADMIN_IDS:
        try:
            await message.get_bot().send_photo(
                chat_id=admin_id,
                photo=message.photo[-1].file_id,
                caption=admin_caption,
                reply_markup=admin_keyboard,
            )
            sent += 1
        except Exception:
            logger.exception("Gagal meneruskan bukti ke admin %s", admin_id)

    if sent:
        context.user_data["awaiting_transfer_proof"] = False
        context.user_data["payment_proof_submitted"] = True
        await progress.edit_text(
            "✅ <b>BUKTI TRANSFER BERHASIL DIKIRIM KE ADMIN</b>\n\n"
            "Bukti Anda sedang menunggu pemeriksaan admin.\n"
            "Bot belum menyatakan pembayaran berhasil sampai admin mengonfirmasi penerimaan dana.",
            parse_mode=ParseMode.HTML,
        )
    else:
        PENDING_STAGE6.pop(user.id, None)
        persist_pending("payment", user.id, None)
        context.user_data["awaiting_transfer_proof"] = True
        await progress.edit_text(
            "⚠️ <b>BUKTI BELUM BERHASIL DITERUSKAN</b>\n\n"
            "Tidak ada kredit saldo yang dibuat. Silakan kirim ulang bukti atau hubungi admin.",
            parse_mode=ParseMode.HTML,
            reply_markup=cancel_keyboard(),
        )


async def stage6_history_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.message:
        return
    if q.from_user.id not in ADMIN_IDS or q.message.chat.type != "private":
        await q.answer("Khusus admin melalui chat pribadi.", show_alert=True)
        return
    await q.answer()
    import sqlite3
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT member_id,order_ref,action,amount,admin_id,reason,created_at FROM payment_verification_audit ORDER BY id DESC LIMIT 30"
        ).fetchall()
    lines = ["📜 RIWAYAT VERIFIKASI PEMBAYARAN", "━━━━━━━━━━━━━━━━━━"]
    if not rows:
        lines.append("Belum ada riwayat verifikasi.")
    for member_id, order_ref, action, amount, admin_id, reason, created_at in rows:
        icon = "✅" if action == "APPROVED" else "❌"
        lines.append(f"\n{icon} {action} · Member {member_id}\nOrder: {order_ref or '-'}\nNominal: {rupiah(int(amount))}\nAdmin: {admin_id}\nWaktu: {created_at}\nAlasan: {reason or '-'}")
    await q.message.edit_text("\n".join(lines), reply_markup=InlineKeyboardMarkup([
        [InlineKeyboardButton("⬅️ KEMBALI KE VERIFIKASI", callback_data="admin:payments")],
        [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")],
    ]))


async def stage6_admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None or not query.data:
        return
    if query.from_user.id not in ADMIN_IDS or not query.message or query.message.chat.type != "private":
        await query.answer("Verifikasi pembayaran hanya tersedia dari notifikasi pribadi admin.", show_alert=True)
        return
    await query.answer()
    _, action, raw_user_id = query.data.split(":")
    member_id = int(raw_user_id)
    record = PENDING_STAGE6.get(member_id)
    if not record:
        await query.message.reply_text("Data pembayaran tidak ditemukan atau sudah diproses.")
        return
    if action == "amount":
        context.user_data["stage6_amount_for"] = member_id
        await query.message.reply_text(
            "Masukkan nominal saldo yang diverifikasi dalam angka rupiah, contoh 50000. Kirim /batal untuk membatalkan.",
            reply_markup=cancel_keyboard(),
        )
    elif action == "reject":
        context.user_data["stage6_reject_for"] = member_id
        await query.message.reply_text(
            f"❌ PENOLAKAN PEMBAYARAN MEMBER {member_id}\nTuliskan alasan penolakan untuk member. Ketik /batal untuk membatalkan."
        )
    elif action == "approve":
        amount = int(record.get("approved_amount", 0))
        if amount <= 0:
            await query.message.reply_text("Nominal belum dimasukkan. Tekan INPUT NOMINAL SALDO terlebih dahulu.")
            return
        if record.get("kind") == "dues_repayment":
            recap_id = int(record.get("recap_id") or 0)
            expected_amount = int(record.get("minimum_due") or 0)
            if recap_id <= 0 or amount != expected_amount:
                await query.message.reply_text("Data pelunasan tidak cocok. Periksa kembali nominal dan referensi tagihan.")
                return
            import sqlite3
            with db_connect(timeout=30) as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT member_id,member_name,remaining_due,is_paid FROM stage8_recap WHERE id=?",
                    (recap_id,),
                ).fetchone()
                if not row or int(row[0]) != member_id or row[3] or int(row[2] or 0) != amount:
                    conn.rollback()
                    await query.message.reply_text("Tagihan tidak ditemukan, nominal berubah, atau sudah lunas. Tidak ada perubahan.")
                    return
                paid_at = now_jakarta_iso()
                conn.execute(
                    "UPDATE stage8_recap SET is_paid=1,remaining_due=0 WHERE id=? AND is_paid=0",
                    (recap_id,),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO stage8_dues_payments(recap_id,member_id,amount,admin_id,paid_at) VALUES(?,?,?,?,?)",
                    (recap_id, member_id, amount, int(query.from_user.id), paid_at),
                )
                conn.execute(
                    "INSERT OR IGNORE INTO finance_income(ref,member_id,member_name,amount,category,note) VALUES(?,?,?,?,?,?)",
                    (f"dues:{recap_id}", member_id, row[1] or record.get("name", "Member"), amount, "PELUNASAN ORDER", f"Pelunasan rekap #{recap_id}"),
                )
                proof_ref = str(record.get("payment_ref") or record.get("proof_ref") or f"dues:{recap_id}:{member_id}")
                conn.execute(
                    "INSERT OR IGNORE INTO payment_verification_audit(proof_ref,member_id,order_ref,action,amount,admin_id,reason) VALUES(?,?,?,?,?,?,?)",
                    (proof_ref, member_id, str(record.get("order_ref") or ""), "APPROVED", amount, int(query.from_user.id), "Bukti pelunasan diverifikasi admin"),
                )
                conn.commit()
            PENDING_STAGE6.pop(member_id, None)
            persist_pending("payment", member_id, None)
            log_admin_activity(query.from_user.id, "ORDER_DUES_PAID", member_id, f"rekap #{recap_id} · {amount}")
            await context.bot.send_message(
                chat_id=member_id,
                text=(
                    "✅ PELUNASAN BERHASIL DIVERIFIKASI ADMIN\n"
                    "━━━━━━━━━━━━━━━━━━\n"
                    f"Referensi rekap: #{recap_id}\n"
                    f"Nominal diterima: {rupiah(amount)}\n"
                    "Sisa tagihan: Rp0\n"
                    "Status: ✅ LUNAS\n\n"
                    "🎉 Terima kasih telah menyelesaikan pelunasan dan menggunakan layanan BIOMETRIK DSE. 🙏"
                ),
            )
            await refresh_stage8_admin_panel(context.bot, member_id, paid=True)
            await query.message.reply_text(
                f"✅ Pelunasan member {member_id} untuk rekap #{recap_id} terverifikasi. Tagihan ditutup."
            )
            return

        # Satu bukti pembayaran hanya boleh menambah saldo dan kas sekali.
        proof_ref = record.get("payment_ref") or record.get("proof_file_id") or f"stage6:{member_id}:{record.get('chat_id')}:{record.get('total')}"
        balance, credited_now = credit_member_topup_once(
            f"topup:{proof_ref}", member_id, amount, record.get("name", "Member"),
            "DP ORDER" if record.get("kind") != "standalone_topup" else "TOP UP MEMBER",
        )
        if not credited_now:
            PENDING_STAGE6.pop(member_id, None)
            persist_pending("payment", member_id, None)
            await query.message.reply_text("Transaksi ini sudah pernah dikreditkan. Tidak ada penambahan saldo kedua kali.")
            return
        record["income_recorded"] = True
        import sqlite3
        with db_connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO payment_verification_audit(proof_ref,member_id,order_ref,action,amount,admin_id,reason) VALUES(?,?,?,?,?,?,?)",
                (str(proof_ref), member_id, str(record.get("order_ref") or ""), "APPROVED", amount, int(query.from_user.id), "Disetujui setelah pemeriksaan admin"),
            )
        persist_pending("payment", member_id, record)
        log_admin_activity(query.from_user.id, "PAYMENT_APPROVED", member_id, f"{record.get('payment_ref','-')} · {amount}")
        await context.bot.send_message(
            chat_id=record["chat_id"],
            text=("✅ PEMBAYARAN DISETUJUI ADMIN\n"
                  f"ID Transaksi: {record.get('payment_ref', '-')}\n"
                  f"Nominal ditambahkan: Rp{amount:,}".replace(",", ".") +
                  f"\nSaldo Anda sekarang: Rp{balance:,}".replace(",", "."))
        )
        if record.get("kind") == "standalone_topup":
            PENDING_STAGE6.pop(member_id, None)
            persist_pending("payment", member_id, None)
            await query.message.reply_text(f"Top up mandiri member {member_id} disetujui. Saldo baru Rp{balance:,}.".replace(",", "."))
            return
        order_record = {
            "name": record.get("name", "Member"),
            "number_list": record.get("number_list", []),
            "providers": record.get("providers", []),
            "total": int(record.get("total", 0)),
            "vip": bool(record.get("vip", False)),
            "prices": dict(record.get("prices", {})),
            "quantity": int(record.get("quantity", len(record.get("number_list", [])))),
            "promo_id": record.get("promo_id"),
            "promo_provider": record.get("promo_provider"),
            "promo_min_qty": record.get("promo_min_qty"),
            "order_ref": str(record.get("order_ref") or uuid.uuid4().hex),
        }
        remaining = max(0, int(record.get("total", 0)) - balance)
        # Notifikasi ORDERAN ANDA SEDANG DIPROSES hanya dikirim saat admin menekan PROSES.
        queued = await dispatch_order_to_admin(
            context.bot, member_id, order_record, balance,
            int(record.get("total", 0)), remaining
        )
        if queued:
            PENDING_STAGE6.pop(member_id, None)
            persist_pending("payment", member_id, None)
            await context.bot.send_message(
                chat_id=member_id,
                text=(
                    "📥 ORDER ANDA MASUK ANTREAN ADMIN\n"
                    "━━━━━━━━━━━━━━━━━━\n"
                    f"Referensi order: {order_record.get('order_ref', '-') }\n"
                    f"Jumlah: {order_record.get('quantity', len(order_record.get('number_list', [])))} PCS\n"
                    f"Total order: {format_rupiah(int(order_record.get('total', 0)))}\n"
                    f"Saldo setelah top up: {format_rupiah(balance)}\n"
                    f"Sisa pembayaran: {format_rupiah(remaining)}\n\n"
                    "DP sudah diverifikasi dan saldo berhasil ditambahkan. "
                    "Pesanan sekarang menunggu admin menekan KONFIRMASI PROSES. "
                    "LIST belum masuk antrean; antrean dimulai setelah admin mengonfirmasi."
                ).replace(",", ".")
            )
            await query.message.reply_text(
                f"Saldo member {member_id} berhasil ditambahkan. Order menunggu KONFIRMASI PROSES admin; "
                "order belum masuk antrean sampai admin menyetujui."
            )
        else:
            # The top-up is already credited idempotently. Keep the payment record for safe recovery.
            await query.message.reply_text("Saldo sudah ditambahkan, tetapi order belum berhasil masuk antrean. Data pembayaran dipertahankan untuk pemulihan; hubungi admin.")


async def receive_admin_amount(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    message = update.effective_message
    reject_member_id = context.user_data.get("stage6_reject_for")
    if message is not None and reject_member_id is not None and update.effective_user and update.effective_user.id in ADMIN_IDS:
        reason = (message.text or "").strip()
        if reason.lower() in {"/batal", "batal", "cancel"}:
            context.user_data.pop("stage6_reject_for", None)
            await message.reply_text("Penolakan dibatalkan.")
            return True
        if len(reason) < 3:
            await message.reply_text("Alasan minimal 3 karakter. Tulis alasan penolakan atau /batal.")
            return True
        pending = PENDING_STAGE6.get(int(reject_member_id))
        if not pending:
            context.user_data.pop("stage6_reject_for", None)
            await message.reply_text("Pembayaran sudah tidak menunggu verifikasi.")
            return True
        import sqlite3
        proof_ref = str(pending.get("payment_ref") or pending.get("proof_file_id") or f"stage6:{reject_member_id}:{pending.get('chat_id')}:{pending.get('total')}")
        with db_connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO payment_verification_audit(proof_ref,member_id,order_ref,action,amount,admin_id,reason) VALUES(?,?,?,?,?,?,?)",
                (proof_ref, int(reject_member_id), str(pending.get("order_ref") or ""), "REJECTED", 0, int(update.effective_user.id), reason[:240]),
            )
        PENDING_STAGE6.pop(int(reject_member_id), None)
        persist_pending("payment", int(reject_member_id), None)
        log_admin_activity(update.effective_user.id, "PAYMENT_REJECTED", int(reject_member_id), reason[:240])
        context.user_data.pop("stage6_reject_for", None)
        await context.bot.send_message(chat_id=pending["chat_id"], text=f"❌ BUKTI PEMBAYARAN DITOLAK\nID Transaksi: {pending.get('payment_ref', '-')}\nAlasan: {reason[:240]}\nSaldo tidak ditambahkan. Silakan kirim bukti yang benar atau hubungi admin.")
        await message.reply_text(f"Pembayaran member {reject_member_id} ditolak. Alasan dan admin tercatat di riwayat verifikasi.")
        return True
    member_id = context.user_data.get("stage6_amount_for")
    if message is None or member_id is None or update.effective_user.id not in ADMIN_IDS:
        return False
    raw = (message.text or "").strip().replace(".", "").replace(",", "")
    if not raw.isdigit() or not (1 <= int(raw) <= 100_000_000):
        await message.reply_text("Nominal tidak valid. Kirim angka rupiah, misalnya 50000, atau /batal.")
        return True
    record = PENDING_STAGE6.get(int(member_id))
    if not record:
        context.user_data.pop("stage6_amount_for", None)
        await message.reply_text("Data pembayaran sudah tidak tersedia.")
        return True
    amount = int(raw)
    minimum_due = int(record.get("minimum_due", 0) or 0)
    if record.get("kind") == "dues_repayment" and amount != minimum_due:
        await message.reply_text(
            f"Nominal harus tepat sebesar sisa tagihan, yaitu {rupiah(minimum_due)}.",
            reply_markup=cancel_keyboard(),
        )
        return True
    if record.get("kind") not in ("standalone_topup", "dues_repayment") and amount < minimum_due:
        await message.reply_text(f"Nominal terlalu kecil. Minimal kredit untuk memenuhi DP 50% adalah Rp{minimum_due:,}.".replace(",", "."), reply_markup=cancel_keyboard())
        return True
    record["approved_amount"] = amount
    persist_pending("payment", int(member_id), record)
    context.user_data.pop("stage6_amount_for", None)
    approval_label = "✅ SETUJUI PELUNASAN" if record.get("kind") == "dues_repayment" else "✅ SETUJU — TAMBAHKAN SALDO"
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton(approval_label, callback_data=f"stage6:approve:{member_id}")],
        [InlineKeyboardButton("❌ BATAL", callback_data=f"stage6:reject:{member_id}")],
    ])
    ocr_amount = int(record.get("ocr_amount") or 0)
    ocr_note = f"\nNominal terbaca OCR: {rupiah(ocr_amount)}" if ocr_amount else "\nNominal OCR: tidak terbaca/ambigu"
    await message.reply_text(
        f"⚠️ KONFIRMASI VERIFIKASI PEMBAYARAN\nMember: {record.get('name','Member')} (ID {member_id})\n"
        f"Jenis: {'TOP UP SALDO' if record.get('kind') == 'standalone_topup' else 'PELUNASAN TAGIHAN' if record.get('kind') == 'dues_repayment' else 'DP ORDER'}\n"
        f"Nominal yang akan diverifikasi: {rupiah(amount)}\n"
        f"{'Sisa tagihan' if record.get('kind') == 'dues_repayment' else 'Kekurangan untuk mencapai DP 50%'}: {rupiah(minimum_due)}{ocr_note}\n\n"
        "Pastikan foto bukti, nama penerima, nominal, waktu, dan mutasi rekening sudah cocok.",
        reply_markup=keyboard)
    return True


async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user and update.effective_chat and update.effective_chat.type == "private":
        await clear_member_tutorial_notification(context, update.effective_user.id)
        if update.effective_user.id not in ADMIN_IDS:
            await clear_member_notification(context, update.effective_user.id)
    collecting_mid = context.user_data.get("stage8_collect_member")
    for key in ("selected_providers", "vip_requested", "awaiting_number_list", "submitted_number_list", "awaiting_payment", "awaiting_transfer_proof", "stage6_amount_for", "stage8_collect_member", "stage8_input_section", "stage8_success", "stage8_failed", "stage8_draft", "awaiting_standalone_topup_amount", "standalone_topup_requested", "payment_kind", "price_edit_target", "awaiting_special_promo_text", "awaiting_special_promo_photo", "special_promo_input_mode", "provider_promo_draft", "active_provider_promo_id", "active_provider_promo_price", "active_provider_promo_min_qty", "reject_order_member", "reject_prompt_message_id", "emergency_pending", "provider_status_pending", "admin_wallet_adjust_step", "admin_wallet_adjust_draft", "member_reward_draft", "ai_design_slot", "awaiting_ai_design_prompt", "ai_design_draft"):
        context.user_data.pop(key, None)
    if collecting_mid is not None:
        PENDING_STAGE8_COLLECTING.discard(int(collecting_mid))
    if update.effective_message:
        await update.effective_message.reply_text("❌ Proses dibatalkan.")


async def finance_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Laporan pemasukan saja; hanya admin utama."""
    user = update.effective_user
    message = update.effective_message
    if message is None or user is None:
        return
    if user.id not in ADMIN_IDS:
        await message.reply_text("Menu keuangan hanya untuk admin utama.")
        return
    period = (context.args[0].lower() if context.args else "all")
    if period not in ("all", "today", "month"):
        await message.reply_text("Gunakan /keuangan [all|today|month].")
        return
    total, count, rows = finance_report(period)
    title = {"all": "SELURUH WAKTU", "today": "HARI INI", "month": "BULAN INI"}[period]
    lines = [f"📊 REKAP PEMASUKAN DSE — {title}", "", f"Total uang masuk: Rp{total:,}".replace(",", "."), f"Jumlah transaksi: {count}", "", "20 transaksi terbaru:"]
    if rows:
        for created, category, amount, member_name, note in rows:
            lines.append(f"• {created} | {category} | Rp{amount:,}".replace(",", ".") + (f" | {member_name}" if member_name else "") + (f" | {note}" if note else ""))
    else:
        lines.append("Belum ada pemasukan tercatat.")
    lines += ["", "ℹ️ Hanya dana yang sudah diverifikasi admin yang dihitung.", "Saldo member dipisahkan dari kas masuk agar top up tidak dihitung dua kali."]
    await safe_reply_text(message, "\n".join(lines), reply_markup=cancel_keyboard())


async def manual_income_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Catat pemasukan lain yang benar-benar diterima admin."""
    message, user = update.effective_message, update.effective_user
    if message is None or user is None:
        return
    if user.id not in ADMIN_IDS:
        await message.reply_text("Khusus admin utama.")
        return
    if len(context.args) < 2 or not context.args[0].isdigit():
        await message.reply_text("Format: /catatmasuk 100000 keterangan\nHanya catat uang yang benar-benar sudah diterima.", reply_markup=cancel_keyboard())
        return
    amount = int(context.args[0])
    note = " ".join(context.args[1:]).strip()
    if amount <= 0 or amount > 1_000_000_000:
        await message.reply_text("Nominal tidak valid.", reply_markup=cancel_keyboard())
        return
    ref = f"manual:{message.message_id}:{user.id}"
    if record_income(ref, amount, "PEMASUKAN MANUAL", note=note):
        await message.reply_text(f"✅ Pemasukan dicatat: Rp{amount:,}\nKeterangan: {note}".replace(",", "."))
    else:
        await message.reply_text("Transaksi ini sudah pernah dicatat.")


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_message:
        await update.effective_message.reply_text(
            "Gunakan /start untuk membuka menu utama BIOMETRIK DSE."
        )


async def delete_group_promo(context: ContextTypes.DEFAULT_TYPE) -> None:
    data = context.job.data or {}
    try:
        await safe_delete_message(context.bot,chat_id=data["chat_id"], message_id=data["message_id"])
        logger.info("Pesan promo VIP dihapus otomatis dari grup.")
    except Exception as exc:
        # Pesan bisa sudah dihapus manual atau oleh mekanisme rotasi.
        if "Message to delete not found" in str(exc):
            logger.info("Pesan promo sudah tidak ada saat jadwal penghapusan dijalankan.")
        else:
            logger.exception("Gagal menghapus pesan promo VIP; periksa izin bot di grup.")


async def post_group_promo(context: ContextTypes.DEFAULT_TYPE) -> None:
    if not PROMO_GROUP_ID:
        return
    caption = VIP_TEXT + "\n\nKlik /start di chat pribadi bot untuk memesan."
    try:
        if VIP_POSTER_PATH.is_file():
            with VIP_POSTER_PATH.open("rb") as poster:
                sent = await context.bot.send_photo(chat_id=int(PROMO_GROUP_ID), photo=poster,
                    caption=caption, parse_mode=ParseMode.HTML)
        else:
            sent = await context.bot.send_message(chat_id=int(PROMO_GROUP_ID), text=caption,
                parse_mode=ParseMode.HTML)
        context.job_queue.run_once(delete_group_promo, when=600,
            data={"chat_id": sent.chat_id, "message_id": sent.message_id},
            name=f"delete_vip_{sent.message_id}")
        logger.info("Promo VIP diposting ke grup; penghapusan dijadwalkan 10 menit lagi.")
    except Exception:
        logger.exception("Gagal mengirim promo VIP ke grup; periksa PROMO_GROUP_ID dan izin bot.")


def build_group_queue_status_caption() -> str:
    """Build the group queue summary from the same durable order records used by the admin panel."""
    import sqlite3

    with db_connect(timeout=30) as conn:
        rows = conn.execute(
            "SELECT q.member_id,q.member_name,q.status,p.payload "
            "FROM order_queue AS q "
            "LEFT JOIN pending_workflows AS p "
            "ON p.kind='order' AND p.user_id=q.member_id "
            "WHERE q.status IN ('WAITING_ADMIN','PROCESSING') "
            "AND q.recap_sent_at IS NULL "
            "ORDER BY q.queued_at ASC"
        ).fetchall()

    members = {}
    for member_id, stored_name, status, payload in rows:
        uid = int(member_id)
        record = PENDING_STAGE8_ORDERS.get(uid, {})
        if payload:
            try:
                decoded = json.loads(payload)
                if isinstance(decoded, dict):
                    record = decoded
            except (TypeError, ValueError):
                logger.warning("Payload antrian member %s tidak dapat dibaca.", uid)

        raw_quantity = record.get("quantity")
        try:
            quantity = int(raw_quantity or len(record.get("number_list") or []))
        except (TypeError, ValueError):
            quantity = len(record.get("number_list") or [])
        name = str(record.get("name") or stored_name or "Member").strip() or "Member"

        if uid not in members:
            members[uid] = {"name": name, "quantity": 0, "orders": 0}
        members[uid]["quantity"] += max(0, quantity)
        members[uid]["orders"] += 1
        if members[uid]["name"] == "Member" and name != "Member":
            members[uid]["name"] = name

    if not members:
        return "\n".join([
            "📊 <b>STATUS ANTRIAN BIOMETRIK DSE</b>",
            "━━━━━━━━━━━━━━━━━━",
            "👥 JUMLAH MEMBER: <b>0</b>",
            "📭 <b>ANTRIAN KOSONG</b>",
            "🔥 <b>BURUAN ORDER!</b>",
        ])

    total_pcs = sum(item["quantity"] for item in members.values())
    lines = [
        "📊 <b>STATUS ANTRIAN BIOMETRIK DSE</b>",
        "━━━━━━━━━━━━━━━━━━",
        f"👥 JUMLAH MEMBER: <b>{len(members)}</b>",
        f"📦 JUMLAH ORDER: <b>{len(rows)}</b>",
        f"📱 TOTAL ANTRIAN: <b>{total_pcs} PCS</b>",
        "━━━━━━━━━━━━━━━━━━",
    ]
    ordered_members = list(members.values())
    for index, item in enumerate(ordered_members[:14], start=1):
        safe_name = html.escape(item["name"][:28])
        lines.append(f"{index}. <b>{safe_name}</b> — <b>{item['quantity']} PCS</b>")
    if len(ordered_members) > 14:
        lines.append(f"… dan {len(ordered_members) - 14} member lainnya")
    return "\n".join(lines)


async def post_group_queue_status(bot) -> None:
    """Publish the current queue as a GIF beneath the existing group success recap."""
    if not PROMO_GROUP_ID:
        return
    gif = BASE_DIR / "status_antrian.gif"
    if not gif.is_file():
        logger.error("GIF status antrian tidak ditemukan: %s", gif)
        return

    try:
        caption = build_group_queue_status_caption()
    except Exception:
        logger.exception("Gagal membaca data antrian untuk notifikasi grup.")
        return

    async with GROUP_QUEUE_STATUS_LOCK:
        old_id = get_setting("group_queue_status_message_id", "")
        try:
            with gif.open("rb") as gif_file:
                sent = await bot.send_animation(
                    chat_id=int(PROMO_GROUP_ID),
                    animation=gif_file,
                    caption=caption,
                    parse_mode=ParseMode.HTML,
                )
            set_setting("group_queue_status_message_id", str(int(sent.message_id)))
            if old_id and str(old_id).isdigit() and int(old_id) != int(sent.message_id):
                try:
                    await safe_delete_message(bot,
                        chat_id=int(PROMO_GROUP_ID), message_id=int(old_id)
                    )
                except Exception:
                    logger.info("Notifikasi status antrian lama sudah tidak tersedia.")
            logger.info(
                "GIF status antrian grup terkirim: message_id=%s; caption=%s",
                sent.message_id,
                "ANTRIAN KOSONG" if "ANTRIAN KOSONG" in caption else "daftar member dan PCS",
            )
        except Exception:
            logger.exception("Gagal mengirim GIF status antrian ke grup.")


async def post_special_group_promo(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Alternate the required admin poster with the group GIF while provider promos are active."""
    if not PROMO_GROUP_ID:
        return
    chat_id = int(PROMO_GROUP_ID)
    try:
        previous_id = get_setting("group_rotation_message_id", "")
        if previous_id:
            try:
                await safe_delete_message(context.bot,chat_id=chat_id, message_id=int(previous_id))
            except Exception:
                logger.info("Pesan rotasi grup sebelumnya sudah tidak tersedia.")
        promos = get_current_provider_promos()
        photo_file_id = get_setting("special_promo_photo_file_id", "")
        caption = get_setting("special_promo_text", "")
        enabled = get_setting("special_promo_enabled", "0") == "1"
        last_type = get_setting("group_rotation_last_type", "gif")
        show_special = bool(promos) and enabled and bool(photo_file_id) and bool(caption) and last_type != "promo"
        if show_special:
            sent = await context.bot.send_photo(
                chat_id=chat_id, photo=photo_file_id,
                caption=html.escape(caption), parse_mode=ParseMode.HTML,
            )
            if context.job_queue:
                context.job_queue.run_once(
                    delete_group_promo, when=60,
                    data={"chat_id": sent.chat_id, "message_id": sent.message_id},
                    name=f"delete_special_promo_{sent.message_id}",
                )
            set_setting("group_rotation_last_type", "promo")
            logger.info("Poster promo khusus admin diposting sebagai foto+caption.")
        else:
            await notify_members_new_promo(context, "NOTIFIKASI BIOMETRIK DSE")
            import sqlite3
            with db_connect() as conn:
                row = conn.execute(
                    "SELECT chat_id,message_id FROM group_animation_notice WHERE slot=1"
                ).fetchone()
            if not row:
                set_setting("group_rotation_message_id", "")
                set_setting("group_rotation_last_type", "gif")
                await post_group_queue_status(context.bot)
                return
            set_setting("group_rotation_last_type", "gif")
            set_setting("group_rotation_message_id", str(int(row[1])))
            logger.info("GIF notifikasi grup ditampilkan pada rotasi 1 menit.")
            await post_group_queue_status(context.bot)
            return
        set_setting("group_rotation_message_id", str(int(sent.message_id)))
        await post_group_queue_status(context.bot)
    except Exception:
        logger.exception("Gagal menjalankan rotasi poster promo khusus dan GIF di grup.")


async def cleanup_expired_group_provider_promo(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Remove the currently displayed provider-promo notice as soon as no provider promo remains active."""
    if not PROMO_GROUP_ID:
        return
    if get_setting("group_rotation_last_type", "") != "promo":
        return
    if get_current_provider_promos():
        return
    message_id = get_setting("group_rotation_message_id", "")
    if not message_id:
        return
    try:
        await safe_delete_message(context.bot,
            chat_id=int(PROMO_GROUP_ID), message_id=int(message_id)
        )
        logger.info("Notifikasi promo khusus dihapus karena periode seluruh promo provider telah berakhir.")
    except Exception:
        logger.info("Notifikasi promo khusus sudah tidak tersedia saat masa promo berakhir.")
    set_setting("group_rotation_message_id", "")
    set_setting("group_rotation_last_type", "gif")


async def post_init(app: Application) -> None:
    if app.job_queue:
        app.job_queue.run_repeating(
            runtime_health_watchdog, interval=900, first=45,
            name="runtime_health_watchdog_15m",
        )
    if app.job_queue and PROMO_GROUP_ID:
        jakarta = ZoneInfo("Asia/Jakarta")
        app.job_queue.run_daily(cleanup_daily_success_recap,time=dt_time(hour=0,minute=0,tzinfo=jakarta),name="cleanup_daily_success_recap_midnight")
        for hour in (8, 10, 12, 14, 16, 18, 20, 22):
            app.job_queue.run_daily(
                post_group_promo,
                time=dt_time(hour=hour, minute=0, tzinfo=jakarta),
                name=f"promo_vip_group_{hour:02d}00",
            )
        app.job_queue.run_repeating(
            post_special_group_promo,
            interval=60,
            first=5,
            name="group_provider_promo_rotation_60s",
        )
        app.job_queue.run_repeating(
            retry_pending_group_success_recaps,
            interval=60,
            first=60,
            name="retry_pending_group_success_recaps_60s",
        )
        app.job_queue.run_repeating(
            cleanup_expired_group_provider_promo,
            interval=10,
            first=10,
            name="cleanup_expired_group_provider_promo_10s",
        )
        app.job_queue.run_repeating(
            cleanup_expired_free_registration_bonuses,
            interval=60,
            first=5,
            name="cleanup_expired_free_registration_bonuses_60s",
        )
        logger.info("Promo dasar tetap aktif tiap 2 jam; poster promo khusus admin dan GIF bergantian setiap 1 menit selama promo provider aktif.")
        # Pastikan panel utama grup selalu tersedia setelah bot mulai.
        try:
            await upsert_group_announcement(
                None, app, chat_id_override=int(PROMO_GROUP_ID)
            )
            await remove_automatic_member_rewards_campaign(app.bot)
            logger.info("Panel utama grup berhasil dipasang/diperbarui saat bot mulai.")
        except Exception:
            logger.exception("Gagal memasang panel utama grup saat bot mulai.")
        # Bersihkan GIF rotasi lama saat startup; rotasi 60 detik akan mengirim versi terbaru.
        try:
            await clear_group_animation_notice(app.bot)
            set_setting("group_rotation_message_id", "")
            set_setting("group_rotation_last_type", "gif")
            await post_group_queue_status(app.bot)
        except Exception:
            logger.exception("Gagal membersihkan GIF rotasi lama dari grup.")
    elif not PROMO_GROUP_ID:
        logger.warning("ID grup promo belum diatur. Atur PROMO_GROUP_ID atau ID_GROUP_PROMO.")
    else:
        logger.error("JobQueue tidak tersedia; pastikan python-telegram-bot[job-queue] terpasang.")


async def notify_group_health_issue(bot, category: str, detail: str, cooldown_seconds: int = 900) -> None:
    """Send throttled operational alerts to the group only; never to member private chats."""
    if not PROMO_GROUP_ID:
        return
    loop = asyncio.get_running_loop()
    now = loop.time()
    previous = HEALTH_ALERT_LAST_SENT.get(category, 0.0)
    if now - previous < cooldown_seconds:
        return
    HEALTH_ALERT_LAST_SENT[category] = now
    try:
        await bot.send_message(
            chat_id=int(PROMO_GROUP_ID),
            text=(
                "⚠️ <b>PEMANTAUAN OTOMATIS BIOMETRIK DSE</b>\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"Kategori: <b>{html.escape(category)}</b>\n"
                f"Keterangan: {html.escape(str(detail)[:500])}\n\n"
                "Bot mencatat kendala dan tidak akan mengulang transaksi atau mengubah saldo secara otomatis."
            ),
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )
    except Exception:
        logger.exception("Gagal mengirim peringatan kesehatan bot ke grup.")


async def runtime_health_watchdog(context: ContextTypes.DEFAULT_TYPE) -> None:
    """Read-only watchdog for the persistent volume, SQLite integrity, and free space."""
    import shutil
    issues = []
    try:
        if not DB_DIR.is_dir():
            issues.append(f"Folder penyimpanan persisten tidak tersedia: {DB_DIR}")
        elif not DB_PATH.is_file():
            issues.append("File database persisten tidak ditemukan; bot tidak membuat database pengganti.")
        else:
            free_bytes = shutil.disk_usage(DB_DIR).free
            if free_bytes < 100 * 1024 * 1024:
                issues.append(f"Sisa ruang volume rendah: {free_bytes // (1024 * 1024)} MiB.")
            with db_connect(timeout=5) as conn:
                result = conn.execute("PRAGMA quick_check").fetchone()
            if not result or str(result[0]).lower() != "ok":
                issues.append(f"Pemeriksaan SQLite tidak normal: {result[0] if result else 'tidak ada hasil'}")
        if issues:
            detail = " | ".join(issues)
            logger.critical("AUTO-HEALTHCHECK: %s", detail)
            await notify_group_health_issue(context.bot, "DATABASE/VOLUME", detail)
        else:
            logger.info("AUTO-HEALTHCHECK OK: volume tersedia, SQLite quick_check OK, ruang disk mencukupi.")
    except Exception as exc:
        logger.exception("AUTO-HEALTHCHECK gagal memeriksa database/volume.")
        await notify_group_health_issue(context.bot, "HEALTHCHECK ERROR", str(exc))


async def global_error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Classify uncaught errors, log them, and throttle operational alerts to the group."""
    error = context.error
    if error is None:
        logger.error("Update gagal tanpa detail exception. update=%r", update)
        return
    transient = isinstance(error, NetworkError)
    level = logging.WARNING if transient else logging.ERROR
    logger.log(
        level,
        "Unhandled Telegram update error. transient=%s update_type=%s update_id=%s error_type=%s error=%s",
        transient,
        type(update).__name__,
        getattr(update, "update_id", None),
        type(error).__name__,
        str(error)[:500],
        exc_info=(type(error), error, error.__traceback__),
    )
    category = "TELEGRAM NETWORK" if transient else "APPLICATION ERROR"
    await notify_group_health_issue(
        context.bot, category,
        f"{type(error).__name__}: {str(error)[:350]}",
    )


def main() -> None:
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN belum diatur pada Environment Variables.")

    init_db()
    audit_member_reward_integrity()
    restore_pending_workflows()
    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .connect_timeout(20)
        .read_timeout(40)
        .write_timeout(40)
        .pool_timeout(20)
        .media_write_timeout(300)
        .post_init(post_init)
        .build()
    )
    # Run first for every update so member messages and all inline-button
    # callbacks refresh the two-minute inactivity timer without blocking handlers.
    app.add_error_handler(global_error_handler)
    app.add_handler(TypeHandler(Update, track_member_panel_activity), group=-1)
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("keuangan", finance_command))
    app.add_handler(CommandHandler("catatmasuk", manual_income_command))
    app.add_handler(CommandHandler("menu", group_menu))
    app.add_handler(CommandHandler("ordergrup", group_order_command))
    app.add_handler(CallbackQueryHandler(group_panel_callback, pattern=r"^gpanel:(menu|promo|dpinfo|listformat)$"))
    app.add_handler(CallbackQueryHandler(group_order_callback, pattern=r"^group:order$"))
    app.add_handler(CallbackQueryHandler(group_order_mode_callback, pattern=r"^gpanel:(normal|vip)$"))
    app.add_handler(CallbackQueryHandler(group_provider_select_callback, pattern=r"^gselect:(normal|vip):(im3|3id|smartfren|xl_axis)$"))
    app.add_handler(CallbackQueryHandler(group_provider_add_callback, pattern=r"^gadd:(normal|vip)$"))
    app.add_handler(CallbackQueryHandler(group_provider_done_callback, pattern=r"^gdone:(normal|vip)$"))
    app.add_handler(CallbackQueryHandler(group_provider_cancel_callback, pattern=r"^gcancel:order$"))
    app.add_handler(CallbackQueryHandler(group_member_menu_callback, pattern=r"^gmenu:(topup|history|topup_history|queue|vip|stats|rewards|ranking|contact|service|notifications)$"))
    app.add_handler(CallbackQueryHandler(menu_callback, pattern=r"^menu:"))
    app.add_handler(CallbackQueryHandler(order_panel_callback, pattern=r"^orderpanel:"))
    app.add_handler(CallbackQueryHandler(tutorial_done_callback, pattern=r"^tutorial:start$"))
    app.add_handler(CallbackQueryHandler(admin_reward_callback, pattern=r"^adminreward:"))
    app.add_handler(CallbackQueryHandler(admin_provider_promo_callback, pattern=r"^adminpromo:"))
    app.add_handler(CallbackQueryHandler(admin_menu_callback, pattern=r"^admin:"))
    app.add_handler(CallbackQueryHandler(admin_transaction_history_callback, pattern=r"^adminhist:(all|today|yesterday|7days|month)$"))
    app.add_handler(CallbackQueryHandler(admin_wallet_adjust_callback, pattern=r"^adminwallet:(start|mode:(add|subtract)|confirm|cancel)$"))
    app.add_handler(CallbackQueryHandler(admin_provider_callback, pattern=r"^adminprov:(list|select|outage|reason|restore|confirm|cancel)(?::(im3|3id|smartfren|xl_axis))?(?::(network|registration|maintenance|other))?$"))
    app.add_handler(CallbackQueryHandler(admin_emergency_callback, pattern=r"^adminemergency:"))
    app.add_handler(CallbackQueryHandler(admin_price_callback, pattern=r"^adminprice:(provider:(im3|3id|smartfren|xl_axis)|mode:(im3|3id|smartfren|xl_axis):(normal|vip)|list|history|confirm|cancel)$"))
    app.add_handler(CommandHandler("batal", cancel_command))
    app.add_handler(CallbackQueryHandler(provider_selected, pattern=r"^provider:"))
    app.add_handler(CallbackQueryHandler(stage6_admin_callback, pattern=r"^stage6:(amount|approve|reject):\d+$"))
    app.add_handler(CallbackQueryHandler(stage6_history_callback, pattern=r"^stage6:history$"))
    app.add_handler(CallbackQueryHandler(stage5_admin_callback, pattern=r"^stage5:(copy|confirm|process|cancel|reject):\d+$"))
    app.add_handler(CallbackQueryHandler(stage8_admin_callback, pattern=r"^stage8:(send|cancel|inputall|allok|allfail|preview|copy|history|resend|paidconfirm|cancelpaid):\d+$"))
    app.add_handler(CallbackQueryHandler(stage8_dues_callback, pattern=r"^stage8:dues:(0|[1-9][0-9]*|history)$"))
    app.add_handler(CallbackQueryHandler(stage8_member_paydue_callback, pattern=r"^stage8:paydue:\d+$"))
    # Hapus kartu notifikasi admin setelah tombol aksi dipakai; panel navigasi tetap.
    app.add_handler(CallbackQueryHandler(remove_clicked_admin_notification, pattern=r"^(stage5:|stage6:(amount|approve|reject):|stage8:(send|cancel|inputall|allok|allfail|preview|copy|history|resend):)"), group=1)
    app.add_handler(MessageHandler(filters.Regex(r"^(👥 PANEL MEMBER & KEUANGAN|⚙️ PANEL PROVIDER & PROMO|📋 PANEL ORDER & PEMBAYARAN|🤖 AI DESIGN MENU & TEKS|🛠️ AI PERBAIKAN BOT)$"), admin_reply_keyboard_handler))
    app.add_handler(MessageHandler(filters.Regex(r"^(🟦 PANEL MENU|🟨 PANEL ORDER)$"), member_reply_keyboard_handler))
    app.add_handler(MessageHandler(filters.PHOTO, receive_payment_proof))
    app.add_handler(MessageHandler(filters.Document.ALL, receive_number_list))
    # Handler teks umum menangani dua kondisi: input nominal admin dan list member.
    # receive_number_list memanggil receive_admin_amount terlebih dahulu.
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, receive_number_list))

    logger.info("BIOMETRIK DSE berjalan. Tahap 6: verifikasi admin dan penambahan saldo.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()