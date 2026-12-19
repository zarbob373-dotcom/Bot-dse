"""BIOMETRIK DSE V4.3 - admin result-list intake and automatic recap workflow.

Aturan hasil: ICCID diterima/masuk = BELUM AKTIF; penolakan = alasan asli IOH;
respons tidak jelas/tidak terverifikasi = UNKNOWN. Tidak melakukan biometrik atau registrasi.
Admin dapat mengirim satu list hasil per order; BOT memvalidasi format, menyusun rekap dan pembayaran. Input admin dicatat terpisah dari respons API asli IOH.
"""

BOT_VERSION = "4.3"

import asyncio
import io
import logging
import os
import re
import json
import uuid
import shutil
import sqlite3
from pathlib import Path
from datetime import time as dt_time
from zoneinfo import ZoneInfo

from PIL import Image
try:
    import pytesseract
except ImportError:
    pytesseract = None

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup, Update
from telegram.constants import ChatAction, ParseMode
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

BASE_DIR = Path(__file__).resolve().parent
POSTER_PATH = BASE_DIR / "biometrik_dse_menu.png"
VIP_POSTER_PATH = BASE_DIR / "promo_vip_dse.png"
PROMO_GROUP_ID = (os.getenv("PROMO_GROUP_ID") or os.getenv("ID_GROUP_PROMO") or "").strip()
QRIS_PATH = BASE_DIR / "qris_dse_store.jpg"
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
BOT_USERNAME = os.getenv("BOT_USERNAME", "BioRegDSEBot").strip().lstrip("@")
DANA_NUMBER = "089673476666"
ADMIN_IDS = {int(x.strip()) for x in (os.getenv("ADMIN_IDS") or os.getenv("ID_ADMIN") or "").split(",") if x.strip().isdigit()}

# Deliberately fail-closed: no unofficial URL or guessed API contract is accepted.
IOH_API_ENABLED = (os.getenv("IOH_API_ENABLED", "0").strip() == "1")
IOH_API_BASE_URL = (os.getenv("IOH_API_BASE_URL") or "").strip()
IOH_API_TOKEN = (os.getenv("IOH_API_TOKEN") or "").strip()

# Railway: set DATA_DIR to the mounted persistent-volume path (for example /data).
DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR))).expanduser()
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "biometrik_dse.sqlite3"
PENDING_STAGE6 = {}
PENDING_STAGE8_ORDERS = {}  # payment proof awaiting admin decision; keyed by member Telegram ID
PENDING_STAGE8_COLLECTING = set()
PENDING_STAGE8_ADMIN_INPUT = {}  # admin_id -> member_id awaiting combined result list
STAGE8_SENDING = set()  # prevent duplicate recap delivery / double debit
STAGE5_PROCESS_NOTIFIED = set()  # member IDs already notified for processing
PENDING_STAGE8_DRAFTS = {}  # member_id -> validated result draft, persisted in SQLite


