"""DSE AUTO CHECK - lapisan aman validasi nomor + 4 digit ICCID.

Tidak melakukan OTP, scan wajah, biometrik, atau registrasi.
Tidak menebak endpoint/API IOH. Tanpa adapter resmi yang disediakan IOH,
hasil selalu UNKNOWN. Adapter resmi harus mengembalikan respons mentah
serta penanda accepted/rejected yang dapat diverifikasi.
"""
from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional, Any

PHONE_RE = re.compile(r"^628\d{7,11}$")
ICCID4_RE = re.compile(r"^\d{4}$")

@dataclass(frozen=True)
class IOHResponse:
    # accepted/rejected hanya boleh diisi berdasarkan kontrak resmi IOH.
    decision: str  # "accepted", "rejected", or "unknown"
    raw: str        # respons asli IOH, tidak boleh direkayasa
    reason: str = ""  # alasan asli IOH jika ditolak
    verified: bool = False

@dataclass(frozen=True)
class CheckResult:
    status: str
    reason: str
    attempts: int
    checked_at: str
    raw_responses: tuple[str, ...]

# Adapter sengaja tidak dikonfigurasi. Integrasi baru boleh dipasang setelah
# IOH memberikan endpoint, autentikasi, dokumentasi, dan izin tertulis.
OfficialIOHAdapter = Callable[[str, str], IOHResponse]

class ICCIDAutoChecker:
    def __init__(self, db_path: str | Path, adapter: Optional[OfficialIOHAdapter] = None):
        self.db_path = str(db_path)
        self.adapter = adapter
        self._init_db()

    def _init_db(self) -> None:
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS iccid_check_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                phone TEXT NOT NULL,
                iccid_last4 TEXT NOT NULL,
                status TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT '',
                attempts INTEGER NOT NULL,
                checked_at TEXT NOT NULL,
                raw_responses TEXT NOT NULL
            )""")

    @staticmethod
    def validate(phone: str, iccid_last4: str) -> tuple[str, str]:
        phone = re.sub(r"[\s-]", "", str(phone))
        iccid_last4 = str(iccid_last4).strip()
        if not PHONE_RE.fullmatch(phone):
            raise ValueError("Nomor harus berformat 628 diikuti 7-11 digit; jangan gunakan 08 atau 0 di depan.")
        if not ICCID4_RE.fullmatch(iccid_last4):
            raise ValueError("ICCID harus tepat 4 digit terakhir.")
        return phone, iccid_last4

    def check(self, phone: str, iccid_last4: str) -> CheckResult:
        phone, iccid_last4 = self.validate(phone, iccid_last4)
        raws: list[str] = []
        status, reason, attempts = "UNKNOWN", "Akses pemeriksaan resmi IOH belum dikonfigurasi atau respons belum terverifikasi.", 0

        # Tanpa adapter resmi: jangan mengakses halaman registrasi atau mengarang hasil.
        if self.adapter is not None:
            for attempt in range(1, 3):  # maksimal dua pemeriksaan total
                attempts = attempt
                try:
                    response = self.adapter(phone, iccid_last4)
                    if not isinstance(response, IOHResponse):
                        raise TypeError("Adapter harus mengembalikan IOHResponse.")
                    raws.append(response.raw or "")
                    if response.verified and response.decision == "accepted":
                        status, reason = "BELUM AKTIF", ""
                        break
                    if response.verified and response.decision == "rejected" and response.reason.strip():
                        status, reason = "DITOLAK", response.reason.strip()
                        break
                    # Respons tidak jelas: ulang satu kali saja.
                    status, reason = "UNKNOWN", "Respons IOH tidak jelas/tidak terverifikasi setelah pemeriksaan ulang." if attempt == 2 else "Respons IOH belum jelas; dilakukan satu pemeriksaan ulang."
                except Exception as exc:
                    raws.append(json.dumps({"adapter_error": str(exc)[:300]}, ensure_ascii=False))
                    status, reason = "UNKNOWN", "Pemeriksaan gagal atau respons tidak dapat diverifikasi."
                    if attempt == 2:
                        break

        checked_at = datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""INSERT INTO iccid_check_audit
                (phone,iccid_last4,status,reason,attempts,checked_at,raw_responses)
                VALUES(?,?,?,?,?,?,?)""",
                (phone, iccid_last4, status, reason, attempts,
                 checked_at, json.dumps(raws, ensure_ascii=False)))
        return CheckResult(status, reason, attempts, checked_at, tuple(raws))


def format_result(result: CheckResult) -> str:
    if result.status == "BELUM AKTIF":
        return "✅ BELUM AKTIF\nICCID diterima oleh IOH."
    if result.status == "DITOLAK":
        return "❌ DITOLAK\nAlasan IOH: " + result.reason
    return "❔ UNKNOWN\n" + result.reason
