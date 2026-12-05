"""Интеграционные тесты на настоящем SQL Server (база logguard_test).

Запускаются, если задан DB_HOST: docker compose --profile test run --rm --build test.
Без базы пропускаются, поэтому обычный pytest проходит у любого.
"""
import os
from dataclasses import replace
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app import db, exchange, reports, service
from app.repository import MssqlRepository
from app.settings import Settings
from tests.conftest import DEVICES, KEY, NOW, NOW_UTC, ROOT, USERS, events

pytestmark = pytest.mark.skipif(not os.environ.get("DB_HOST"), reason="нет базы: задайте DB_HOST")

SETTINGS = replace(Settings.from_env(), db_name="logguard_test")
TABLES = ("journal_checkpoint", "verification_problem", "verification_device", "verification", "rejected_entry",
          "journal_entry", "app_user", "device")
TAMPER = Path(ROOT / "db" / "tamper_demo.sql")


def reset(conn):
    """Чистая база с исходными справочниками: таблицы очищаются, init.sql заполняет их заново."""
    cur = conn.cursor()
    cur.execute("DISABLE TRIGGER dbo.tr_journal_append_only ON dbo.journal_entry")
    for table in TABLES:
        cur.execute(f"DELETE FROM dbo.{table}")
    cur.execute("ENABLE TRIGGER dbo.tr_journal_append_only ON dbo.journal_entry")
    db.init_schema(SETTINGS)


@pytest.fixture(scope="module", autouse=True)
def schema():
    db.init_schema(SETTINGS)
    db.init_schema(SETTINGS)          # второй прогон: скрипт идемпотентный
    yield


@pytest.fixture
def repo():
    conn = db.connect(SETTINGS)
    reset(conn)
    yield MssqlRepository(conn)
    conn.close()


def fill(repo, count=400):
    return service.ingest(events(count), repo, KEY, NOW)


def test_schema_is_idempotent(repo):
    counts = repo.query("SELECT (SELECT COUNT(*) FROM dbo.device) AS devices, "
                        "(SELECT COUNT(*) FROM dbo.role) AS roles, (SELECT COUNT(*) FROM dbo.role_action) AS rights, "
                        "(SELECT COUNT(*) FROM dbo.app_user) AS users")
    assert counts[0] == {"devices": 6, "roles": 3, "rights": 5, "users": 5}


def test_reference_data_equals_test_data(repo):
    """Справочники из db/init.sql совпадают с теми, на которых идут тесты без базы."""
    assert repo.devices() == {d.code: d for d in DEVICES}
    assert repo.users() == {u.login: u for u in USERS}
    assert repo.roles() == {"operator": {"event", "alarm"}, "engineer": {"event", "alarm", "config"}, "auditor": set()}


def test_ingest_in_database_matches_memory(repo, full):
    stats = fill(repo)
    for code in repo.devices():
        assert repo.entries(code) == full.entries(code), code
    assert len(repo.rejected(1000)) == 400 - stats["принято"]
    assert {r["category"] for r in repo.rejected(1000)} == {"format", "device", "user", "rights", "time"}


def test_journal_is_append_only(repo):
    import pymssql

    fill(repo, 30)
    for sql in ("UPDATE dbo.journal_entry SET actor = N'x'", "DELETE FROM dbo.journal_entry"):
        with pytest.raises(pymssql.Error, match="51017"):
            repo.conn.cursor().execute(sql)
    assert repo.query("SELECT COUNT(*) AS n FROM dbo.journal_entry")[0]["n"] > 0


def test_constraints_protect_data(repo):
    import pymssql

    fill(repo, 30)
    for sql in ("INSERT INTO dbo.journal_entry (device_id, seq, ts, actor, action, data, prev_hash, hash) "
                "SELECT TOP 1 device_id, seq, ts, actor, action, data, prev_hash, hash FROM dbo.journal_entry",
                "INSERT INTO dbo.journal_entry (device_id, seq, ts, actor, action, data, prev_hash, hash) "
                "SELECT id, 999, N'x', N'x', N'event', N'не json', N'0', N'0' FROM dbo.device WHERE code = N'P-101'",
                "INSERT INTO dbo.role_action (role_code, action) VALUES (N'auditor', N'delete')",
                "INSERT INTO dbo.app_user (login, full_name, role_code) VALUES (N'x', N'x', N'admin')"):
        with pytest.raises(pymssql.IntegrityError):
            repo.conn.cursor().execute(sql)
    with pytest.raises(ValueError, match="уже есть"):
        repo.append("P-101", repo.entries("P-101")[0])


