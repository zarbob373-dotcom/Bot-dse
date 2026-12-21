import ast
import os
import sqlite3
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

# bot.py chooses its database directory at import time. Create a private directory
# before importing it so no test can ever touch the production /data volume.
_TEST_DATA = Path(tempfile.mkdtemp(prefix="dse-qa-"))
os.environ["DSE_DATA_DIR"] = str(_TEST_DATA)
os.environ.setdefault("BOT_TOKEN", "123456:TEST_TOKEN_NOT_FOR_PRODUCTION")
os.environ.setdefault("BOT_USERNAME", "DSEAutomatedTestBot")
os.environ.setdefault("ADMIN_IDS", "1")
os.environ.setdefault("PROMO_GROUP_ID", "-1000000000001")

import bot  # noqa: E402


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    db_path = tmp_path / "biometrik_dse_test.sqlite3"
    monkeypatch.setattr(bot, "DB_PATH", db_path)
    bot.PENDING_STAGE6.clear()
    bot.PENDING_STAGE8_ORDERS.clear()
    bot.PENDING_STAGE8_DRAFTS.clear()
    bot.STAGE8_SENDING.clear()
    bot.init_db()
    yield db_path


def sql(path, statement, params=()):
    with sqlite3.connect(path) as conn:
        return conn.execute(statement, params).fetchall()


def seed_balance(path, user_id=101, balance=1000, free_pcs=0):
    with sqlite3.connect(path) as conn:
        conn.execute(
            "INSERT INTO member_balances(user_id,balance) VALUES(?,?)",
            (user_id, balance),
        )
        conn.execute(
            "INSERT INTO member_free_registration_wallet(member_id,balance_pcs) VALUES(?,?)",
            (user_id, free_pcs),
        )


def test_source_parses_as_valid_python():
    source = Path(bot.__file__).read_text(encoding="utf-8")
    ast.parse(source)


def test_provider_seed_has_no_retired_blank_provider():
    path = bot.DB_PATH
    assert {r[0] for r in sql(path, "SELECT provider_key FROM provider_prices WHERE mode='normal'")} == {
        "im3", "3id", "smartfren", "xl_axis"
    }
    assert sql(path, "SELECT provider_key FROM provider_status WHERE provider_key=''") == []
    assert set(bot.PROVIDERS) == {"im3", "3id", "smartfren", "xl_axis"}


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0, "0 menit"),
        (59, "0 menit"),
        (60, "1 menit"),
        (3600, "1 jam"),
        (3660, "1 jam 1 menit"),
        (86400, "1 hari"),
        (90060, "1 hari 1 jam 1 menit"),
        (-10, "0 menit"),
    ],
)
def test_queue_duration_format(seconds, expected):
    assert bot.format_queue_duration(seconds) == expected


def test_jakarta_datetime_parsing_handles_naive_aware_and_invalid_values():
    naive = bot.parse_jakarta_datetime("2026-12-21T12:30:00")
    assert naive is not None and naive.utcoffset().total_seconds() == 7 * 3600

    aware = bot.parse_jakarta_datetime("2026-12-21T05:30:00+00:00")
    assert aware is not None and aware.hour == 12 and aware.utcoffset().total_seconds() == 7 * 3600

    assert bot.parse_jakarta_datetime(None) is None
    assert bot.parse_jakarta_datetime("not-a-date") is None


def test_provider_promo_datetime_parser_accepts_mobile_spacing_and_rejects_bad_date():
    parsed = bot.parse_provider_promo_datetime("21 - 12 - 2026 10 : 30")
    assert parsed == "2026-12-21T10:30+07:00"
    assert bot.parse_provider_promo_datetime("31-02-2026 10:30") is None
    assert bot.parse_provider_promo_datetime("") is None


def test_indonesian_phone_normalization_and_list_parser():
    assert bot.normalize_phone_for_validation("+62 812-3456-7890") == "081234567890"
    assert bot.normalize_phone_for_validation("0812 3456 7890") == "081234567890"
    assert bot.parse_member_list_line("081234567890 # 1234 ✅") == ("081234567890", "1234")
    assert bot.parse_member_list_line("6281234567890 / 9876") == ("081234567890", "9876")
    assert bot.parse_member_list_line("081234567890 12345") is None
    assert bot.parse_member_list_line("nomor-salah 1234") is None


def test_telegram_text_split_never_exceeds_limit_and_preserves_long_line():
    original = "A" * 8101
    chunks = bot._split_telegram_text(original, limit=3500)
    assert len(chunks) == 3
    assert all(len(chunk) <= 3500 for chunk in chunks)
    assert "".join(chunks) == original