def init_db() -> None:
    import sqlite3
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS member_balances (
            user_id INTEGER PRIMARY KEY, balance INTEGER NOT NULL DEFAULT 0)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS member_registry (
            user_id INTEGER PRIMARY KEY, username TEXT NOT NULL DEFAULT '',
            full_name TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'ACTIVE',
            is_vip INTEGER NOT NULL DEFAULT 0,
            first_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS member_phone_numbers (
            member_id INTEGER NOT NULL, phone TEXT NOT NULL,
            first_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY(member_id,phone))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS stage8_recap (
            id INTEGER PRIMARY KEY AUTOINCREMENT, member_id INTEGER NOT NULL,
            member_name TEXT, total_charge INTEGER NOT NULL, wallet_used INTEGER NOT NULL,
            remaining_due INTEGER NOT NULL, success_count INTEGER NOT NULL,
            failed_count INTEGER NOT NULL, details TEXT NOT NULL, is_paid INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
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
        conn.execute("""CREATE TABLE IF NOT EXISTS order_claims (
            member_id INTEGER PRIMARY KEY, order_ref TEXT NOT NULL UNIQUE,
            admin_id INTEGER NOT NULL DEFAULT 0, claimed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS order_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_ref TEXT NOT NULL,
            member_id INTEGER NOT NULL, actor_id INTEGER, action TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS notification_outbox (
            ref TEXT PRIMARY KEY, chat_id INTEGER NOT NULL, message_text TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'PENDING', attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            sent_at TEXT)""")
        recap_columns = {row[1] for row in conn.execute("PRAGMA table_info(stage8_recap)").fetchall()}
        if "order_ref" not in recap_columns:
            conn.execute("ALTER TABLE stage8_recap ADD COLUMN order_ref TEXT")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_stage8_recap_order_ref ON stage8_recap(order_ref) WHERE order_ref IS NOT NULL")
        conn.execute("""CREATE TABLE IF NOT EXISTS provider_status (
            provider_key TEXT PRIMARY KEY, status TEXT NOT NULL DEFAULT 'normal', note TEXT NOT NULL DEFAULT '')""")
        conn.execute("""CREATE TABLE IF NOT EXISTS provider_prices (
            provider_key TEXT NOT NULL, mode TEXT NOT NULL, price INTEGER NOT NULL CHECK(price > 0),
            PRIMARY KEY(provider_key, mode))""")
        defaults = {'emergency_mode':'0'}
        for key, value in defaults.items():
            conn.execute('INSERT OR IGNORE INTO dse_settings(key,value) VALUES(?,?)', (key, value))
        normal = {'im3':4500,'3id':4500,'smartfren':4500,'xl_axis':5500}
        vip = {'im3':4000,'3id':4000,'smartfren':4000,'xl_axis':4800}
        for key, price in normal.items():
            conn.execute('INSERT OR IGNORE INTO provider_prices(provider_key,mode,price) VALUES(?,?,?)',(key,'normal',price))
        for key, price in vip.items():
            conn.execute('INSERT OR IGNORE INTO provider_prices(provider_key,mode,price) VALUES(?,?,?)',(key,'vip',price))
        for key in normal:
            conn.execute("INSERT OR IGNORE INTO provider_status(provider_key,status) VALUES(?,'normal')",(key,))
        # Operasional tambahan: status layanan, komplain, audit admin, backup, dan ICCID evidence.
        conn.execute("""CREATE TABLE IF NOT EXISTS service_status (
            id INTEGER PRIMARY KEY CHECK(id=1), status TEXT NOT NULL DEFAULT 'NORMAL',
            note TEXT NOT NULL DEFAULT '', updated_by INTEGER, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("INSERT OR IGNORE INTO service_status(id,status,note) VALUES(1,'NORMAL','')")
        conn.execute("""CREATE TABLE IF NOT EXISTS member_complaints (
            id INTEGER PRIMARY KEY AUTOINCREMENT, member_id INTEGER NOT NULL, order_ref TEXT NOT NULL DEFAULT '',
            message TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'BARU', admin_reply TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS admin_audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, admin_id INTEGER NOT NULL, action TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS backup_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT NOT NULL, status TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS ioh_iccid_checks (
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_ref TEXT NOT NULL, phone_masked TEXT NOT NULL,
            iccid_last4 TEXT NOT NULL, attempt INTEGER NOT NULL CHECK(attempt IN (1,2)),
            status TEXT NOT NULL CHECK(status IN ('BELUM AKTIF','DITOLAK','UNKNOWN')),
            raw_response TEXT NOT NULL, checked_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(order_ref,phone_masked,attempt))""")
        # Hasil yang dikirim admin disimpan terpisah; tidak pernah disamarkan sebagai respons API IOH.
        conn.execute("""CREATE TABLE IF NOT EXISTS admin_result_submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT, order_ref TEXT NOT NULL UNIQUE,
            member_id INTEGER NOT NULL, admin_id INTEGER NOT NULL,
            raw_list TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")



def register_member(user) -> None:
    """Register/update a Telegram member without changing VIP/block status."""
    if not user:
        return
    full_name = " ".join(x for x in [user.first_name, user.last_name] if x).strip()
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""INSERT INTO member_registry(user_id,username,full_name)
            VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET
            username=excluded.username, full_name=excluded.full_name,
            last_seen=CURRENT_TIMESTAMP""",
            (int(user.id), user.username or "", full_name))


def member_export_rows(filter_name: str) -> list[str]:
    clauses = {
        "all": "1=1", "active": "m.status='ACTIVE'",
        "vip": "m.is_vip=1 AND m.status='ACTIVE'", "blocked": "m.status='BLOCKED'",
    }
    where = clauses.get(filter_name, clauses["all"])
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute(
            f"SELECT DISTINCT p.phone FROM member_phone_numbers p "
            f"JOIN member_registry m ON m.user_id=p.member_id WHERE {where} ORDER BY p.phone"
        ).fetchall()
    return [str(row[0]) for row in rows]


def audit_admin(admin_id: int, action: str, detail: str = "") -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("INSERT INTO admin_audit_log(admin_id,action,detail) VALUES(?,?,?)",
                     (int(admin_id), action, detail[:1000]))


async def show_member_export_menu(message) -> None:
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("📋 SEMUA NOMOR MEMBER", callback_data="adminexport:all")],
        [InlineKeyboardButton("🟢 MEMBER AKTIF", callback_data="adminexport:active")],
        [InlineKeyboardButton("👑 MEMBER VIP", callback_data="adminexport:vip")],
        [InlineKeyboardButton("⛔ MEMBER DIBLOKIR", callback_data="adminexport:blocked")],
        [InlineKeyboardButton("❌ BATAL", callback_data="admin:home")],
    ])
    await message.reply_text("📤 SALIN LIST MEMBER\nPilih kategori ekspor. File hanya berisi nomor HP yang pernah dikirim melalui order, satu nomor per baris.", reply_markup=kb)


async def admin_member_export_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q:
        return
    if q.from_user.id not in ADMIN_IDS or not q.message or q.message.chat.type != "private":
        await q.answer("Akses khusus admin.", show_alert=True)
        return
    await q.answer()
    category = q.data.split(":", 1)[1]
    if category not in {"all", "active", "vip", "blocked"}:
        return
    rows = member_export_rows(category)
    audit_admin(q.from_user.id, "EXPORT_MEMBER_LIST", f"filter={category}; count={len(rows)}")
    if not rows:
        await q.message.reply_text("Belum ada data pada kategori tersebut.")
        return
    # File content contains only phone numbers, no title, caption, emoji, or explanatory text.
    payload = ("\n".join(rows) + "\n").encode("utf-8")
    filename = f"member_{category}.txt"
    await q.message.reply_document(document=io.BytesIO(payload), filename=filename)


def set_service_status(status: str, note: str, admin_id: int) -> None:
    if status not in {"NORMAL", "SIBUK", "PEMELIHARAAN"}:
        raise ValueError("Status layanan tidak valid")
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("UPDATE service_status SET status=?,note=?,updated_by=?,updated_at=CURRENT_TIMESTAMP WHERE id=1", (status,note,admin_id))
        conn.execute("INSERT INTO admin_audit_log(admin_id,action,detail) VALUES(?,?,?)", (admin_id,"SERVICE_STATUS",f"{status}: {note}"))

def get_service_status() -> tuple[str,str,str]:
    with sqlite3.connect(DB_PATH) as conn:
        row=conn.execute("SELECT status,note,updated_at FROM service_status WHERE id=1").fetchone()
    return row or ("UNKNOWN","Status belum tersedia","")

def create_database_backup() -> Path:
    """Consistent SQLite backup; store on persistent DATA_DIR/backups."""
    backup_dir=DATA_DIR / "backups"
    backup_dir.mkdir(parents=True,exist_ok=True)
    target=backup_dir / f"biometrik_dse_{__import__('datetime').datetime.now().strftime('%Y%m%d_%H%M%S')}.sqlite3"
    src=sqlite3.connect(DB_PATH)
    dst=sqlite3.connect(target)
    try:
        src.backup(dst)
        dst.execute("PRAGMA integrity_check")
        result=dst.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise RuntimeError(f"Backup integrity_check: {result}")
    finally:
        dst.close(); src.close()
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("INSERT INTO backup_log(path,status,detail) VALUES(?,?,?)", (str(target),"SUCCESS","SQLite backup + integrity_check ok"))
    return target

async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    status,note,updated=get_service_status()
    await update.effective_message.reply_text(f"🚦 STATUS LAYANAN BIOMETRIK DSE\nStatus: {status}\nInfo: {note or '-'}\nPembaruan: {updated or '-'}\n\nPemeriksaan otomatis IOH: BELUM TERHUBUNG (akses resmi belum dikonfigurasi).")

async def complaint_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    msg=" ".join(context.args).strip()
    if not msg:
        await update.effective_message.reply_text("Kirim komplain dengan format: /komplain [pesan komplain]\nContoh: /komplain Mohon cek order DSE-123")
        return
    uid=update.effective_user.id
    with sqlite3.connect(DB_PATH) as conn:
        cur=conn.execute("INSERT INTO member_complaints(member_id,message) VALUES(?,?)",(uid,msg))
        complaint_id=cur.lastrowid
    await update.effective_message.reply_text(f"✅ Komplain #{complaint_id} tercatat dengan status BARU. Admin akan meninjau.")
    for admin in ADMIN_IDS:
        try:
            await context.bot.send_message(admin,f"📨 KOMPLAIN BARU #{complaint_id}\nMember: {uid}\nPesan: {msg}")
        except Exception:
            logger.exception("Gagal mengirim notifikasi komplain ke admin %s",admin)

async def backup_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id not in ADMIN_IDS:
        await update.effective_message.reply_text("Akses khusus admin."); return
    try:
        target=create_database_backup()
        with sqlite3.connect(DB_PATH) as conn:
            conn.execute("INSERT INTO admin_audit_log(admin_id,action,detail) VALUES(?,?,?)",(update.effective_user.id,"MANUAL_BACKUP",str(target)))
        await update.effective_message.reply_text(f"✅ Backup database berhasil.\nFile: {target.name}\nLokasi: DATA_DIR/backups")
    except Exception as exc:
        logger.exception("Backup database gagal")
        await update.effective_message.reply_text(f"❌ Backup gagal: {exc}")

async def setstatus_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if update.effective_user.id not in ADMIN_IDS:
        await update.effective_message.reply_text("Akses khusus admin."); return
    if not context.args or context.args[0].upper() not in {"NORMAL","SIBUK","PEMELIHARAAN"}:
        await update.effective_message.reply_text("Format: /setstatus NORMAL|SIBUK|PEMELIHARAAN [keterangan]"); return
    status=context.args[0].upper(); note=" ".join(context.args[1:])
    set_service_status(status,note,update.effective_user.id)
    await update.effective_message.reply_text(f"✅ Status layanan diubah menjadi {status}.")


def persist_pending(kind: str, user_id: int, record: dict | None) -> None:
    """Persist critical pending workflows so they survive process restarts."""
    import sqlite3
    with sqlite3.connect(DB_PATH) as conn:
        if record is None:
            conn.execute("DELETE FROM pending_workflows WHERE kind=? AND user_id=?", (kind, int(user_id)))
        else:
            payload = json.dumps(record, ensure_ascii=False, separators=(",", ":"))
            conn.execute("INSERT INTO pending_workflows(kind,user_id,payload) VALUES(?,?,?) "
                         "ON CONFLICT(kind,user_id) DO UPDATE SET payload=excluded.payload,updated_at=CURRENT_TIMESTAMP",
                         (kind, int(user_id), payload))


def restore_pending_workflows() -> None:
    import sqlite3
    with sqlite3.connect(DB_PATH) as conn:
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
                if record.get("processing_notified"):
                    STAGE5_PROCESS_NOTIFIED.add(int(user_id))
            elif kind == "draft":
                PENDING_STAGE8_DRAFTS[int(user_id)] = record
        except Exception:
            logger.exception("Gagal memulihkan workflow %s untuk user %s", kind, user_id)




def claim_order(member_id: int, admin_id: int) -> bool:
    """Atomically lease a pending order to one admin; stale leases reset on restart."""
    import sqlite3
    order = PENDING_STAGE8_ORDERS.get(int(member_id))
    if not order:
        return False
    order_ref = str(order.get("order_ref") or "")
    if not order_ref:
        return False
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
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
    with sqlite3.connect(DB_PATH) as conn:
        if admin_id is None:
            conn.execute("DELETE FROM order_claims WHERE member_id=?", (int(member_id),))
        else:
            conn.execute("DELETE FROM order_claims WHERE member_id=? AND admin_id=?", (int(member_id), int(admin_id)))


def save_stage8_draft(member_id: int, draft: dict) -> None:
    PENDING_STAGE8_DRAFTS[int(member_id)] = draft
    persist_pending("draft", int(member_id), draft)


def remove_stage8_draft(member_id: int) -> None:
    PENDING_STAGE8_DRAFTS.pop(int(member_id), None)
    persist_pending("draft", int(member_id), None)


def finalize_order_once(ref: str, user_id: int, wallet_amount: int, recap: tuple, outbox_text: str = "") -> tuple[int, bool]:
    """Atomically debit wallet, store recap, and queue notification exactly once."""
    if wallet_amount < 0:
        raise ValueError("Debit tidak boleh negatif")
    import sqlite3
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        existing = conn.execute("SELECT 1 FROM wallet_debit_ledger WHERE ref=?", (ref,)).fetchone()
        if existing:
            if outbox_text:
                conn.execute("INSERT OR IGNORE INTO notification_outbox(ref,chat_id,message_text) VALUES(?,?,?)",
                             (f"order-recap:{ref}", int(user_id), outbox_text))
            row = conn.execute("SELECT balance FROM member_balances WHERE user_id=?", (user_id,)).fetchone()
            conn.commit()
            return (int(row[0]) if row else 0), False
        row = conn.execute("SELECT balance FROM member_balances WHERE user_id=?", (user_id,)).fetchone()
        balance = int(row[0]) if row else 0
        if wallet_amount > balance:
            conn.rollback()
            raise ValueError("Saldo tidak mencukupi untuk debit")
        if wallet_amount:
            conn.execute("UPDATE member_balances SET balance=balance-? WHERE user_id=?", (wallet_amount, user_id))
        after = balance - int(wallet_amount)
        conn.execute("INSERT INTO wallet_debit_ledger(ref,user_id,amount) VALUES(?,?,?)", (ref,user_id,wallet_amount))
        conn.execute("INSERT OR IGNORE INTO wallet_transactions(ref,user_id,kind,amount,balance_before,balance_after,note) VALUES(?,?,?,?,?,?,?)", (f"debit:{ref}",user_id,"ORDER_DEBIT",int(wallet_amount),balance,after,"Biaya nomor sukses"))
        conn.execute("INSERT OR IGNORE INTO stage8_recap(order_ref,member_id,member_name,total_charge,wallet_used,remaining_due,success_count,failed_count,details,is_paid) VALUES(?,?,?,?,?,?,?,?,?,?)", (ref, *recap))
        if outbox_text:
            conn.execute("INSERT OR IGNORE INTO notification_outbox(ref,chat_id,message_text) VALUES(?,?,?)", (f"order-recap:{ref}", int(user_id), outbox_text))
        row = conn.execute("SELECT balance FROM member_balances WHERE user_id=?", (user_id,)).fetchone()
        conn.commit()
        return (int(row[0]) if row else 0), True



def get_outbox_status(ref: str) -> str | None:
    import sqlite3
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
        row = conn.execute("SELECT status FROM notification_outbox WHERE ref=?", (ref,)).fetchone()
    return str(row[0]) if row else None


async def send_pending_outbox(bot, limit: int = 20) -> int:
    """Retry durable notifications; Telegram delivery is at-least-once."""
    import sqlite3
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
        rows = conn.execute("SELECT ref,chat_id,message_text FROM notification_outbox WHERE status='PENDING' ORDER BY created_at LIMIT ?", (int(limit),)).fetchall()
    sent_count = 0
    for ref, chat_id, message_text in rows:
        try:
            await safe_send_message(bot, chat_id=int(chat_id), text=message_text)
            with sqlite3.connect(DB_PATH, timeout=30) as conn:
                conn.execute("UPDATE notification_outbox SET status='SENT',sent_at=CURRENT_TIMESTAMP,last_error='' WHERE ref=? AND status='PENDING'", (ref,))
            sent_count += 1
        except Exception as exc:
            logger.exception("Outbox %s gagal dikirim; akan dicoba ulang.", ref)
            with sqlite3.connect(DB_PATH, timeout=30) as conn:
                conn.execute("UPDATE notification_outbox SET attempts=attempts+1,last_error=? WHERE ref=? AND status='PENDING'", (str(exc)[:500], ref))
    return sent_count

def debit_wallet_once(ref: str, user_id: int, amount: int) -> tuple[int, bool]:
    """Atomically debit wallet once; never permits a negative balance."""
    if amount < 0:
        raise ValueError("Debit tidak boleh negatif")
    import sqlite3
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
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


def get_setting(key: str, default: str = "") -> str:
    import sqlite3
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute("SELECT value FROM dse_settings WHERE key=?", (key,)).fetchone()
    return str(row[0]) if row else default


def set_setting(key: str, value: str) -> None:
    import sqlite3
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("INSERT INTO dse_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))


def emergency_active() -> bool:
    return get_setting("emergency_mode", "0") == "1"


def provider_status(key: str) -> str:
    import sqlite3
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute("SELECT status FROM provider_status WHERE provider_key=?", (key,)).fetchone()
    return str(row[0]) if row else "normal"


def set_provider_status(key: str, status: str, note: str = "") -> None:
    if key not in PROVIDERS or status not in {"normal", "maintenance", "outage", "inactive"}:
        raise ValueError("Status/provider tidak valid")
    import sqlite3
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("INSERT INTO provider_status(provider_key,status,note) VALUES(?,?,?) ON CONFLICT(provider_key) DO UPDATE SET status=excluded.status,note=excluded.note", (key,status,note[:250]))


def get_price(key: str, vip: bool = False) -> int:
    import sqlite3
    mode = "vip" if vip else "normal"
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute("SELECT price FROM provider_prices WHERE provider_key=? AND mode=?", (key,mode)).fetchone()
    if row:
        return int(row[0])
    return ({"im3":4000,"3id":4000,"smartfren":4000,"xl_axis":4800} if vip else {"im3":4500,"3id":4500,"smartfren":4500,"xl_axis":5500})[key]


def set_price(key: str, mode: str, price: int) -> None:
    if key not in PROVIDERS or mode not in {"normal","vip"} or not 1 <= int(price) <= 10000000:
        raise ValueError("Harga/provider tidak valid")
    import sqlite3
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("INSERT INTO provider_prices(provider_key,mode,price) VALUES(?,?,?) ON CONFLICT(provider_key,mode) DO UPDATE SET price=excluded.price", (key,mode,int(price)))


def get_balance(user_id: int) -> int:
    import sqlite3
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute("SELECT balance FROM member_balances WHERE user_id=?", (user_id,)).fetchone()
        return int(row[0]) if row else 0


def get_member_outstanding_due(user_id: int) -> int:
    """Total tagihan order yang belum lunas untuk member."""
    import sqlite3
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT COALESCE(SUM(remaining_due),0) FROM stage8_recap WHERE member_id=? AND is_paid=0 AND remaining_due>0",
            (int(user_id),),
        ).fetchone()
    return int(row[0] or 0)


def member_has_pending_order(user_id: int) -> bool:
    return int(user_id) in PENDING_STAGE8_ORDERS


def add_balance(user_id: int, amount: int) -> int:
    if int(amount) <= 0:
        raise ValueError("Nominal penambahan saldo harus positif")
    import sqlite3
    ref = f"manual-credit:{user_id}:{uuid.uuid4().hex}"
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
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
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO finance_income(ref,member_id,member_name,amount,category,note) VALUES(?,?,?,?,?,?)",
            (ref, member_id, member_name, int(amount), category, note),
        )
        return cur.rowcount == 1


def credit_member_topup_once(ref: str, member_id: int, amount: int, member_name: str) -> tuple[int, bool]:
    """Kredit saldo dan catat kas dalam satu transaksi SQLite yang idempoten."""
    if amount <= 0:
        raise ValueError("Nominal top up harus lebih dari nol")
    import sqlite3
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            "INSERT OR IGNORE INTO finance_income(ref,member_id,member_name,amount,category,note) VALUES(?,?,?,?,?,?)",
            (ref, member_id, member_name, int(amount), "TOP UP MEMBER", "Pembayaran diverifikasi admin"),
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
    with sqlite3.connect(DB_PATH) as conn:
        total, count = conn.execute(f"SELECT COALESCE(SUM(amount),0), COUNT(*) FROM finance_income {where}").fetchone()
        rows = conn.execute(
            f"SELECT created_at,category,amount,member_name,note FROM finance_income {where} ORDER BY id DESC LIMIT 20"
        ).fetchall()
    return int(total), int(count), rows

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
    """Reply normally; if Telegram rejects an oversized message, split a plain-text fallback."""
    try:
        return await message.reply_text(text, **kwargs)
    except Exception as exc:
        if "message is too long" not in str(exc).lower() and "pesan terlalu panjang" not in str(exc).lower():
            raise
        logger.warning("Pesan reply melebihi batas Telegram; dipecah otomatis.")
        fallback = _plain_telegram_text(text)
        chunks = _split_telegram_text(fallback)
        sent = None
        reply_markup = kwargs.get("reply_markup")
        for index, chunk in enumerate(chunks):
            sent = await message.reply_text(chunk, reply_markup=reply_markup if index == len(chunks)-1 else None)
        return sent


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
    """Provider selection always opens the private bot chat with its mode/provider preselected."""
    rows = []
    vip_prices = {"im3": "Rp4.000", "3id": "Rp4.000", "smartfren": "Rp4.000", "xl_axis": "Rp4.800"}
    mode = "vip" if vip else "normal"
    for key, (label, normal_price) in PROVIDERS.items():
        if emergency_active() or provider_status(key) != "normal":
            continue
        price_value = get_price(key, vip)
        price = f"Rp{price_value:,}".replace(",", ".")
        deep_link = f"https://t.me/{BOT_USERNAME}?start={mode}_{key}"
        rows.append([InlineKeyboardButton(f"{label} — {price}/PCS", url=deep_link)])
    if emergency_active():
        rows.append([InlineKeyboardButton("🚨 LAYANAN SEMENTARA DIHENTIKAN", callback_data="provider:unavailable")])
    if user_id is not None and get_balance(user_id) > 0:
        rows.append([InlineKeyboardButton("💰 CEK SALDO", callback_data="provider:balance")])
    if not vip:
        rows.append([InlineKeyboardButton("⭐ PROMO VIP", callback_data="provider:vip")])
    rows.append([InlineKeyboardButton("❌ Batal", callback_data="provider:cancel")])
    return InlineKeyboardMarkup(rows)


def add_provider_keyboard(selected: list[str], vip: bool = False) -> InlineKeyboardMarkup:
    rows = []
    vip_prices = {"im3": "Rp4.000", "3id": "Rp4.000", "smartfren": "Rp4.000", "xl_axis": "Rp4.800"}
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
        [InlineKeyboardButton("➕ Tambah Provider", callback_data="provider:add")],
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

WELCOME_TEXT = (
    "✨ <b>SELAMAT DATANG</b> ✨\n\n"
    "<b>SILAHKAN PILIH PROVIDER ANDA</b>\n"
    "Tekan salah satu tombol provider di bawah ini."
)


def group_order_keyboard() -> InlineKeyboardMarkup:
    """Grup menampilkan tombol provider normal, Promo VIP, lalu Batal."""
    rows = []
    normal_prices = {"im3": "Rp4.500", "3id": "Rp4.500", "smartfren": "Rp4.500", "xl_axis": "Rp5.500"}
    for key, (label, _price) in PROVIDERS.items():
        if emergency_active() or provider_status(key) != "normal":
            continue
        normal_url = f"https://t.me/{BOT_USERNAME}?start=normal_{key}"
        rows.append([InlineKeyboardButton(f"{label} — {normal_prices[key]}", url=normal_url)])
    # Promo VIP berada tepat di atas tombol BATAL.
    rows.append([InlineKeyboardButton("👑 PROMO VIP", url=f"https://t.me/{BOT_USERNAME}?start=vip")])
    rows.append([InlineKeyboardButton("❌ BATAL", callback_data="group:cancel")])
    return InlineKeyboardMarkup(rows)


async def group_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if message is None:
        return
    text = (
        "✨ <b>𝗦𝗘𝗟𝗔𝗠𝗔𝗧 𝗗𝗔𝗧𝗔𝗡𝗚</b> ✨\n\n"
        "<b>𝗦𝗜𝗟𝗔𝗞𝗔𝗡 𝗣𝗜𝗟𝗜𝗛 𝗣𝗥𝗢𝗩𝗜𝗗𝗘𝗥 𝗔𝗡𝗗𝗔</b>"
    )
    await safe_reply_text(message, text, parse_mode=ParseMode.HTML, reply_markup=group_order_keyboard())


async def group_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    if query.data == "group:cancel":
        await query.answer("Pilihan provider ditutup.", show_alert=False)
        try:
            await query.edit_message_reply_markup(reply_markup=None)
        except Exception:
            logger.debug("Keyboard katalog grup tidak dapat dibersihkan.", exc_info=True)
        return
    await query.answer("Silakan pilih tombol provider yang tersedia.", show_alert=False)



def member_main_keyboard(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🛒 MULAI ORDER", callback_data="menu:order")],
        [InlineKeyboardButton("💰 CEK SALDO", callback_data="menu:balance"),
         InlineKeyboardButton("💳 TOP UP", callback_data="menu:topup")],
        [InlineKeyboardButton("📋 RIWAYAT ORDER", callback_data="menu:history"),
         InlineKeyboardButton("🧾 RIWAYAT TOP UP", callback_data="menu:topup_history")],
        [InlineKeyboardButton("👑 PROMO VIP", callback_data="menu:vip"),
         InlineKeyboardButton("📢 INFO & PROMO", callback_data="menu:promo")],
        [InlineKeyboardButton("👤 PROFIL SAYA", callback_data="menu:profile"),
         InlineKeyboardButton("👨‍💻 HUBUNGI ADMIN", url="https://t.me/botdsebio")],
        [InlineKeyboardButton("🏠 MENU UTAMA / START", callback_data="menu:home")],
    ])


def admin_main_keyboard() -> InlineKeyboardMarkup:
    """Panel admin ringkas; tombol dikelompokkan berdasarkan alur kerja."""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("📥 ORDER MASUK", callback_data="admin:orders"),
         InlineKeyboardButton("💳 VERIFIKASI DP", callback_data="admin:payments")],
        [InlineKeyboardButton("👥 DATA MEMBER", callback_data="admin:members"),
         InlineKeyboardButton("💰 SALDO MEMBER", callback_data="admin:balance")],
        [InlineKeyboardButton("🧾 TAGIHAN MEMBER", callback_data="stage8:dues:0"),
         InlineKeyboardButton("📊 LAPORAN KEUANGAN", callback_data="admin:finance")],
        [InlineKeyboardButton("📜 RIWAYAT TRANSAKSI", callback_data="admin:history"),
         InlineKeyboardButton("⚙️ HARGA PROVIDER", callback_data="admin:prices")],
        [InlineKeyboardButton("🚦 STATUS PROVIDER", callback_data="admin:providers"),
         InlineKeyboardButton("🚨 MODE DARURAT", callback_data="admin:emergency")],
        [InlineKeyboardButton("🎁 PROMO VIP", callback_data="admin:promos")],
        [InlineKeyboardButton("📤 SALIN LIST MEMBER", callback_data="admin:export_members")],
        [InlineKeyboardButton("🏠 MENU UTAMA / START", callback_data="admin:home")],
    ])


def member_reply_keyboard() -> ReplyKeyboardMarkup:
    """Menu utama member yang menetap di bawah kolom chat Telegram."""
    return ReplyKeyboardMarkup([
        [KeyboardButton("🛒 MULAI ORDER")],
        [KeyboardButton("💰 CEK SALDO"), KeyboardButton("💳 TOP UP")],
        [KeyboardButton("📋 RIWAYAT ORDER"), KeyboardButton("🧾 RIWAYAT TOP UP")],
        [KeyboardButton("👑 PROMO VIP"), KeyboardButton("📢 INFO & PROMO")],
        [KeyboardButton("👤 PROFIL SAYA"), KeyboardButton("👨‍💻 HUBUNGI ADMIN")],
        [KeyboardButton("🏠 MENU UTAMA / START")],
    ], resize_keyboard=True, is_persistent=True, input_field_placeholder="Pilih menu BIOMETRIK DSE")


def admin_reply_keyboard() -> ReplyKeyboardMarkup:
    """Keyboard admin saat berada di menu awal."""
    return ReplyKeyboardMarkup([
        [KeyboardButton("⚙️ BUKA PANEL ADMIN")],
        [KeyboardButton("🏠 MENU UTAMA / START")],
    ], resize_keyboard=True, is_persistent=True, input_field_placeholder="Pilih menu admin")


def admin_panel_reply_keyboard() -> ReplyKeyboardMarkup:
    """Saat panel terbuka, sembunyikan tombol buka-panel agar tidak membingungkan."""
    return ReplyKeyboardMarkup([
        [KeyboardButton("🏠 MENU UTAMA / START")],
    ], resize_keyboard=True, is_persistent=True, input_field_placeholder="Panel admin aktif")


async def handle_main_menu_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    """Route ReplyKeyboard menu labels without intercepting ordinary order-list text."""
    msg, user = update.effective_message, update.effective_user
    if not msg or not user or not msg.text:
        return False
    choice = msg.text.strip()
    if choice in {"🏠 MENU UTAMA / START", "🏠 MENU UTAMA", "/start"}:
        await start(update, context)
        return True
    if choice in {"❌ BATAL", "BATAL"}:
        await cancel_command(update, context)
        return True

    if user.id in ADMIN_IDS:
        if choice == "⚙️ BUKA PANEL ADMIN":
            await msg.reply_text("Panel admin aktif. Gunakan tombol menu di bawah pesan.", reply_markup=admin_panel_reply_keyboard())
            await msg.reply_text("⚙️ PANEL ADMIN — pilih tindakan:", reply_markup=admin_main_keyboard())
            return True
        return False

    uid = user.id
    if choice == "🛒 MULAI ORDER":
        due = get_member_outstanding_due(uid)
        if due > 0 or member_has_pending_order(uid):
            due_text = f"Tagihan belum lunas: Rp{due:,}.".replace(",", ".") if due else "Masih ada order yang belum selesai."
            await msg.reply_text("⚠️ ORDER BARU DIKUNCI\n\n" + due_text + " Selesaikan kewajiban sebelumnya terlebih dahulu.", reply_markup=member_reply_keyboard())
        elif emergency_active():
            await msg.reply_text("🚨 Layanan sementara dihentikan. Saldo Anda tetap aman.", reply_markup=member_reply_keyboard())
        else:
            await msg.reply_text("🛒 PILIH PROVIDER UNTUK ORDER:", reply_markup=provider_keyboard(uid))
        return True
    if choice == "💰 CEK SALDO":
        await msg.reply_text(f"💰 SALDO ANDA: Rp{get_balance(uid):,}".replace(",", "."), reply_markup=member_reply_keyboard())
        return True
    if choice == "💳 TOP UP":
        context.user_data["awaiting_standalone_topup_amount"] = True
        await msg.reply_text("💳 TOP UP SALDO\nKirim nominal dalam angka rupiah. Saldo ditambahkan setelah admin memverifikasi pembayaran.", reply_markup=cancel_keyboard())
        return True
    if choice in {"📋 RIWAYAT ORDER", "🧾 RIWAYAT TOP UP"}:
        import sqlite3
        with sqlite3.connect(DB_PATH) as conn:
            if choice == "📋 RIWAYAT ORDER":
                rows = conn.execute("SELECT created_at,total_charge,success_count,failed_count,remaining_due FROM stage8_recap WHERE member_id=? ORDER BY id DESC LIMIT 10", (uid,)).fetchall()
                lines = ["📋 RIWAYAT ORDER TERBARU"]
                lines += [f"• {created} | {ok} sukses, {bad} gagal | Total Rp{int(total):,} | Sisa Rp{int(due):,}".replace(",", ".") for created,total,ok,bad,due in rows] if rows else ["Belum ada riwayat order."]
            else:
                rows = conn.execute("SELECT created_at,amount FROM finance_income WHERE member_id=? AND category='TOP UP MEMBER' ORDER BY id DESC LIMIT 10", (uid,)).fetchall()
                lines = ["🧾 RIWAYAT TOP UP TERBARU"]
                lines += [f"• {created} | Rp{int(amount):,}".replace(",", ".") for created,amount in rows] if rows else ["Belum ada riwayat top up."]
        await msg.reply_text("\n".join(lines), reply_markup=member_reply_keyboard())
        return True
    if choice == "👑 PROMO VIP":
        await msg.reply_text(VIP_TEXT, parse_mode=ParseMode.HTML, reply_markup=provider_keyboard(uid, vip=True))
        return True
    if choice == "📢 INFO & PROMO":
        await msg.reply_text("📢 INFO & PROMO\nPromo VIP minimal 50 PCS dalam satu order. IM3/3ID/SMARTFREN Rp4.000 dan XL/AXIS Rp4.800 per PCS.", reply_markup=member_reply_keyboard())
        return True
    if choice == "👤 PROFIL SAYA":
        username = f"@{user.username}" if user.username else "Tidak ada"
        await msg.reply_text(f"👤 PROFIL MEMBER\nNama: {user.full_name}\nUsername: {username}\nTelegram ID: {uid}\nSaldo: Rp{get_balance(uid):,}".replace(",", "."), reply_markup=member_reply_keyboard())
        return True
    if choice == "👨‍💻 HUBUNGI ADMIN":
        await msg.reply_text("Hubungi admin: https://t.me/botdsebio", reply_markup=member_reply_keyboard())
        return True
    return False


async def send_main_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None:
        return
    if user.id in ADMIN_IDS:
        await message.reply_text(
            "⚙️ BIOMETRIK DSE\nPANEL ADMIN\n\nPilih fungsi yang ingin dikelola.",
            reply_markup=admin_reply_keyboard(),
        )
    else:
        await message.reply_text(
            "✨ BIOMETRIK DSE ✨\nSELAMAT DATANG, MEMBER!\n\nPilih layanan yang Anda butuhkan.",
            reply_markup=member_reply_keyboard(),
        )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if message is None:
        return
    # Di grup, /start menampilkan katalog provider. Setiap tombol provider
    # memakai deep-link Telegram ke chat pribadi dengan payload mode_provider.
    # Pesan katalog dibuat tunggal per grup: perintah lama dihapus dan katalog
    # sebelumnya diedit agar tidak menumpuk.
    chat = update.effective_chat
    if chat and chat.type != "private":
        notice = (
            "✨ <b>𝗦𝗘𝗟𝗔𝗠𝗔𝗧 𝗗𝗔𝗧𝗔𝗡𝗚</b> ✨\n\n"
            "<b>𝗦𝗜𝗟𝗔𝗞𝗔𝗡 𝗣𝗜𝗟𝗜𝗛 𝗣𝗥𝗢𝗩𝗜𝗗𝗘𝗥 𝗔𝗡𝗗𝗔</b>"
        )
        try:
            await message.delete()
        except Exception:
            pass
        notices = context.bot_data.setdefault("group_start_notices", {})
        old_id = notices.get(chat.id)
        if old_id:
            try:
                await context.bot.edit_message_text(
                    chat_id=chat.id, message_id=old_id, text=notice,
                    parse_mode=ParseMode.HTML, reply_markup=group_order_keyboard(),
                    disable_web_page_preview=True,
                )
                return
            except Exception:
                notices.pop(chat.id, None)
        try:
            if POSTER_PATH.is_file():
                with POSTER_PATH.open("rb") as poster_file:
                    await context.bot.send_photo(chat_id=chat.id, photo=poster_file)
            else:
                logger.warning("Poster grup tidak ditemukan: %s", POSTER_PATH)
            sent = await context.bot.send_message(
                chat_id=chat.id, text=notice, parse_mode=ParseMode.HTML,
                reply_markup=group_order_keyboard(), disable_web_page_preview=True,
            )
            notices[chat.id] = sent.message_id
        except Exception:
            logger.exception("Gagal menampilkan katalog provider di grup %s", chat.id)
        return

    # Deep-link provider dari grup: /start normal_im3 atau /start vip_im3.
    if context.args:
        payload = context.args[0].lower()
        if payload == "vip":
            context.user_data["vip_requested"] = True
            await message.reply_text(VIP_TEXT, parse_mode=ParseMode.HTML,
                reply_markup=provider_keyboard(update.effective_user.id, vip=True))
            return
        if payload.startswith(("normal_", "vip_")):
            mode, key = payload.split("_", 1)
            if key in PROVIDERS:
                due = get_member_outstanding_due(update.effective_user.id)
                if due > 0 or member_has_pending_order(update.effective_user.id):
                    amount_text = f"Tagihan belum lunas: Rp{due:,}.".replace(",", ".") if due > 0 else "Anda masih memiliki order yang belum selesai."
                    await message.reply_text("⚠️ ORDER BARU DIKUNCI\n\n" + amount_text + " Lunasi tagihan atau selesaikan order sebelumnya terlebih dahulu.", reply_markup=member_reply_keyboard())
                    return
                if emergency_active() or provider_status(key) != "normal":
                    await message.reply_text("⚠️ Provider sedang tidak menerima order. Silakan pilih provider lain atau coba kembali nanti.", reply_markup=member_reply_keyboard())
                    return
                context.user_data["selected_providers"] = [key]
                context.user_data["vip_requested"] = mode == "vip"
                context.user_data["awaiting_number_list"] = False
                label, normal_price = PROVIDERS[key]
                price = f"Rp{get_price(key, mode == 'vip'):,}".replace(",", ".")
                text = (
                    f"✅ <b>{label} BERHASIL DIPILIH</b>\n"
                    f"💳 Tarif: <b>{price}/PCS</b>\n\n"
                    + ("👑 <b>MODE VIP AKTIF — MINIMAL 50 PCS DALAM SATU LIST.</b>\n\n" if mode == "vip" else "🔹 <b>MODE ORDER NORMAL AKTIF.</b>\n\n")
                    + "Anda dapat menambahkan provider lain atau menyelesaikan pilihan."
                )
                await message.reply_text(text, parse_mode=ParseMode.HTML,
                    reply_markup=selected_provider_keyboard(vip=(mode == "vip")))
                return
    await send_main_menu(update, context)


async def menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or not q.data:
        return
    if not q.message or q.message.chat.type != "private":
        await q.answer("Silakan gunakan chat pribadi bot.", show_alert=True)
        return
    await q.answer()
    action = q.data.split(":", 1)[1]
    uid = q.from_user.id
    if action == "order":
        due = get_member_outstanding_due(uid)
        if due > 0:
            await q.message.edit_text(
                f"⚠️ TAGIHAN SEBELUMNYA BELUM LUNAS\n\nTotal tagihan: Rp{due:,}\n\nSilakan lunasi tagihan terlebih dahulu. Order baru dikunci sampai admin memverifikasi pelunasan.".replace(",", "."),
                reply_markup=member_main_keyboard(uid),
            )
        elif member_has_pending_order(uid):
            await q.message.edit_text("⚠️ Anda masih memiliki order yang belum selesai. Selesaikan order tersebut sebelum membuat order baru.", reply_markup=member_main_keyboard(uid))
        elif emergency_active():
            await q.message.edit_text("🚨 LAYANAN SEMENTARA DIHENTIKAN. Order baru belum dapat diterima. Saldo member tetap aman.", reply_markup=member_main_keyboard(uid))
        else:
            await q.message.edit_text("🛒 PILIH PROVIDER UNTUK ORDER:", reply_markup=provider_keyboard(uid))
    elif action == "export_members":
        kb = InlineKeyboardMarkup([
            [InlineKeyboardButton("📋 SEMUA NOMOR MEMBER", callback_data="adminexport:all")],
            [InlineKeyboardButton("🟢 MEMBER AKTIF", callback_data="adminexport:active")],
            [InlineKeyboardButton("👑 MEMBER VIP", callback_data="adminexport:vip")],
            [InlineKeyboardButton("⛔ MEMBER DIBLOKIR", callback_data="adminexport:blocked")],
            [InlineKeyboardButton("🔙 KEMBALI KE PANEL", callback_data="admin:home")],
        ])
        await q.message.edit_text("📤 SALIN LIST MEMBER\nPilih kategori ekspor. File hanya berisi nomor HP, satu nomor per baris.", reply_markup=kb)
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
        with sqlite3.connect(DB_PATH) as conn:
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
        with sqlite3.connect(DB_PATH) as conn:
            rows = conn.execute("SELECT created_at,amount,ref FROM finance_income WHERE member_id=? AND category='TOP UP MEMBER' ORDER BY id DESC LIMIT 10", (uid,)).fetchall()
        lines = ["🧾 RIWAYAT TOP UP TERBARU"]
        lines += [f"• {created} | Rp{int(amount):,} | {ref[-18:]}".replace(",", ".") for created, amount, ref in rows] if rows else ["Belum ada riwayat top up."]
        await q.message.edit_text("\n".join(lines), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 MENU UTAMA", callback_data="menu:home")]]))
    elif action == "profile":
        balance = get_balance(uid)
        username = f"@{q.from_user.username}" if q.from_user.username else "Tidak ada"
        await q.message.edit_text(f"👤 PROFIL MEMBER\nNama: {q.from_user.full_name}\nUsername: {username}\nTelegram ID: {uid}\nSaldo: Rp{balance:,}".replace(",", "."), reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 MENU UTAMA", callback_data="menu:home")]]))
    elif action == "vip":
        await q.message.edit_text(VIP_TEXT, parse_mode=ParseMode.HTML, reply_markup=provider_keyboard(uid, vip=True))
    elif action == "promo":
        await q.message.edit_text("📢 INFO & PROMO\nPromo terbaru akan ditampilkan di sini. Silakan periksa pengumuman grup BIOMETRIK DSE.")
    elif action == "home":
        await q.message.reply_text(
            "✨ MENU UTAMA BIOMETRIK DSE\nPilih layanan melalui keyboard di bawah pesan ini.",
            reply_markup=member_reply_keyboard(),
        )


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
    if action == "orders":
        if not PENDING_STAGE8_ORDERS:
            await q.message.edit_text("📥 ORDER MASUK\nBelum ada order yang menunggu diproses.", reply_markup=admin_main_keyboard())
        else:
            try:
                await q.message.delete()
            except Exception:
                pass
            for mid, rec in list(PENDING_STAGE8_ORDERS.items())[:30]:
                kb = InlineKeyboardMarkup([
                    [InlineKeyboardButton("📋 SALIN LIST BERSIH", callback_data=f"stage5:copy:{mid}")],
                    [InlineKeyboardButton("▶️ MULAI PROSES", callback_data=f"stage5:process:{mid}")],
                    [InlineKeyboardButton("❌ TOLAK ORDER", callback_data=f"stage5:reject:{mid}"), InlineKeyboardButton("🔄 MUAT ULANG", callback_data="admin:orders")],
                ])
                order_card = await q.message.reply_text(f"📥 ORDER {str(rec.get('order_ref',''))[:10]}\nMember: {rec.get('name','Member')}\nJumlah: {rec.get('quantity',len(rec.get('number_list',[])))} PCS\nStatus: {rec.get('status','WAITING_ADMIN')}\nTotal: Rp{int(rec.get('total',0)):,}".replace(",", "."), reply_markup=kb)
                rec.setdefault("admin_message_ids", []).append({"chat_id": int(q.message.chat_id), "message_id": int(order_card.message_id)})
                persist_pending("order", int(mid), rec)
            await q.message.reply_text("Navigasi panel admin:", reply_markup=admin_main_keyboard())
    elif action == "payments":
        if not PENDING_STAGE6:
            await q.message.edit_text("💳 VERIFIKASI DP\nBelum ada pembayaran yang menunggu verifikasi.", reply_markup=admin_main_keyboard())
        else:
            try:
                await q.message.delete()
            except Exception:
                pass
            for mid, rec in list(PENDING_STAGE6.items())[:30]:
                kb = InlineKeyboardMarkup([
                    [InlineKeyboardButton("💰 INPUT NOMINAL", callback_data=f"stage6:amount:{mid}"), InlineKeyboardButton("❌ TOLAK", callback_data=f"stage6:reject:{mid}")],
                    [InlineKeyboardButton("🔄 MUAT ULANG", callback_data="admin:payments")],
                ])
                await q.message.reply_text(f"💳 PEMBAYARAN MEMBER {mid}\nJenis: {rec.get('kind','order_dp')}\nNominal pengajuan: Rp{int(rec.get('requested_amount',rec.get('minimum_due',0))):,}".replace(",", "."), reply_markup=kb)
            await q.message.reply_text("Navigasi panel admin:", reply_markup=admin_main_keyboard())
    elif action == "members":
        import sqlite3
        with sqlite3.connect(DB_PATH) as conn:
            count = conn.execute("SELECT COUNT(*) FROM member_balances").fetchone()[0]
            rows = conn.execute("SELECT user_id,balance FROM member_balances ORDER BY balance DESC LIMIT 15").fetchall()
        text = f"👥 DATA MEMBER\nJumlah akun bersaldo: {count}\n\n" + ("\n".join(f"• {mid}: Rp{int(bal):,}".replace(",", ".") for mid, bal in rows) or "Belum ada data saldo.")
        await q.message.edit_text(text, reply_markup=admin_main_keyboard())
    elif action == "balance":
        import sqlite3
        with sqlite3.connect(DB_PATH) as conn:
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
        await q.message.edit_text("\n".join(lines), reply_markup=admin_main_keyboard())
    elif action == "finance":
        total, count, rows = finance_report("all")
        await q.message.edit_text(
            f"📊 LAPORAN KEUANGAN\nTotal tercatat: Rp{total:,}\nJumlah transaksi: {count}".replace(",", "."),
            reply_markup=admin_main_keyboard(),
        )
    elif action == "history":
        total, count, rows = finance_report("all")
        lines = ["📜 RIWAYAT TRANSAKSI TERBARU"]
        lines += [f"• {created} | {category} | Rp{int(amount):,} | {name or '-'}".replace(",", ".") for created, category, amount, name, note in rows] if rows else ["Belum ada transaksi tercatat."]
        lines.append(f"\nTotal kas masuk tercatat: Rp{total:,} ({count} transaksi)".replace(",", "."))
        await q.message.edit_text("\n".join(lines), reply_markup=admin_main_keyboard())
    elif action == "prices":
        rows=[]
        for key,(label,_price) in PROVIDERS.items():
            rows.append([InlineKeyboardButton(f"{label} NORMAL · Rp{get_price(key):,}".replace(",","."), callback_data=f"adminprice:set:{key}:normal")])
            rows.append([InlineKeyboardButton(f"{label} VIP · Rp{get_price(key,True):,}".replace(",","."), callback_data=f"adminprice:set:{key}:vip")])
        rows.append([InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")])
        await q.message.edit_text("⚙️ HARGA PROVIDER\nPilih harga NORMAL atau VIP yang ingin diubah. Harga baru hanya berlaku untuk order berikutnya.", reply_markup=InlineKeyboardMarkup(rows))
    elif action == "providers":
        rows = []
        for key, (label, _price) in PROVIDERS.items():
            st = provider_status(key)
            label_status = {"normal":"🟢 NORMAL","maintenance":"🟡 MAINTENANCE","outage":"🔴 GANGGUAN","inactive":"⚫ NONAKTIF"}.get(st, st)
            rows.append([InlineKeyboardButton(f"{label} — {label_status}", callback_data=f"adminprov:toggle:{key}")])
        rows.append([InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")])
        await q.message.edit_text("🚦 STATUS PROVIDER\nTekan provider untuk mengganti status NORMAL/GANGGUAN. Gangguan menutup order baru untuk provider tersebut.", reply_markup=InlineKeyboardMarkup(rows))
    elif action == "emergency":
        new_value = "0" if emergency_active() else "1"
        set_setting("emergency_mode", new_value)
        status_text = "DINONAKTIFKAN — order baru kembali mengikuti status tiap provider." if new_value == "0" else "DIAKTIFKAN — semua order baru dihentikan sementara."
        # Mode darurat hanya menutup order BARU. Antrean yang sudah masuk tetap tersimpan
        # agar admin dapat menyelesaikannya setelah memeriksa kondisi operasional.
        await q.message.edit_text("🚨 MODE DARURAT " + status_text + "\nOrder yang sudah masuk tetap tersimpan.", reply_markup=admin_main_keyboard())
    elif action == "home":
        await q.message.edit_text("⚙️ PANEL ADMIN — pilih tindakan:", reply_markup=admin_main_keyboard())
    elif action == "promos":
        await show_promo_admin_menu(q.message)


def get_promo_config() -> dict:
    try:
        value = json.loads(get_setting("vip_promo_config", "{}"))
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def save_promo_config(config: dict) -> None:
    set_setting("vip_promo_config", json.dumps(config, ensure_ascii=False))


async def show_promo_admin_menu(message) -> None:
    config = get_promo_config()
    status = "Foto + teks" if config.get("photo_file_id") else ("Teks khusus" if config.get("text") else "Promo bawaan bot")
    schedule = "Aktif: setiap 2 jam (08.00–22.00 WIB), tayang 10 menit" if PROMO_GROUP_ID else "Belum aktif: PROMO_GROUP_ID belum diatur di Railway"
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("✏️ BUAT / UBAH PROMO", callback_data="adminpromo:edit")],
        [InlineKeyboardButton("📢 IKLANKAN SEKARANG", callback_data="adminpromo:post")],
        [InlineKeyboardButton("🗑 HAPUS PROMO KHUSUS", callback_data="adminpromo:delete")],
        [InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")],
    ])
    await message.edit_text(f"🎁 PENGELOLAAN PROMO VIP\n\nKonten: {status}\nJadwal: {schedule}\n\nBuat promo dengan mengirim teks biasa atau foto dengan caption. Promo tersimpan akan dipakai pada jadwal otomatis.", reply_markup=keyboard)


async def admin_promo_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or q.from_user.id not in ADMIN_IDS:
        if q: await q.answer("Khusus admin.", show_alert=True)
        return
    await q.answer()
    action = q.data.split(":", 1)[1]
    if action == "edit":
        context.user_data["awaiting_promo_content"] = True
        await q.message.reply_text("✏️ KIRIM KONTEN PROMO BARU\n\nKirim teks promo, atau kirim FOTO dengan caption. Konten ini akan menggantikan promo khusus sebelumnya dan digunakan pada jadwal grup.\n\nKetik /batal untuk membatalkan.", reply_markup=cancel_keyboard())
    elif action == "post":
        if not PROMO_GROUP_ID:
            await q.message.reply_text("⚠️ PROMO_GROUP_ID belum diatur pada Environment Variables Railway.", reply_markup=admin_main_keyboard())
            return
        await post_group_promo(context)
        await q.message.reply_text("✅ Perintah iklan promo telah dikirim. Periksa grup promo dan log Railway jika tidak muncul.", reply_markup=admin_main_keyboard())
    elif action == "delete":
        save_promo_config({})
        await q.message.reply_text("🗑 Promo khusus dihapus. Jadwal otomatis kembali memakai teks promo bawaan bot.", reply_markup=admin_main_keyboard())


async def receive_promo_content(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user or user.id not in ADMIN_IDS or not context.user_data.get("awaiting_promo_content"):
        return False
    config = {}
    if msg.photo:
        config["photo_file_id"] = msg.photo[-1].file_id
        config["text"] = (msg.caption or "").strip()
    elif msg.text and msg.text.strip() and not msg.text.startswith("/"):
        config["text"] = msg.text.strip()
    else:
        await msg.reply_text("Kirim teks promo atau foto dengan caption. Gunakan /batal untuk membatalkan.", reply_markup=cancel_keyboard())
        return True
    save_promo_config(config)
    context.user_data.pop("awaiting_promo_content", None)
    await msg.reply_text("✅ PROMO BERHASIL DISIMPAN. Konten ini akan dipakai pada jadwal otomatis (setiap 2 jam, tayang 10 menit) dan dapat diiklankan sekarang dari menu PROMO VIP.", reply_markup=admin_main_keyboard())
    return True


async def admin_price_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q=update.callback_query
    if not q or q.from_user.id not in ADMIN_IDS:
        if q: await q.answer("Khusus admin.", show_alert=True)
        return
    await q.answer()
    _,_,key,mode=q.data.split(":")
    if key not in PROVIDERS or mode not in {"normal","vip"}:
        await q.message.edit_text("Pilihan harga tidak valid."); return
    context.user_data["price_edit_target"]=(key,mode)
    await q.message.edit_text(f"Kirim harga baru untuk {PROVIDERS[key][0]} mode {mode.upper()} dalam angka rupiah. Contoh: 4500. Tekan /batal untuk membatalkan.", reply_markup=cancel_keyboard())


async def receive_price_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    target=context.user_data.get("price_edit_target")
    msg=update.effective_message
    if not target or not msg or not update.effective_user or update.effective_user.id not in ADMIN_IDS:
        return False
    raw=(msg.text or "").strip().replace(".","").replace(",","")
    if not raw.isdigit() or not (1 <= int(raw) <= 10000000):
        await msg.reply_text("Harga tidak valid. Kirim angka rupiah antara 1 sampai 10.000.000.", reply_markup=cancel_keyboard())
        return True
    key,mode=target
    set_price(key,mode,int(raw))
    context.user_data.pop("price_edit_target",None)
    await msg.reply_text(f"✅ Harga {PROVIDERS[key][0]} {mode.upper()} diperbarui menjadi Rp{int(raw):,}. Perubahan berlaku untuk order baru.".replace(",","."), reply_markup=admin_main_keyboard())
    return True


async def admin_provider_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or q.from_user.id not in ADMIN_IDS:
        if q: await q.answer("Khusus admin.", show_alert=True)
        return
    await q.answer()
    _, _, key = q.data.split(":", 2)
    if key not in PROVIDERS:
        await q.message.edit_text("Provider tidak dikenal."); return
    current = provider_status(key)
    new_status = "normal" if current != "normal" else "outage"
    set_provider_status(key, new_status, "Diubah oleh admin")
    label = PROVIDERS[key][0]
    if PROMO_GROUP_ID:
        try:
            group_text = (
                f"🚨 GANGGUAN PROVIDER\n\n{label} sedang mengalami gangguan. Untuk sementara order provider ini dinonaktifkan. Silakan pilih provider lain."
                if new_status != "normal" else
                f"✅ PROVIDER KEMBALI NORMAL\n\n{label} sudah dapat menerima order kembali."
            )
            await context.bot.send_message(chat_id=int(PROMO_GROUP_ID), text=group_text)
        except Exception:
            logger.exception("Gagal mengumumkan perubahan status provider ke grup")
    if new_status == "outage":
        # Pending order belum didebit sampai rekap sukses dikirim; menghapus dari antrean
        # membuat saldo member tetap utuh dan mencegah order dilanjutkan saat gangguan.
        cancelled = []
        for mid, rec in list(PENDING_STAGE8_ORDERS.items()):
            # Batalkan hanya order yang belum mulai dikerjakan. Order PROCESSING tidak disentuh.
            if key in rec.get("providers", []) and rec.get("status", "WAITING_ADMIN") == "WAITING_ADMIN" and not rec.get("processing_notified"):
                try:
                    await context.bot.send_message(chat_id=mid, text=f"⚠️ ORDER DITUNDA / DIBATALKAN\nProvider {label} mengalami gangguan sebelum proses dimulai. Saldo belum dipotong. Hubungi admin untuk penjadwalan ulang atau pembatalan.")
                    cancelled.append(mid)
                except Exception:
                    logger.exception("Gagal memberi tahu member %s tentang gangguan provider", mid)
        for mid in cancelled:
            PENDING_STAGE8_ORDERS.pop(mid, None)
            persist_pending("order", mid, None)
    rows=[]
    for provider_key, (provider_label, _price) in PROVIDERS.items():
        st=provider_status(provider_key)
        shown={"normal":"🟢 NORMAL","maintenance":"🟡 MAINTENANCE","outage":"🔴 GANGGUAN","inactive":"⚫ NONAKTIF"}.get(st,st)
        rows.append([InlineKeyboardButton(f"{provider_label} — {shown}", callback_data=f"adminprov:toggle:{provider_key}")])
    rows.append([InlineKeyboardButton("🔙 PANEL ADMIN", callback_data="admin:home")])
    await q.message.edit_text(f"Status {label} sekarang: {'NORMAL' if new_status=='normal' else 'GANGGUAN'}.", reply_markup=InlineKeyboardMarkup(rows))


async def provider_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None or not query.data or query.message is None:
        return

    await query.answer()
    action = query.data.split(":", 1)[1]
    chat_id = query.message.chat_id
    # Bersihkan menu/tombol lama sebelum menampilkan menu berikutnya.
    # Hanya pesan bot yang menjadi sumber callback yang dihapus.
    try:
        await query.message.delete()
    except Exception:
        logger.warning("Menu lama tidak dapat dihapus; lanjutkan menampilkan menu baru.")
    selected = context.user_data.setdefault("selected_providers", [])

    if action == "vip":
        context.user_data["vip_requested"] = True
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
        summary = "\n".join(
            f"• {PROVIDERS[key][0]} — Rp{get_price(key, bool(context.user_data.get('vip_requested'))):,}/PCS".replace(",", ".") for key in selected
        )
        context.user_data["awaiting_number_list"] = True
        await context.bot.send_message(chat_id=chat_id, text=
            "🎉 <b>PILIHAN PROVIDER SELESAI</b>\n\n"
            f"{summary}\n\n"
            "📥 <b>SILAKAN KIRIM LIST ANDA</b>\n"
            "<b><i>Kirim daftar nomor sesuai format berikut:</i></b>\n\n"
            "<pre>6285712345678 1234\n6289512345678#5678\n081234567890/9012</pre>"
            "<b><i>Ketentuan:</i></b>\n"
            "<i>• Satu nomor setiap baris</i>\n"
            "<i>• Nomor HP 08/628; pemisah boleh spasi, #, koma, atau /</i>\n"
            "<b><i>• Minimal 3 nomor dalam satu pesan</i></b>\n"
            "<i>• Nomor tidak boleh duplikat</i>\n"
            "<i>• Prefix nomor harus sesuai provider yang dipilih</i>\n\n"
            "<i>Pemeriksaan provider memakai prefix nomor sebagai pengecekan awal, bukan verifikasi resmi operator.</i>",
            parse_mode=ParseMode.HTML,
            reply_markup=cancel_keyboard(),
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
    with sqlite3.connect(DB_PATH) as conn:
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
        try: await context.bot.delete_message(chat_id=int(member_id), message_id=source_id)
        except Exception: logger.info("Pesan list member %s tidak dapat dihapus.", member_id)
    for item in order.get("admin_message_ids", []):
        try: await context.bot.delete_message(chat_id=int(item["chat_id"]), message_id=int(item["message_id"]))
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
    PENDING_STAGE8_ORDERS.pop(int(member_id), None)
    persist_pending("order", int(member_id), None)
    remove_stage8_draft(int(member_id))
    release_order_claim(int(member_id))
    prompt_id = context.user_data.pop("reject_prompt_message_id", None)
    for message_id in (prompt_id, msg.message_id):
        if message_id:
            try: await context.bot.delete_message(chat_id=msg.chat_id, message_id=int(message_id))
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
        await context.bot.delete_message(chat_id=data["chat_id"], message_id=data["message_id"])
    except Exception:
        logger.info("Pesan penolakan tidak dapat dihapus otomatis: %s", data)


async def receive_number_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    # Ketika admin sedang diminta mengirim hasil order, list diarahkan ke parser hasil.
    if await receive_stage8_admin_text(update, context):
        return
    if await receive_promo_content(update, context):
        return
    if await handle_main_menu_text(update, context):
        return
    if await receive_admin_rejection_text(update, context):
        return
    if await receive_price_input(update, context):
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

    raw = (message.text or "").strip()
    progress = None
    # Beri respons langsung untuk daftar teks maupun dokumen agar member tidak menunggu tanpa kabar.
    if raw and not message.document:
        progress = await message.reply_text(
            "⏳ <b>LIST SEDANG DIPROSES</b>\n\nBIOMETRIK DSE sedang membaca dan memeriksa daftar Anda. Mohon tunggu...",
            parse_mode=ParseMode.HTML,
            reply_markup=cancel_keyboard(),
        )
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

    # Catat nomor HP yang dikirim member agar ekspor admin berisi nomor, bukan Telegram ID.
    register_member(update.effective_user)
    with sqlite3.connect(DB_PATH) as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO member_phone_numbers(member_id,phone) VALUES(?,?)",
            [(int(update.effective_user.id), str(phone)) for phone, _iccid4 in parsed]
        )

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
    vip_applied = bool(context.user_data.get("vip_requested")) and qty_total >= 50
    active_prices = {key: get_price(key, vip_applied) for key in selected}
    total = sum(counts[key] * active_prices[key] for key in counts)
    summary = "\n".join(
        f"• {PROVIDERS[key][0]}: <b>{counts[key]} nomor × Rp{active_prices[key]:,}/PCS</b>".replace(",", ".")
        for key in selected if counts[key]
    )
    if context.user_data.get("vip_requested") and not vip_applied:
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
        "order_ref": uuid.uuid4().hex,
        "source_message_id": int(message.message_id),
    }
    context.user_data["vip_requested"] = False
    context.user_data["stage5_order"] = order_record

    review_text = (
        f"📋 <b>LIST SIAP DIKIRIM</b>\n\nProvider: {summary}\n"
        f"Total data: <b>{qty_total} PCS</b>\n"
        f"Total biaya: <b>Rp{total:,}</b>\n".replace(",", ".") +
        f"Saldo saat ini: <b>Rp{member_balance:,}</b>\n\n".replace(",", ".") +
        "Periksa kembali daftar Anda. Tekan PERBAIKI LIST untuk mengganti daftar, atau KIRIM LIST untuk melanjutkan."
    )
    if progress:
        await progress.edit_text(review_text, parse_mode=ParseMode.HTML, reply_markup=list_review_keyboard())
    else:
        await message.reply_text(review_text, parse_mode=ParseMode.HTML, reply_markup=list_review_keyboard())
    context.user_data["awaiting_list_review"] = True


async def submit_validated_list(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    order_record = context.user_data.get("stage5_order")
    if not order_record:
        await update.effective_message.reply_text("Draf list tidak ditemukan. Silakan kirim ulang list.", reply_markup=cancel_keyboard())
        return
    member_id = update.effective_user.id
    outstanding_due = get_member_outstanding_due(member_id)
    if outstanding_due > 0:
        await update.effective_message.reply_text(
            f"⚠️ ORDER BARU DIKUNCI\nTagihan sebelumnya belum lunas: Rp{outstanding_due:,}. Silakan lunasi terlebih dahulu.".replace(",", "."),
            reply_markup=cancel_keyboard(),
        )
        return
    if member_has_pending_order(member_id):
        await update.effective_message.reply_text("⚠️ Anda masih memiliki order yang belum selesai. Order baru belum dapat dibuat.", reply_markup=cancel_keyboard())
        return
    if emergency_active() or any(provider_status(k) != "normal" for k in order_record.get("providers", [])):
        await update.effective_message.reply_text("⚠️ Order belum dapat dikirim karena MODE DARURAT aktif atau salah satu provider mengalami gangguan. Silakan coba kembali nanti.", reply_markup=cancel_keyboard())
        return
    total = int(order_record.get("total", 0))
    member_balance = get_balance(member_id)
    minimum_half = (total + 1) // 2
    minimum_topup = max(0, minimum_half - member_balance)
    remaining = max(0, total - member_balance)
    context.user_data["minimum_topup_required"] = minimum_topup
    context.user_data["awaiting_list_review"] = False
    context.user_data["awaiting_number_list"] = False
    progress = await update.effective_message.reply_text(
        f"⌛ <b>LIST DIKIRIM: {order_record.get('quantity',0)} PCS</b>\n\n<i>Sedang menghitung total order dan saldo Anda...</i>",
        parse_mode=ParseMode.HTML, reply_markup=cancel_keyboard())
    if member_balance >= minimum_half:
        queued = await dispatch_order_to_admin(update.get_bot(), member_id, order_record, member_balance, total, remaining)
        if queued:
            await progress.edit_text("✅ <b>ORDER DITERIMA</b>\n\n<i>Order masuk ke antrean admin. Notifikasi proses akan dikirim saat admin menekan PROSES.</i>", parse_mode=ParseMode.HTML)
        else:
            await progress.edit_text("⚠️ <b>ORDER BELUM MASUK ANTREAN</b>\n\nSaldo belum dipotong. Periksa tagihan, status provider, atau hubungi admin.", parse_mode=ParseMode.HTML, reply_markup=cancel_keyboard())
    else:
        context.user_data["awaiting_payment"] = True
        context.user_data["payment_kind"] = "order_dp"
        await progress.edit_text(
            "⚠️ <b>SALDO BELUM MENCAPAI DP 50%</b>\n\n"
            f"Jumlah nomor: <b>{order_record.get('quantity',0)} PCS</b>\n"
            f"Total order: <b>Rp{total:,}</b>\n".replace(",", ".") +
            f"Saldo Anda: <b>Rp{member_balance:,}</b>\n".replace(",", ".") +
            f"Minimal top up: <b>Rp{minimum_topup:,}</b>\n\n".replace(",", ".") +
            "Silakan tekan TOP UP SEKARANG. Bukti transfer diverifikasi admin sebelum saldo ditambahkan.",
            parse_mode=ParseMode.HTML, reply_markup=topup_keyboard())


async def list_review_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q or q.message is None:
        return
    if q.message.chat.type != "private" or q.from_user.id != q.message.chat_id:
        await q.answer("Gunakan chat pribadi.", show_alert=True); return
    await q.answer()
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



async def send_processing_status(bot, member_id: int, remaining: int | None = None) -> None:
    """Kirim notifikasi proses secara langsung dan tanpa bergantung pada tugas admin."""
    text = "⏳ <b>ORDERAN ANDA SEDANG DIPROSES</b>\n\nMohon tunggu. Admin sedang memproses pesanan Anda. 🙏"
    if remaining is not None:
        text += f"\n\nSisa pembayaran: <b>Rp{remaining:,}</b>".replace(",", ".")
    await bot.send_message(chat_id=member_id, text=text, parse_mode=ParseMode.HTML)

async def dispatch_order_to_admin(bot, member_id: int, record: dict, balance: int, total: int, remaining: int) -> None:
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
        "order_ref": str(record.get("order_ref") or uuid.uuid4().hex),
        "processing_notified": False,
        "status": "WAITING_ADMIN",
        "member_source_chat_id": int(member_id),
        "source_message_id": int(record.get("source_message_id", 0) or 0),
        "admin_message_ids": [],
    }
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
        f"Total order: <b>Rp{total:,}</b>\n".replace(",", ".") +
        f"Saldo member saat pengajuan: <b>Rp{balance:,}</b>\n".replace(",", ".") +
        f"Sisa pembayaran: <b>Rp{remaining:,}</b>\n\n".replace(",", ".") +
        "<b>LIST MEMBER:</b>\n" + (list_text[:3000] if list_text else "List tidak tersedia")
    )
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("📋 SALIN LIST BERSIH", callback_data=f"stage5:copy:{member_id}")],
        [InlineKeyboardButton("▶️ MULAI PROSES", callback_data=f"stage5:process:{member_id}")],
        [InlineKeyboardButton("❌ TOLAK ORDER", callback_data=f"stage5:reject:{member_id}")],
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


async def stage5_admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None or not query.data:
        return
    if query.from_user.id not in ADMIN_IDS:
        await query.answer("Khusus admin.", show_alert=True)
        return
    await query.answer()
    _, action, raw_member_id = query.data.split(":")
    member_id = int(raw_member_id)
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
    if action == "process":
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
            await query.answer("BOT sedang menunggu list hasil untuk order ini.", show_alert=True)
            return
        order = PENDING_STAGE8_ORDERS[member_id]
        admin_id = int(query.from_user.id)
        PENDING_STAGE8_ADMIN_INPUT[admin_id] = member_id
        PENDING_STAGE8_COLLECTING.add(member_id)
        context.user_data["stage8_collect_member"] = member_id
        order["status"] = "WAITING_ADMIN_RESULTS"
        order["result_input_admin"] = admin_id
        persist_pending("order", member_id, order)
        await query.message.reply_text(
            "📥 INPUT HASIL ORDER\n\n"
            "Kirim SELURUH hasil dalam SATU pesan, satu nomor per baris, sesuai list member.\n"
            "✅ = diterima IOH / BELUM AKTIF\n"
            "❌ = ditolak IOH, wajib tulis alasan asli setelah tanda |\n"
            "❔ UNKNOWN = respons tidak jelas/tidak terverifikasi (tidak ditagihkan).\n\n"
            "Contoh:\n"
            "085712345678 1234 ✅\n"
            "085812345678 5678 ❌ | [alasan asli IOH]\n"
            "085834567890 9012 ❔ UNKNOWN\n\n"
            "BOT akan memeriksa kelengkapan list, membuat rekap dan menghitung pembayaran. "
            "Admin tetap bertanggung jawab memastikan hasil dan alasan sesuai sumber IOH.\n"
            "Gunakan ❌ BATAL jika ingin menghentikan input."
        )
        return
    elif action == "cancel":
        await context.bot.send_message(chat_id=member_id,
            text="❌ Pengajuan order dibatalkan admin. Saldo belum dipotong.")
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
    """Read one complete admin-submitted result list; never label it as raw IOH API data."""
    message = update.effective_message
    user = update.effective_user
    if message is None or user is None or int(user.id) not in ADMIN_IDS:
        return False
    admin_id = int(user.id)
    member_id = context.user_data.get("stage8_collect_member")
    if member_id is None:
        member_id = PENDING_STAGE8_ADMIN_INPUT.get(admin_id)
    if member_id is None:
        return False

    order = PENDING_STAGE8_ORDERS.get(int(member_id))
    if not order:
        context.user_data.pop("stage8_collect_member", None)
        PENDING_STAGE8_ADMIN_INPUT.pop(admin_id, None)
        PENDING_STAGE8_COLLECTING.discard(int(member_id))
        await message.reply_text("Data order tidak ditemukan. Buka kembali order dari panel admin.")
        return True

    raw_text = (message.text or "").strip()
    lines = [line.strip() for line in raw_text.splitlines() if line.strip()]
    if not lines:
        await message.reply_text("List hasil kosong. Kirim seluruh hasil dalam satu pesan, satu nomor per baris.")
        return True

    expected = {f"{phone} {iccid}" for phone, iccid in order.get("number_list", [])}
    parsed = [(line, stage8_order_key(line)) for line in lines]
    if any(key is None for _, key in parsed):
        await message.reply_text(
            "Format salah atau nomor tidak terbaca. Format: nomor spasi 4 digit ICCID lalu tanda hasil.\n"
            "Contoh: 085712345678 1234 ✅"
        )
        return True
    keys = [key for _, key in parsed]
    if len(keys) != len(set(keys)):
        await message.reply_text("Ada nomor duplikat dalam list hasil. Hapus duplikat lalu kirim ulang.")
        return True
    missing = expected - set(keys)
    extra = set(keys) - expected
    if missing or extra:
        await message.reply_text(
            f"List belum cocok dengan order ini. Belum ada hasil untuk {len(missing)} nomor; "
            f"nomor di luar order {len(extra)}. Kirim ulang seluruh list yang sesuai."
        )
        return True

    success, failed, unknown_results = [], [], []
    for line, _key in parsed:
        has_accepted = "✅" in line
        has_rejected = "❌" in line
        has_unknown = "❔" in line or bool(re.search(r"\bUNKNOWN\b", line, re.I))
        if sum((has_accepted, has_rejected, has_unknown)) != 1:
            await message.reply_text(
                "Setiap baris wajib memiliki tepat satu status: ✅, ❌, atau ❔ UNKNOWN. Kirim ulang list lengkap."
            )
            return True
        if has_rejected:
            reason = line.split("|", 1)[1].strip() if "|" in line else ""
            if not reason:
                await message.reply_text(
                    "Setiap hasil ❌ wajib disertai alasan asli IOH setelah tanda |. "
                    "Contoh: 085812345678 5678 ❌ | alasan penolakan dari IOH"
                )
                return True
            failed.append(line)
        elif has_accepted:
            success.append(line)
        else:
            unknown_results.append(line)

    draft = {
        "member_id": int(member_id), "success": success, "failed": failed,
        "unknown": unknown_results, "all_lines": lines,
        "admin_id": admin_id, "input_source": "ADMIN_SUBMITTED_LIST",
        "submitted_at": __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    context.user_data["stage8_draft"] = draft
    save_stage8_draft(int(member_id), draft)
    order["status"] = "WAITING_ADMIN_CONFIRM"
    persist_pending("order", int(member_id), order)
    PENDING_STAGE8_ADMIN_INPUT.pop(admin_id, None)
    context.user_data.pop("stage8_collect_member", None)
    PENDING_STAGE8_COLLECTING.discard(int(member_id))

    import sqlite3
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
        conn.execute(
            "INSERT OR IGNORE INTO admin_result_submissions(order_ref,member_id,admin_id,raw_list) VALUES(?,?,?,?)",
            (str(order.get("order_ref") or ""), int(member_id), admin_id, raw_text),
        )
        conn.execute(
            "INSERT INTO admin_audit_log(admin_id,action,detail) VALUES(?,?,?)",
            (admin_id, "INPUT_HASIL_ORDER", f"order_ref={order.get('order_ref')}; member_id={member_id}; sukses={len(success)}; ditolak={len(failed)}; unknown={len(unknown_results)}"),
        )
        conn.execute(
            "INSERT INTO order_audit(order_ref,member_id,actor_id,action,detail) VALUES(?,?,?,?,?)",
            (str(order.get("order_ref") or ""), int(member_id), admin_id, "ADMIN_SUBMITTED_RESULTS", f"sukses={len(success)}; ditolak={len(failed)}; unknown={len(unknown_results)}"),
        )
        conn.commit()

    # Preview payment totals for the admin before the final send confirmation.
    price_map = dict(order.get("prices") or {key: get_price(key, bool(order.get("vip"))) for key in order.get("providers", [])})
    phone_provider = {
        phone: next((key for key in order.get("providers", []) if phone.startswith(PROVIDER_PREFIXES.get(key, ()))), None)
        for phone, _iccid in order.get("number_list", [])
    }
    preview_charge = 0
    preview_counts = {}
    for item in success:
        key = stage8_order_key(item)
        phone = key.split()[0] if key else ""
        provider = phone_provider.get(phone)
        unit_price = int(price_map.get(provider, 0)) if provider else 0
        if not provider or unit_price <= 0:
            await message.reply_text(
                "❌ Harga provider untuk salah satu nomor sukses tidak ditemukan. "
                "Rekap belum dapat dikonfirmasi; periksa pengaturan provider dan harga."
            )
            remove_stage8_draft(int(member_id))
            context.user_data.pop("stage8_draft", None)
            order["status"] = "WAITING_ADMIN_RESULTS"
            persist_pending("order", int(member_id), order)
            return True
        preview_charge += unit_price
        preview_counts[provider] = preview_counts.get(provider, 0) + 1
    preview_wallet = min(get_balance(int(member_id)), preview_charge)
    preview_due = preview_charge - preview_wallet
    preview_lines = []
    for provider, count in sorted(preview_counts.items()):
        unit_price = int(price_map[provider])
        label = PROVIDERS.get(provider, (provider.upper(),))[0]
        preview_lines.append(f"• {label}: {count} PCS × Rp{unit_price:,} = Rp{count * unit_price:,}".replace(",", "."))
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("📨 KONFIRMASI & KIRIM REKAP", callback_data=f"stage8:send:{member_id}")],
        [InlineKeyboardButton("❌ BATAL", callback_data=f"stage8:cancel:{member_id}")],
    ])
    await message.reply_text(
        "📋 REKAP OTOMATIS SIAP DIPERIKSA\n\n"
        f"Total PCS: {len(lines)}\n"
        f"✅ BELUM AKTIF: {len(success)}\n"
        f"❌ DITOLAK: {len(failed)}\n"
        f"❔ UNKNOWN: {len(unknown_results)}\n\n"
        "💳 RINCIAN PEMBAYARAN\n"
        + (("\n".join(preview_lines) + "\n") if preview_lines else "Tidak ada hasil yang ditagihkan.\n")
        + f"Total tagihan: Rp{preview_charge:,}\n".replace(",", ".")
        + f"Saldo digunakan: Rp{preview_wallet:,}\n".replace(",", ".")
        + f"Sisa pembayaran: Rp{preview_due:,}\n\n".replace(",", ".")
        + ("✅ LUNAS" if preview_due == 0 else "⚠️ BELUM LUNAS") + "\n\n"
        "BOT membaca tanda dan keterangan dari list admin. Periksa hasil dan pembayaran, lalu tekan KONFIRMASI & KIRIM REKAP.\n"
        "Catatan: list ini dicatat sebagai input admin, bukan respons API mentah IOH.",
        reply_markup=kb,
    )
    return True


async def stage8_admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q:
        return
    if q.from_user.id not in ADMIN_IDS:
        await q.answer("Khusus admin.", show_alert=True)
        return
    await q.answer()
    _, action, raw_id = q.data.split(":")
    member_id = int(raw_id)
    if action == "cancel":
        PENDING_STAGE8_COLLECTING.discard(member_id)
        existing_draft = PENDING_STAGE8_DRAFTS.get(member_id) or context.user_data.get("stage8_draft") or {}
        input_admin_id = int(existing_draft.get("admin_id", q.from_user.id) or q.from_user.id)
        PENDING_STAGE8_ADMIN_INPUT.pop(input_admin_id, None)
        PENDING_STAGE8_ADMIN_INPUT.pop(int(q.from_user.id), None)
        release_order_claim(member_id)
        remove_stage8_draft(member_id)
        context.user_data.pop("stage8_collect_member", None)
        context.user_data.pop("stage8_input_section", None)
        context.user_data.pop("stage8_draft", None)
        order = PENDING_STAGE8_ORDERS.get(member_id)
        if order:
            order["status"] = "WAITING_ADMIN_RESULTS"
            order.pop("result_input_admin", None)
            persist_pending("order", member_id, order)
        await q.message.reply_text("Input/konfirmasi hasil dibatalkan. Order tetap tersimpan; saldo belum dipotong.")
        return
    if action != "send":
        await q.message.reply_text("Aksi tidak dikenal. Gunakan tombol pada panel hasil terbaru.")
        return
    draft = PENDING_STAGE8_DRAFTS.get(member_id) or context.user_data.get("stage8_draft")
    order = PENDING_STAGE8_ORDERS.get(member_id)
    if not draft or draft.get("member_id") != member_id or not order:
        await q.message.reply_text("Draf/order tidak tersedia. Tekan PROSES lagi.")
        return
    if draft.get("input_source") != "ADMIN_SUBMITTED_LIST" or int(draft.get("admin_id", 0)) not in ADMIN_IDS:
        await q.message.reply_text("Sumber hasil tidak valid. Kirim ulang list hasil melalui panel admin.")
        return
    success, failed = draft["success"], draft["failed"]
    unknown = draft.get("unknown", [])
    price_map = dict(order.get("prices") or {key: get_price(key, bool(order.get("vip"))) for key in order.get("providers", [])})
    phone_provider = {}
    for phone, iccid in order["number_list"]:
        phone_provider[phone] = next((k for k in order["providers"] if phone.startswith(PROVIDER_PREFIXES.get(k, ()))), None)
    charge = sum(price_map.get(phone_provider.get((stage8_order_key(item) or " ").split()[0]), 0) for item in success)
    bal = get_balance(member_id)
    wallet_used = min(bal, charge)
    due = charge - wallet_used
    details = ("SUMBER INPUT: LIST HASIL ADMIN (BUKAN RAW API IOH)\n"
               + "SUKSES\n" + "\n".join(success) + "\nGAGAL\n" + "\n".join(failed)
               + "\nUNKNOWN\n" + "\n".join(unknown))
    provider_counts = {}
    for item in success:
        key = stage8_order_key(item)
        phone = key.split()[0] if key else ""
        provider = phone_provider.get(phone, "lainnya")
        provider_counts[provider] = provider_counts.get(provider, 0) + 1
    payment_lines = []
    for provider, count in sorted(provider_counts.items()):
        unit_price = int(price_map.get(provider, 0))
        label = PROVIDERS.get(provider, (provider.upper(),))[0]
        payment_lines.append(f"• {label}: {count} PCS × Rp{unit_price:,} = Rp{count * unit_price:,}".replace(",", "."))
    result_parts = []
    if success:
        result_parts.append("✅ ICCID DITERIMA IOH — status nomor: BELUM AKTIF.")
    if failed:
        result_parts.append("❌ ICCID DITOLAK IOH — alasan mengikuti respons asli IOH. Nomor ditolak tidak dipotong saldonya.")
    if unknown:
        result_parts.append("❔ Nomor UNKNOWN belum dapat dipastikan. Nomor ini tidak ditagihkan dan menunggu verifikasi admin.")
    result_message = "\n\n".join(result_parts) or "Belum ada hasil yang dapat dikonfirmasi."
    payment_message = (
        "✅ PEMBAYARAN LUNAS."
        if due == 0
        else "⚠️ SEGERA LUNASI PEMBAYARAN ANDA."
    )
    text = (
        f"📋 REKAP PEMERIKSAAN ICCID DSE\n"
        f"Nomor Order: {order.get('order_ref', '-')}\n"
        f"Total PCS: {len(order.get('number_list', []))}\n\n✅ ICCID DITERIMA / BELUM AKTIF ({len(success)}):\n" +
        ("\n".join(success) or "Tidak ada") +
        f"\n\n❌ ICCID DITOLAK IOH ({len(failed)}):\n" + ("\n".join(failed) or "Tidak ada") +
        f"\n\n❔ UNKNOWN ({len(unknown)}):\n" + ("\n".join(unknown) or "Tidak ada") +
        f"\nUNKNOWN belum ditagihkan dan menunggu verifikasi admin.\n" +
        f"\nRINCIAN BIAYA:\n" + ("\n".join(payment_lines) if payment_lines else "Tidak ada hasil yang ditagihkan.") +
        f"\n\nBiaya pemeriksaan hasil BELUM AKTIF: Rp{charge:,}\n".replace(",", ".") +
        f"Saldo digunakan: Rp{wallet_used:,}\n".replace(",", ".") +
        f"Sisa pembayaran: Rp{due:,}\n\n".replace(",", ".") +
        result_message + "\n\n" + payment_message
    )
    # Debit, rekap, dan notifikasi disimpan atomik sebelum pesan dikirim.
    # Kegagalan Telegram tidak membatalkan transaksi; outbox akan mencoba ulang.
    if member_id in STAGE8_SENDING:
        await q.message.reply_text("⏳ Rekap sedang difinalisasi. Tunggu sebentar.")
        return
    STAGE8_SENDING.add(member_id)
    order_ref = str(order.get("order_ref") or f"order:{member_id}:{q.message.message_id}")
    try:
        _new_balance, finalized = finalize_order_once(
            f"debit:{order_ref}", member_id, wallet_used,
            (member_id, order["name"], charge, wallet_used, due, len(success), len(failed), details, int(due == 0)),
            outbox_text=text,
        )
    except ValueError:
        await q.message.reply_text("❌ Saldo berubah dan tidak mencukupi. Transaksi belum difinalisasi; periksa saldo dan hubungi admin.")
        return
    except Exception:
        logger.exception("Gagal memfinalisasi order %s", order_ref)
        await q.message.reply_text("❌ Finalisasi database gagal. Order tetap tersimpan untuk pemeriksaan admin.")
        return
    finally:
        STAGE8_SENDING.discard(member_id)

    try:
        delivered = await send_pending_outbox(context.bot)
    except Exception:
        logger.exception("Pemrosesan outbox gagal setelah finalisasi order %s", order_ref)
        delivered = 0
    if get_outbox_status(f"order-recap:debit:{order_ref}") != "SENT":
        await q.message.reply_text("⚠️ Transaksi dan saldo sudah difinalisasi. Pesan rekap belum terkonfirmasi; sistem akan mencoba ulang otomatis.")
    if not finalized:
        await q.message.reply_text("ℹ️ Order ini sudah pernah difinalisasi. Tidak ada pemotongan saldo ulang.")
    admin_kb = InlineKeyboardMarkup([[InlineKeyboardButton("💰 SISA BAYAR", callback_data="stage8:dues:0")]])
    await q.message.reply_text(
        f"REKAP MEMBER {member_id}\nStatus: {'LUNAS' if due == 0 else 'BELUM LUNAS'}\nSisa bayar: Rp{due:,}\nUNKNOWN menunggu: {len(unknown)} nomor".replace(",", "."),
        reply_markup=admin_kb
    )
    context.user_data.pop("stage8_draft", None)
    PENDING_STAGE8_ADMIN_INPUT.pop(int(draft.get("admin_id", q.from_user.id) or q.from_user.id), None)
    PENDING_STAGE8_ADMIN_INPUT.pop(int(q.from_user.id), None)
    remove_stage8_draft(member_id)
    release_order_claim(member_id)
    PENDING_STAGE8_ORDERS.pop(member_id, None)
    persist_pending("order", member_id, None)


async def stage8_dues_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q:
        return
    if q.from_user.id not in ADMIN_IDS:
        await q.answer("Khusus admin.", show_alert=True); return
    await q.answer()
    import sqlite3
    with sqlite3.connect(DB_PATH) as conn:
        rows = conn.execute("SELECT id,member_id,member_name,remaining_due FROM stage8_recap WHERE is_paid=0 ORDER BY id").fetchall()
    if not rows:
        await q.message.reply_text("Tidak ada sisa pembayaran.")
        return
    for rid, mid, name, due in rows:
        kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ TANDAI LUNAS", callback_data=f"stage8:paid:{rid}")]])
        await q.message.reply_text(f"{name} ({mid})\nSisa bayar: Rp{due:,}".replace(",", "."), reply_markup=kb)


async def stage8_paid_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    q = update.callback_query
    if not q:
        return
    if q.from_user.id not in ADMIN_IDS:
        await q.answer("Khusus admin.", show_alert=True); return
    await q.answer()
    rid = int(q.data.split(":")[2])
    import sqlite3
    with sqlite3.connect(DB_PATH, timeout=30) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT member_id,is_paid,remaining_due,member_name FROM stage8_recap WHERE id=?", (rid,)).fetchone()
        if not row or row[1]:
            conn.rollback()
            await q.message.reply_text("Tagihan tidak ditemukan atau sudah lunas."); return
        paid_amount = int(row[2] or 0)
        conn.execute("UPDATE stage8_recap SET is_paid=1,remaining_due=0 WHERE id=? AND is_paid=0", (rid,))
        if paid_amount > 0:
            conn.execute("INSERT OR IGNORE INTO finance_income(ref,member_id,member_name,amount,category,note) VALUES(?,?,?,?,?,?)",
                         (f"dues:{rid}", int(row[0]), row[3] or "Member", paid_amount, "PELUNASAN ORDER", f"Pelunasan rekap #{rid}"))
        conn.commit()
    await context.bot.send_message(chat_id=row[0], text="✅ PEMBAYARAN DITERIMA.\nTERIMA KASIH TELAH BERLANGGANAN 🙏")
    await q.message.reply_text(f"Member {row[0]} ditandai LUNAS. Pemasukan tercatat Rp{paid_amount:,}.".replace(",", "."))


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
        await progress.edit_text(
            "❌ <b>BUKTI TRANSFER DITOLAK</b>\n\n"
            f"Nominal yang terbaca: <b>Rp{ocr_amount:,}</b>\n".replace(",", ".") +
            f"Minimal pembayaran 50%: <b>Rp{minimum_payment:,}</b>\n\n".replace(",", ".") +
            "Silakan bayar minimal 50% dari total tagihan lalu kirim bukti yang benar.\n"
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
    admin_caption = (
        "🧾 BUKTI TRANSFER BARU — PERLU PEMERIKSAAN ADMIN\n\n"
        f"Jenis: {'TOP UP SALDO MANDIRI' if payment_kind == 'standalone_topup' else 'DP ORDER'}\n"
        f"Member: {user.full_name if user else 'Tidak diketahui'}\n"
        f"Telegram ID: {user.id if user else message.from_user.id}\n"
        f"Username: @{user.username if user and user.username else '-'}\n"
        f"Provider: {provider_text}\n"
        f"Jumlah nomor: {len(context.user_data.get('submitted_number_list', []))}\n"
        f"Total tagihan: Rp{total:,}.\n".replace(",", ".") +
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
        "minimum_due": int(context.user_data.get("minimum_topup_required", 0) or 0),
        "quantity": len(context.user_data.get("submitted_number_list", [])),
        "kind": payment_kind,
        "requested_amount": int(context.user_data.get("standalone_topup_requested", 0) or 0),
        "proof_ref": str(message.photo[-1].file_id),
        "order_ref": str(context.user_data.get("stage5_order", {}).get("order_ref") or uuid.uuid4().hex),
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


async def stage6_admin_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if query is None or not query.data:
        return
    if query.from_user.id not in ADMIN_IDS:
        await query.answer("Khusus admin.", show_alert=True)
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
        PENDING_STAGE6.pop(member_id, None)
        persist_pending("payment", member_id, None)
        await context.bot.send_message(
            chat_id=record["chat_id"],
            text="❌ Bukti pembayaran ditolak admin. Saldo tidak ditambahkan. Silakan hubungi admin."
        )
        await query.message.reply_text("Pembayaran ditolak. Saldo tidak berubah.")
    elif action == "approve":
        amount = int(record.get("approved_amount", 0))
        if amount <= 0:
            await query.message.reply_text("Nominal belum dimasukkan. Tekan INPUT NOMINAL SALDO terlebih dahulu.")
            return
        # Satu bukti pembayaran hanya boleh menambah saldo dan kas sekali.
        proof_ref = record.get("proof_file_id") or f"stage6:{member_id}:{record.get('chat_id')}:{record.get('total')}"
        balance, credited_now = credit_member_topup_once(
            f"topup:{proof_ref}", member_id, amount, record.get("name", "Member")
        )
        if not credited_now:
            PENDING_STAGE6.pop(member_id, None)
            persist_pending("payment", member_id, None)
            await query.message.reply_text("Transaksi ini sudah pernah dikreditkan. Tidak ada penambahan saldo kedua kali.")
            return
        record["income_recorded"] = True
        persist_pending("payment", member_id, record)
        await context.bot.send_message(
            chat_id=record["chat_id"],
            text=("✅ SALDO BERHASIL DITAMBAHKAN\n"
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
            await query.message.reply_text(f"Saldo member {member_id} berhasil ditambahkan dan order masuk antrean admin.")
        else:
            # The top-up is already credited idempotently. Keep the payment record for safe recovery.
            await query.message.reply_text("Saldo sudah ditambahkan, tetapi order belum berhasil masuk antrean. Data pembayaran dipertahankan untuk pemulihan; hubungi admin.")


async def receive_admin_amount(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    message = update.effective_message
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
    if record.get("kind") != "standalone_topup" and amount < minimum_due:
        await message.reply_text(f"Nominal terlalu kecil. Minimal kredit untuk memenuhi DP 50% adalah Rp{minimum_due:,}.".replace(",", "."), reply_markup=cancel_keyboard())
        return True
    record["approved_amount"] = amount
    persist_pending("payment", int(member_id), record)
    context.user_data.pop("stage6_amount_for", None)
    keyboard = InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ SETUJU — TAMBAHKAN SALDO", callback_data=f"stage6:approve:{member_id}")],
        [InlineKeyboardButton("❌ BATAL", callback_data=f"stage6:reject:{member_id}")],
    ])
    await message.reply_text(
        f"KONFIRMASI SALDO MEMBER {member_id}\nNominal saldo: Rp{amount:,}\nPilih SETUJU atau BATAL.".replace(",", "."),
        reply_markup=keyboard)
    return True


async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Cancel only the current draft; show one clean home keyboard, never repeat notices."""
    collecting_mid = context.user_data.get("stage8_collect_member")
    for key in ("selected_providers", "vip_requested", "awaiting_number_list", "submitted_number_list", "awaiting_payment", "awaiting_transfer_proof", "stage6_amount_for", "stage8_collect_member", "stage8_input_section", "stage8_success", "stage8_failed", "stage8_draft", "awaiting_standalone_topup_amount", "standalone_topup_requested", "payment_kind", "price_edit_target", "reject_order_member", "reject_prompt_message_id", "awaiting_promo_content"):
        context.user_data.pop(key, None)
    if collecting_mid is not None:
        PENDING_STAGE8_COLLECTING.discard(int(collecting_mid))
        if user := update.effective_user:
            PENDING_STAGE8_ADMIN_INPUT.pop(int(user.id), None)
            release_order_claim(int(collecting_mid), int(user.id))
    msg = update.effective_message
    user = update.effective_user
    if not msg or not user:
        return
    markup = admin_reply_keyboard() if user.id in ADMIN_IDS else member_reply_keyboard()
    # No repeated "Proses dibatalkan" message; the home screen itself confirms reset.
    text = "⚙️ BIOMETRIK DSE\nPANEL ADMIN\n\nPilih fungsi yang ingin dikelola." if user.id in ADMIN_IDS else "✨ MENU UTAMA BIOMETRIK DSE\nPilih layanan melalui keyboard di bawah."
    await msg.reply_text(text, reply_markup=markup)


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
        await context.bot.delete_message(chat_id=data["chat_id"], message_id=data["message_id"])
        logger.info("Pesan promo VIP dihapus otomatis dari grup.")
    except Exception:
        logger.exception("Gagal menghapus pesan promo VIP; periksa izin bot di grup.")


async def post_group_promo(context: ContextTypes.DEFAULT_TYPE) -> None:
    if not PROMO_GROUP_ID:
        return
    config = get_promo_config()
    custom_text = bool(config.get("text"))
    caption = (config.get("text") if custom_text else VIP_TEXT) + "\n\nKlik /start di chat pribadi bot untuk memesan."
    parse_mode = None if custom_text else ParseMode.HTML
    try:
        photo_id = config.get("photo_file_id")
        if photo_id:
            sent = await context.bot.send_photo(chat_id=int(PROMO_GROUP_ID), photo=photo_id,
                caption=caption[:1024], parse_mode=parse_mode)
        elif VIP_POSTER_PATH.is_file():
            with VIP_POSTER_PATH.open("rb") as poster:
                sent = await context.bot.send_photo(chat_id=int(PROMO_GROUP_ID), photo=poster,
                    caption=caption[:1024], parse_mode=parse_mode)
        else:
            sent = await context.bot.send_message(chat_id=int(PROMO_GROUP_ID), text=caption[:4096], parse_mode=parse_mode)
        context.job_queue.run_once(delete_group_promo, when=600,
            data={"chat_id": sent.chat_id, "message_id": sent.message_id},
            name=f"delete_vip_{sent.message_id}")
        logger.info("Promo VIP diposting ke grup; penghapusan dijadwalkan 10 menit lagi.")
    except Exception:
        logger.exception("Gagal mengirim promo VIP ke grup; periksa PROMO_GROUP_ID dan izin bot.")


async def post_init(app: Application) -> None:
    if app.job_queue:
        app.job_queue.run_repeating(lambda context: send_pending_outbox(context.bot), interval=60, first=10,
                                    name="retry_notification_outbox")
    if app.job_queue:
        async def scheduled_backup(context):
            try:
                path=create_database_backup()
                logger.info("Backup harian berhasil: %s", path)
                for admin_id in ADMIN_IDS:
                    try: await context.bot.send_message(admin_id, f"✅ Backup harian berhasil: {path.name}")
                    except Exception: logger.exception("Notifikasi backup gagal")
            except Exception:
                logger.exception("Backup harian gagal")
                for admin_id in ADMIN_IDS:
                    try: await context.bot.send_message(admin_id, "🚨 BACKUP HARIAN GAGAL. Periksa log Railway dan volume DATA_DIR.")
                    except Exception: logger.exception("Notifikasi backup gagal")
        app.job_queue.run_daily(scheduled_backup, time=dt_time(hour=3, minute=0, tzinfo=ZoneInfo("Asia/Jakarta")), name="daily_database_backup")
    if app.job_queue and PROMO_GROUP_ID:
        jakarta = ZoneInfo("Asia/Jakarta")
        for hour in (8, 10, 12, 14, 16, 18, 20, 22):
            app.job_queue.run_daily(
                post_group_promo,
                time=dt_time(hour=hour, minute=0, tzinfo=jakarta),
                name=f"promo_vip_group_{hour:02d}00",
            )
        logger.info("Jadwal promo VIP aktif setiap hari pukul 08,10,12,14,16,18,20,22 WIB; hapus setelah 10 menit.")
    elif not PROMO_GROUP_ID:
        logger.warning("ID grup promo belum diatur. Atur PROMO_GROUP_ID atau ID_GROUP_PROMO.")
    else:
        logger.error("JobQueue tidak tersedia; pastikan python-telegram-bot[job-queue] terpasang.")


def main() -> None:
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN belum diatur pada Environment Variables.")

    init_db()
    restore_pending_workflows()
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("keuangan", finance_command))
    app.add_handler(CommandHandler("catatmasuk", manual_income_command))
    app.add_handler(CommandHandler("status", status_command))
    app.add_handler(CommandHandler("komplain", complaint_command))
    app.add_handler(CommandHandler("backup", backup_command))
    app.add_handler(CommandHandler("setstatus", setstatus_command))
    app.add_handler(CommandHandler("menu", group_menu))
    app.add_handler(CallbackQueryHandler(group_menu_callback, pattern=r"^group:(normal|vip|cancel)$"))
    app.add_handler(CallbackQueryHandler(menu_callback, pattern=r"^menu:"))
    app.add_handler(CallbackQueryHandler(list_review_callback, pattern=r"^list:(edit|send|cancel)$"))
    app.add_handler(CallbackQueryHandler(admin_menu_callback, pattern=r"^admin:"))
    app.add_handler(CallbackQueryHandler(admin_member_export_callback, pattern=r"^adminexport:(all|active|vip|blocked)$"))
    app.add_handler(CallbackQueryHandler(admin_promo_callback, pattern=r"^adminpromo:(edit|post|delete)$"))
    app.add_handler(CallbackQueryHandler(admin_provider_callback, pattern=r"^adminprov:toggle:(im3|3id|smartfren|xl_axis)$"))
    app.add_handler(CallbackQueryHandler(admin_price_callback, pattern=r"^adminprice:set:(im3|3id|smartfren|xl_axis):(normal|vip)$"))
    app.add_handler(CommandHandler("batal", cancel_command))
    app.add_handler(CallbackQueryHandler(provider_selected, pattern=r"^provider:"))
    app.add_handler(CallbackQueryHandler(stage6_admin_callback, pattern=r"^stage6:(amount|approve|reject):\d+$"))
    app.add_handler(CallbackQueryHandler(stage5_admin_callback, pattern=r"^stage5:(copy|process|cancel|reject):\d+$"))
    app.add_handler(CallbackQueryHandler(stage8_admin_callback, pattern=r"^stage8:(send|cancel):\d+$"))
    app.add_handler(CallbackQueryHandler(stage8_dues_callback, pattern=r"^stage8:dues:0$"))
    app.add_handler(CallbackQueryHandler(stage8_paid_callback, pattern=r"^stage8:paid:\d+$"))
    async def photo_router(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if await receive_promo_content(update, context):
            return
        await receive_payment_proof(update, context)
    app.add_handler(MessageHandler(filters.PHOTO, photo_router))
    app.add_handler(MessageHandler(filters.Document.ALL, receive_number_list))
    # Handler teks umum menangani dua kondisi: input nominal admin dan list member.
    # receive_number_list memanggil receive_admin_amount terlebih dahulu.
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, receive_number_list))

    logger.info("BIOMETRIK DSE berjalan. Mode pemeriksaan ICCID saja; tidak ada biometrik/registrasi.")
    logger.info("V4.3 aktif: admin mengirim satu list hasil; BOT memvalidasi, membuat rekap dan menghitung tagihan. Input admin dicatat terpisah dari respons API IOH.")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
