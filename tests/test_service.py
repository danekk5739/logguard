"""Сценарии на хранилище в памяти: запись, отказы, проверка целостности, контрольные точки, 1С."""
import hashlib

from app import exchange, journal, service
from app.domain import Device, User
from tests.conftest import KEY, NOW, events


def write(repo, **kw):
    raw = {"device": "P-101", "actor": "ivanov.a", "action": "event", "data": {"value": 4.2},
           "ts": "2026-12-06T08:00:00"}
    raw.update(kw)
    return service.write_event(raw, repo, KEY, NOW, source="test")


def test_write_creates_signed_chain(repo):
    first = write(repo)
    second = write(repo, actor="petrov.s", action="config", data={"setpoint": 5}, ts="2026-12-06T08:01:00")
    assert (first.status, second.status) == (201, 201)
    assert second.entry["seq"] == 1 and second.entry["prev"] == first.entry["hash"]
    assert journal.verify(repo.entries("P-101"), journal.device_key(KEY, "P-101")) == []


def test_each_device_has_its_own_chain(repo):
    write(repo)
    other = write(repo, device="P-102")
    assert other.entry["seq"] == 0 and other.entry["prev"] == journal.GENESIS


def test_refusals_have_status_category_and_are_saved(repo):
    write(repo)
    cases = [
        (dict(ts="2026-12-06 08:00"), 422, "format"),
        (dict(device="P-999"), 404, "device"),
        (dict(actor="guest"), 403, "user"),
        (dict(actor="ivanov.a", action="config"), 403, "rights"),
        (dict(actor="orlova.m"), 403, "rights"),                 # аудитор только читает
        (dict(ts="2026-12-06T07:59:59"), 409, "time"),           # раньше предыдущей записи на секунду
        (dict(ts="2026-12-06T12:06:00"), 422, "format"),         # из будущего
    ]
    for kw, status, category in cases:
        result = write(repo, **kw)
        assert (result.status, result.category) == (status, category), kw
    rejected = repo.rejected()
    assert [r["category"] for r in reversed(rejected)] == [c for _, _, c in cases]
    assert rejected[1]["reason"].startswith("время записи раньше предыдущей")
    assert len(repo.entries("P-101")) == 1


def test_revoked_user_cannot_write_but_old_entries_stay_valid(repo):
    write(repo, actor="volkov.d", action="config", data={"max_temp": 90})
    repo.set_user_active("volkov.d", False)
    result = write(repo, actor="volkov.d", ts="2026-12-06T09:00:00")
    assert result.status == 403 and "отключён" in result.errors[0]
    _, checks = service.verify_all(repo, KEY, NOW)
    assert all(c.verdict != "broken" for c in checks)


def test_ingest_generated_stream(repo):
    stats = service.ingest(events(), repo, KEY, NOW)
    assert sum(stats.values()) == 400
    assert stats["принято"] == sum(len(repo.entries(d)) for d in repo.devices())
    assert {"rights", "user", "time", "format", "device"} <= set(stats)
    assert len(repo.rejected(1000)) == 400 - stats["принято"]


def test_verify_all_clean_journals_get_checkpoints(full):
    ver_id, checks = service.verify_all(full, KEY, NOW)
    assert ver_id == 1 and [c.verdict for c in checks] == ["ok"] * 6
    for c in checks:
        cp = full.checkpoint(c.code)
        assert (cp["seq"], cp["hash"]) == (c.head_seq, c.head_hash)
    assert full.verifications()[0]["problems"] == 0


def tamper(repo):
    """Как это сделал бы злоумышленник с доступом к базе: правка, удаление, сдвиг времени, обрезка хвоста."""
    j = repo.journals
    j["P-101"][5]["data"] = dict(j["P-101"][5]["data"], value=1.0)
    del j["PLC-01"][3]
    j["C-201"][4]["ts"] = j["C-201"][3]["ts"][:11] + "00:00:00"
    del j["VFD-11"][-2:]