def test_telegram_text_split_preserves_line_content():
    original = "baris satu\nbaris dua\nbaris tiga"
    chunks = bot._split_telegram_text(original, limit=12)
    assert all(len(chunk) <= 12 for chunk in chunks)
    assert "\n".join(chunks) == original


def test_plain_telegram_fallback_removes_markup_and_unescapes_entities():
    assert bot._plain_telegram_text("<b>Halo</b><br><i>DSE &amp; Store</i>") == "Halo\nDSE & Store"


def test_ocr_amount_requires_one_unambiguous_candidate():
    assert bot.extract_ocr_amount("Transfer berhasil. Total Rp50.000") == 50000
    assert bot.extract_ocr_amount("Nominal Rp50.000 dan saldo Rp200.000") is None
    assert bot.extract_ocr_amount("Nominal tidak terbaca") is None
    assert bot.extract_ocr_amount("Rp999") is None


def test_debit_wallet_is_idempotent_and_never_negative(isolated_database):
    seed_balance(isolated_database, balance=1000)
    first_balance, first_created = bot.debit_wallet_once("order-A", 101, 400)
    second_balance, second_created = bot.debit_wallet_once("order-A", 101, 400)

    assert (first_balance, first_created) == (600, True)
    assert (second_balance, second_created) == (600, False)
    assert sql(isolated_database, "SELECT balance FROM member_balances WHERE user_id=101") == [(600,)]
    assert sql(isolated_database, "SELECT COUNT(*) FROM wallet_debit_ledger WHERE ref='order-A'") == [(1,)]

    with pytest.raises(ValueError, match="Saldo tidak mencukupi"):
        bot.debit_wallet_once("order-B", 101, 601)
    assert sql(isolated_database, "SELECT balance FROM member_balances WHERE user_id=101") == [(600,)]


def test_finalize_order_atomically_debits_wallet_bonus_and_recap_once(isolated_database):
    seed_balance(isolated_database, balance=1000, free_pcs=5)
    recap = (101, "QA Member", 1500, 500, 1000, 2, 1, "2 sukses; 1 gagal", 0)

    first_balance, created = bot.finalize_order_once(
        "order-final-1", 101, 500, recap, free_pcs_used=2
    )
    second_balance, duplicate_created = bot.finalize_order_once(
        "order-final-1", 101, 500, recap, free_pcs_used=2
    )

    assert (first_balance, created) == (500, True)
    assert (second_balance, duplicate_created) == (500, False)
    assert sql(isolated_database, "SELECT balance_pcs FROM member_free_registration_wallet WHERE member_id=101") == [(3,)]
    assert sql(isolated_database, "SELECT COUNT(*) FROM stage8_recap WHERE order_ref='order-final-1'") == [(1,)]
    assert sql(isolated_database, "SELECT COUNT(*) FROM wallet_debit_ledger WHERE ref='order-final-1'") == [(1,)]


def test_finalize_order_rolls_back_when_wallet_or_free_quota_is_insufficient(isolated_database):
    seed_balance(isolated_database, balance=100, free_pcs=1)
    recap = (101, "QA Member", 200, 100, 100, 1, 0, "1 sukses", 0)

    with pytest.raises(ValueError, match="Saldo tidak mencukupi"):
        bot.finalize_order_once("order-no-money", 101, 101, recap, free_pcs_used=1)
    with pytest.raises(ValueError, match="Kuota gratis"):
        bot.finalize_order_once("order-no-free", 101, 50, recap, free_pcs_used=2)

    assert sql(isolated_database, "SELECT balance FROM member_balances WHERE user_id=101") == [(100,)]
    assert sql(isolated_database, "SELECT balance_pcs FROM member_free_registration_wallet WHERE member_id=101") == [(1,)]
    assert sql(isolated_database, "SELECT COUNT(*) FROM stage8_recap") == [(0,)]


def test_topup_credit_is_atomic_and_idempotent(isolated_database):
    balance1, created1 = bot.credit_member_topup_once("topup-1", 202, 25000, "QA Member")
    balance2, created2 = bot.credit_member_topup_once("topup-1", 202, 25000, "QA Member")

    assert (balance1, created1) == (25000, True)
    assert (balance2, created2) == (25000, False)
    assert sql(isolated_database, "SELECT COUNT(*) FROM finance_income WHERE ref='topup-1'") == [(1,)]
    assert sql(isolated_database, "SELECT balance FROM member_balances WHERE user_id=202") == [(25000,)]
    with pytest.raises(ValueError, match="lebih dari nol"):
        bot.credit_member_topup_once("topup-zero", 202, 0, "QA Member")


