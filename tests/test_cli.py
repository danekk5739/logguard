"""Командная строка app.main: команды выполняются на хранилище в памяти (база подменена)."""
import logging

import pytest

from app import db, main
from app.repository import InMemoryRepository
from app.settings import Settings
from tests.conftest import DEVICES, KEY, ROOT, USERS


@pytest.fixture
def cli(monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    repo = InMemoryRepository(DEVICES, USERS)
    monkeypatch.setattr(main, "repo_for", lambda settings: repo)
    monkeypatch.setenv("JOURNAL_KEY", KEY.decode())
    monkeypatch.setenv("EXCHANGE_DIR", str(tmp_path))
    for name in ("spravochnik_oborudovaniya.csv", "sotrudniki.csv"):
        (tmp_path / name).write_bytes((ROOT / "exchange" / name).read_bytes())
    return repo, tmp_path


def test_simulate_verify_and_report(cli, capsys, caplog):
    repo, _ = cli
    main.main(["simulate", "--count", "200", "--seed", "3"])
    written = sum(len(repo.entries(d)) for d in repo.devices())
    assert 150 < written < 200 and "записано в журналы" in caplog.text
    main.main(["simulate", "--if-empty"])
    assert sum(len(repo.entries(d)) for d in repo.devices()) == written
    last = max(e["ts"] for d in repo.devices() for e in repo.entries(d))
    rejected = len(repo.rejected(1000))
    main.main(["simulate", "--count", "100", "--seed", "4"])            # продолжение после последней записи
    added = sum(len(repo.entries(d)) for d in repo.devices()) - written
    assert added > 80 and len(repo.rejected(1000)) - rejected == 100 - added
    assert min(e["ts"] for d in repo.devices() for e in repo.entries(d)[-3:]) > last[:13]
    main.main(["verify"])
    out = capsys.readouterr().out
    assert "нарушена целостность: 0" in out and "ok   P-101" in out
    main.main(["verify", "--device", "b-301", "--strict"])
    assert "журналов 1" in capsys.readouterr().out
    main.main(["report"])
    out = capsys.readouterr().out
    assert "Последняя проверка №2" in out and "Отклонено записей:" in out


def test_verify_strict_exits_with_1_on_tampering(cli, capsys):
    repo, _ = cli
    main.main(["simulate", "--count", "100"])
    repo.journals["P-102"][1]["ts"] = "2026-12-01T00:00:00"
    with pytest.raises(SystemExit) as exc:
        main.main(["verify", "--strict"])
    assert exc.value.code == 1 and "FAIL P-102" in capsys.readouterr().out


def test_export_and_verify_file(cli, capsys):
    repo, tmp = cli
    main.main(["simulate", "--count", "100"])
    main.main(["export-journal", "c-201"])
    path = tmp / "journals" / "C-201.jsonl"
    assert path.exists() and (tmp / "journals" / "C-201.sha256").read_text().endswith("  C-201.jsonl\n")
    main.main(["verify-file", str(path), "--device", "C-201"])
    assert "журнал цел" in capsys.readouterr().out
    path.write_text(path.read_text().replace('"seq": 1,', '"seq": 5,'))
    with pytest.raises(SystemExit):
        main.main(["verify-file", str(path), "--device", "C-201"])
    assert "пропущены записи 1-4" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="нет в справочнике"):
        main.main(["export-journal", "NOPE"])


def test_import_and_export_1c(cli, caplog):
    repo, tmp = cli
    main.main(["import1c"])
    assert "добавлено 1, обновлено 6, отклонено 2" in caplog.text
    assert "добавлено 2, обновлено 5, отклонено 1" in caplog.text
    assert "строка 8: код устройства «TMP 1»" in caplog.text
    main.main(["verify"])
    main.main(["export1c"])
    text = (tmp / "rezultaty_proverki.csv").read_bytes().decode("utf-8-sig")
    assert text.count("\r\n") == 8 and "B-302;Котёл водогрейный №2 (новый)" in text and "Нет записей" in text
    (tmp / "sotrudniki.csv").unlink()
    main.main(["import1c"])
    assert "файла" in caplog.text and "пропущено" in caplog.text


def test_init_calls_schema(monkeypatch):
    called = []
    monkeypatch.setattr(db, "init_schema", lambda settings: called.append(settings.db_name))
    main.main(["init"])
    assert called == ["logguard"]


def test_settings_from_env_and_key():
    s = Settings.from_env({"DB_HOST": "db", "DB_PORT": "1500", "JOURNAL_KEY": "x" * 16, "SKEW_MINUTES": "2"})
    assert (s.db_host, s.db_port, s.skew_minutes, s.key()) == ("db", 1500, 2, b"x" * 16)
    with pytest.raises(RuntimeError, match="JOURNAL_KEY"):
        Settings.from_env({"JOURNAL_KEY": "short"}).key()
    assert Settings.from_env({}).db_name == "logguard"


def test_sql_script_is_split_by_go():
    assert db.batches("SELECT 1;\nGO\n  go  \nSELECT 2;\nGO") == ["SELECT 1;\n", "\nSELECT 2;\n"]
    assert len(db.batches((ROOT / "db" / "init.sql").read_text(encoding="utf-8"))) > 15