def test_tampering_is_found_and_located(full):
    service.verify_all(full, KEY, NOW)
    tamper(full)
    ver_id, checks = service.verify_all(full, KEY, NOW)
    by = {c.code: c for c in checks}
    assert {c.code for c in checks if c.verdict == "broken"} == {"P-101", "PLC-01", "C-201", "VFD-11"}
    assert [(p.index, p.kind) for p in by["P-101"].problems] == [(5, "hash")]
    assert by["PLC-01"].problems[0].index == 3 and {"seq", "chain"} <= {p.kind for p in by["PLC-01"].problems}
    assert {"hash", "time"} == {p.kind for p in by["C-201"].problems}
    assert [p.kind for p in by["VFD-11"].problems] == ["checkpoint"]
    # нарушенные журналы новую контрольную точку не получают
    assert full.checkpoint("P-101")["verification_id"] == 1 and full.checkpoint("P-102")["verification_id"] == 2
    v = full.verification(ver_id)
    assert v["broken"] == 4 and len(v["problems_list"]) == v["problems"]


def test_verify_selected_devices(full):
    _, checks = service.verify_all(full, KEY, NOW, codes={"B-301"})
    assert [c.code for c in checks] == ["B-301"]


def test_empty_journal_verdict(repo):
    _, checks = service.verify_all(repo, KEY, NOW)
    assert {c.verdict for c in checks} == {"empty"} and repo.checkpoint("P-101") is None


def test_rights_changed_after_the_fact_are_reported(full):
    """Если роль инженера урезать, его прежние изменения настроек проверка покажет как нарушение прав."""
    full._roles["engineer"] = {"event", "alarm"}
    _, checks = service.verify_all(full, KEY, NOW)
    assert any(p.kind == "rights" for c in checks for p in c.problems)


def test_export_journal_and_verify_file(full):
    text, digest = service.export_journal("B-301", full)
    assert digest == hashlib.sha256(text.encode()).hexdigest() and text.endswith("\n")
    count, problems = service.verify_file(text, "b-301", KEY)
    assert count == len(full.entries("B-301")) and problems == []
    assert service.verify_file(text, "P-101", KEY)[1]                  # чужой журнал
    lines = text.split("\n")
    lines[2] = lines[2].replace('"value": ', '"value": 1')
    assert service.verify_file("\n".join(lines), "B-301", KEY)[1][0].kind == "hash"


def test_verify_file_rejects_garbage():
    assert service.verify_file("не журнал", "P-101", KEY)[1][0].kind == "format"
    assert service.verify_file("[1, 2]\n", "P-101", KEY)[1][0].kind == "format"
    assert service.verify_file("{}", "плохой код", KEY)[1][0].kind == "format"


def test_import_devices_and_users_from_1c(repo):
    rows = exchange.read_devices("﻿Код;Наименование;Тип;Участок;ИнвентарныйНомер\r\n"
                                 "P-101;Насос сетевой №1 (основной);насос;Насосная станция №1;ОС-000201\r\n"
                                 "B-302;Котёл водогрейный №2;котёл;Котельная;ОС-000207\r\n"
                                 "VFD-12;Преобразователь;;;\r\n")
    assert service.import_devices(rows, repo) == (1, 1, [(4, "не указан тип оборудования")])
    assert repo.devices()["P-101"].name == "Насос сетевой №1 (основной)"
    users = exchange.read_users("Логин;ФИО;Роль;Активен\nkozlov.i;Козлов Иван;оператор;Да\n"
                                "volkov.d;Волков Дмитрий Андреевич;инженер;Нет\nzaitseva.o;Зайцева О.;стажёр;Да\n")
    added, updated, rejected = service.import_users(users, repo)
    assert (added, updated, len(rejected)) == (1, 1, 1)
    assert repo.users()["volkov.d"] == User("volkov.d", "Волков Дмитрий Андреевич", "engineer", False)
    assert [r["source"] for r in repo.rejected()] == ["1С", "1С"]


def test_new_device_from_1c_can_be_written_to(repo):
    repo.upsert_device(Device("B-302", "Котёл №2", "котёл"))
    assert write(repo, device="B-302").status == 201