def test_verification_is_saved_with_checkpoints(repo):
    fill(repo)
    ver_id, checks = service.verify_all(repo, KEY, NOW, clock=lambda: NOW_UTC)
    v = repo.verification(ver_id)
    assert (v["devices"], v["broken"], v["problems"]) == (6, 0, 0)
    assert v["entries"] == sum(c.entries for c in checks)
    p101 = next(c for c in checks if c.code == "P-101")
    cp = repo.checkpoint("P-101")
    assert (cp["seq"], cp["hash"], cp["verification_id"]) == (p101.head_seq, p101.head_hash, ver_id)


def run_tamper_script(repo):
    cur = repo.conn.cursor()
    for batch in db.batches(TAMPER.read_text(encoding="utf-8")):
        cur.execute(batch)


def test_tamper_demo_script_is_found(repo):
    """Скрипт db/tamper_demo.sql (администратор отключил триггер и правит базу) - проверка находит всё."""
    fill(repo)
    service.verify_all(repo, KEY, NOW)
    run_tamper_script(repo)
    ver_id, checks = service.verify_all(repo, KEY, NOW)
    by = {c.code: c for c in checks}
    assert {c.code for c in checks if c.verdict == "broken"} == {"P-101", "PLC-01", "C-201", "VFD-11"}
    assert [(p.index, p.kind) for p in by["P-101"].problems] == [(5, "hash")]
    assert by["PLC-01"].problems[0].index == 3
    assert {p.kind for p in by["C-201"].problems} == {"hash", "time"}
    assert [p.kind for p in by["VFD-11"].problems] == ["checkpoint"]
    rows = {r["code"]: r for r in repo.summary()}
    assert rows["P-101"]["verdict"] == "broken" and rows["P-102"]["verdict"] == "ok"
    assert len(repo.verification(ver_id)["problems_list"]) == sum(len(c.problems) for c in checks)


def test_import_from_1c_twice_gives_no_duplicates(repo):
    devices = exchange.read_devices((ROOT / "exchange" / exchange.DEVICES_FILE).read_text(encoding="utf-8-sig"))
    users = exchange.read_users((ROOT / "exchange" / exchange.USERS_FILE).read_text(encoding="utf-8-sig"))
    assert service.import_devices(devices, repo)[:2] == (1, 6)
    assert service.import_users(users, repo)[:2] == (2, 5)
    assert service.import_devices(devices, repo)[:2] == (0, 7)
    added, updated, rejected = service.import_users(users, repo)
    assert (added, updated, [n for n, _ in rejected]) == (0, 7, [9])
    assert len(repo.devices()) == 7 and len(repo.users()) == 7
    assert repo.users()["volkov.d"].active is False


def test_results_for_1c(repo):
    fill(repo)
    service.import_devices(exchange.read_devices((ROOT / "exchange" / exchange.DEVICES_FILE)
                                                 .read_text(encoding="utf-8-sig")), repo)
    service.verify_all(repo, KEY, NOW, clock=lambda: NOW_UTC)
    rows = {r["Код"]: r for r in reports.results_for_1c(repo, ZoneInfo("Europe/Kaliningrad"))}
    assert rows["B-302"]["Итог"] == "Нет записей" and rows["B-302"]["Записей"] == 0
    assert rows["P-101"]["Итог"] == "Журнал цел" and rows["P-101"]["Дата"] == "06.12.2026"
    assert len(rows["P-101"]["Отпечаток"]) == 16


def test_activity_report_and_sql_queries(repo):
    fill(repo)
    rows = {r["code"]: r for r in repo.activity("2026-12-01", "2026-12-31")}
    assert sum(r["total"] for r in rows.values()) == sum(len(repo.entries(c)) for c in rows)
    assert all(r["event"] + r["alarm"] + r["config"] == r["total"] for r in rows.values())
    assert sum(r["total"] for r in repo.activity("2027-01-01", "2027-01-31")) == 0
    cur = repo.conn.cursor()
    for batch in (ROOT / "db" / "queries.sql").read_text(encoding="utf-8").split(";\n\n"):
        if "SELECT" in batch:
            cur.execute(batch)
            cur.fetchall()


def test_web_pages_render(repo):
    from fastapi.testclient import TestClient

    from app.api import create_app

    fill(repo, 120)
    c = TestClient(create_app(lambda: MssqlRepository(db.connect(SETTINGS)), KEY, now=lambda: NOW_UTC))
    r = c.post("/verify", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/verifications/")
    for path in ("/", "/journal/P-101", "/verify", r.headers["location"], "/verify-file", "/access", "/report",
                 "/report?date_from=2026-12-01&date_to=2026-12-02", "/rejected", "/rejected?category=time"):
        assert c.get(path).status_code == 200, path
    r = c.post("/api/journal/B-301", json={"actor": "petrov.s", "action": "config", "data": {"max_temp": 95}})
    assert r.status_code == 201
    assert c.post("/api/verify", json={"devices": ["B-301"]}).json()["broken"] == 0
