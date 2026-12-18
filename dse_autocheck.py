"""
DSE AUTO CHECK - sequential checking engine.

This module deliberately does not automate the IOH registration page or invent
subscriber status. Connect an authorized checker by implementing check_one().
Only explicit, documented provider responses are mapped to final statuses.
"""
from __future__ import annotations

import asyncio
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable, Optional

DB_PATH = Path(os.getenv("DSE_AUTOCHECK_DB", "biometrik_dse.sqlite3"))
VALID_STATUSES = {"REGISTERED", "NOT_REGISTERED", "ICCID_INVALID", "UNKNOWN", "ERROR"}

@dataclass
class CheckInput:
    phone: str
    iccid4: str

@dataclass
class CheckResult:
    phone: str
    status: str
    detail: str = ""

def normalize_phone(value: str) -> Optional[str]:
    digits = re.sub(r"\D", "", value or "")
    if digits.startswith("628"):
        digits = "0" + digits[2:]
    if not re.fullmatch(r"08\d{8,11}", digits):
        return None
    return digits

def parse_line(line: str) -> Optional[CheckInput]:
    # Accept 628... or 08... and separators: whitespace, #, comma, slash.
    m = re.fullmatch(r"\s*((?:628|08)\d{8,11})\s*(?:[#,/]|\s)\s*(\d{4})\s*", line or "")
    if not m:
        return None
    phone = normalize_phone(m.group(1))
    return CheckInput(phone, m.group(2)) if phone else None

def init_db(db_path: Path = DB_PATH) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS dse_autocheck_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id TEXT NOT NULL,
                phone TEXT NOT NULL,
                status TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT '',
                checked_at INTEGER NOT NULL
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_dse_autocheck_batch ON dse_autocheck_results(batch_id)")

class AuthorizedChecker:
    """Implement this with a documented, authorized provider API/SDK."""
    async def check_one(self, item: CheckInput) -> CheckResult:
        return CheckResult(item.phone, "UNKNOWN",
                           "Sumber pemeriksaan resmi belum dikonfigurasi.")

async def run_batch(
    batch_id: str,
    lines: list[str],
    checker: AuthorizedChecker | None = None,
    delay_seconds: float = 1.0,
    db_path: Path = DB_PATH,
    on_result: Callable[[int, int, CheckResult], Awaitable[None]] | None = None,
) -> list[CheckResult]:
    """
    Processes one number at a time, stores every result, then moves to next.
    No registration step is performed. Unknown responses remain UNKNOWN.
    """
    init_db(db_path)
    checker = checker or AuthorizedChecker()
    parsed: list[CheckInput] = []
    results: list[CheckResult] = []
    for line in lines:
        item = parse_line(line)
        if item is None:
            # Preserve invalid line as an error result without guessing its phone.
            results.append(CheckResult("", "ERROR", "Format harus nomor HP + 4 digit ICCID."))
            continue
        parsed.append(item)

    total = len(parsed)
    for index, item in enumerate(parsed, start=1):
        try:
            result = await checker.check_one(item)
            if result.status not in VALID_STATUSES:
                result = CheckResult(item.phone, "UNKNOWN", "Respons sumber tidak dikenali.")
        except Exception:
            result = CheckResult(item.phone, "ERROR", "Pemeriksaan gagal; coba lagi nanti.")
        if result.phone != item.phone:
            result = CheckResult(item.phone, "UNKNOWN", "Respons tidak cocok dengan nomor yang diperiksa.")
        with sqlite3.connect(db_path) as conn:
            conn.execute(
                """INSERT INTO dse_autocheck_results
                   (batch_id, phone, status, detail, checked_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (batch_id, result.phone, result.status, result.detail, int(time.time())),
            )
        results.append(result)
        if on_result:
            await on_result(index, total, result)
        if index < total and delay_seconds > 0:
            await asyncio.sleep(delay_seconds)
    return results