def test_admin_balance_adjustment_blocks_negative_balance(isolated_database):
    seed_balance(isolated_database, balance=500)
    before, after = bot.adjust_member_balance_once(101, 200, 1, "uji kredit")
    assert (before, after) == (500, 700)

    with pytest.raises(ValueError, match="Saldo tidak mencukupi"):
        bot.adjust_member_balance_once(101, -701, 1, "uji debit")
    assert sql(isolated_database, "SELECT balance FROM member_balances WHERE user_id=101") == [(700,)]


def test_pending_workflow_survives_restore_from_sqlite(isolated_database):
    original = {"order_ref": "restore-1", "name": "QA Member", "queue_started_at": "2026-12-21T10:00:00+07:00"}
    bot.persist_pending("draft", 303, original)
    bot.PENDING_STAGE8_DRAFTS.clear()
    bot.restore_pending_workflows()
    assert bot.PENDING_STAGE8_DRAFTS[303] == original


def test_order_queue_tracks_from_arrival_through_completion(isolated_database):
    queued = "2026-12-21T10:00:00+07:00"
    completed = "2026-12-21T10:42:00+07:00"
    bot.save_order_queue_started("queue-1", 404, "QA Member", queued)
    bot.mark_order_queue_processing("queue-1", "2026-12-21T10:15:00+07:00")
    bot.mark_order_queue_completed("queue-1", completed)

    row = sql(
        isolated_database,
        "SELECT status,queued_at,process_started_at,recap_sent_at FROM order_queue WHERE order_ref='queue-1'"
    )[0]
    assert row == ("COMPLETED", queued, "2026-12-21T10:15:00+07:00", completed)


def test_active_promo_create_toggle_and_expiry(isolated_database):
    now = datetime.now(bot.JAKARTA_TZ)
    starts = (now - timedelta(minutes=5)).isoformat(timespec="minutes")
    ends = (now + timedelta(minutes=30)).isoformat(timespec="minutes")

    promo_id = bot.create_provider_promo("im3", 3500, 50, starts, ends, 1)
    promo = bot.get_provider_promo(promo_id)
    assert promo is not None
    assert promo["is_active"] == 1
    assert bot.provider_promo_is_current(promo)

    assert bot.toggle_provider_promo(promo_id) is False
    assert bot.provider_promo_is_current(bot.get_provider_promo(promo_id)) is False
    assert bot.toggle_provider_promo(promo_id) is True
    assert bot.provider_promo_is_current(bot.get_provider_promo(promo_id)) is True

    with pytest.raises(ValueError, match="Data promo tidak valid"):
        bot.create_provider_promo("", 3500, 50, starts, ends, 1)
    with pytest.raises(ValueError, match="Periode promo tidak valid"):
        bot.create_provider_promo("3id", 3500, 50, ends, starts, 1)


def test_init_db_migration_removes_legacy_blank_provider_rows(isolated_database):
    with sqlite3.connect(isolated_database) as conn:
        conn.execute("INSERT OR REPLACE INTO provider_prices(provider_key,mode,price) VALUES('','normal',4500)")
        conn.execute("INSERT OR REPLACE INTO provider_status(provider_key,status) VALUES('','normal')")
    bot.init_db()
    assert sql(isolated_database, "SELECT COUNT(*) FROM provider_prices WHERE provider_key=''") == [(0,)]
    assert sql(isolated_database, "SELECT COUNT(*) FROM provider_status WHERE provider_key=''") == [(0,)]


def test_main_registers_expected_group_and_admin_callback_routes():
    source = Path(bot.__file__).read_text(encoding="utf-8")
    required = [
        'CallbackQueryHandler(group_provider_select_callback',
        'CallbackQueryHandler(group_provider_add_callback',
        'CallbackQueryHandler(group_provider_done_callback',
        'CallbackQueryHandler(group_provider_cancel_callback',
        'CallbackQueryHandler(stage6_admin_callback',
        'CallbackQueryHandler(stage5_admin_callback',
        'CallbackQueryHandler(stage8_admin_callback',
        'CallbackQueryHandler(stage8_paid_callback',
        'CallbackQueryHandler(admin_emergency_callback',
    ]
    for route in required:
        assert route in source, f"Handler route missing: {route}"


def test_procfile_starts_the_bot_worker():
    procfile = Path(bot.__file__).with_name("Procfile").read_text(encoding="utf-8").strip()
    assert procfile == "worker: python bot.py"
