"""Ядро: подробная проверка журнала (audit), ключи устройств, контрольные точки."""
import copy
from datetime import datetime, timedelta

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.journal import (GENESIS, Journal, Problem, audit, device_key, dumps, entry_hash, loads, seal,
                         verify)

KEY = device_key(b"master-key-0123456789", "P-101")
USERS = {"op": "operator", "eng": "engineer", "aud": "auditor"}
NOW = datetime(2026, 12, 6, 12, 0)


def make(n=5):
    j = Journal(KEY, users=USERS)
    for i in range(n):
        j.append("op" if i % 2 else "eng", "event", {"n": i}, f"2026-12-01T08:{i:02d}:00")
    return j.entries


def kinds(problems):
    return [p.kind for p in problems]


def test_device_keys_differ_and_do_not_depend_on_type():
    assert device_key("m", "P-101") == device_key(b"m", "P-101")
    assert device_key(b"m", "P-101") != device_key(b"m", "P-102")
    assert len(device_key(b"m", "P-101")) == 32


def test_chain_of_another_device_does_not_verify():
    """Целый журнал P-101 не выдать за журнал P-102: у устройств разные ключи."""
    assert verify(make(), KEY) == []
    assert verify(make(), device_key(b"master-key-0123456789", "P-102"))


def test_first_entry_links_to_genesis_and_hashes_chain():
    e = make(3)
    assert e[0]["prev"] == GENESIS
    assert [x["prev"] for x in e[1:]] == [x["hash"] for x in e[:-1]]
    assert e[2]["hash"] == entry_hash(KEY, e[1]["hash"], 2, e[2]["ts"], e[2]["actor"], "event", {"n": 2})


def test_append_returns_entry_and_continues_existing_chain():
    e = make(3)
    j = Journal(KEY, users=USERS, entries=e)
    entry = j.append("op", "alarm", {"code": 7}, "2026-12-01T09:00:00")
    assert entry["seq"] == 3 and entry["prev"] == e[-1]["hash"]
    assert verify(j.entries, KEY) == []


def test_equal_time_is_allowed():
    j = Journal(KEY, users=USERS)
    j.append("op", "event", {}, "2026-12-01T08:00:00")
    j.append("op", "event", {}, "2026-12-01T08:00:00")
    assert verify(j.entries, KEY) == []


def test_kinds_of_tampering():
    e = copy.deepcopy(make())
    e[2]["data"]["n"] = 99
    assert kinds(audit(e, KEY)) == ["hash"]
    e = make()
    del e[2]
    assert set(kinds(audit(e, KEY))) == {"seq", "chain"}
    e = make()
    e[1], e[2] = e[2], e[1]
    assert "chain" in kinds(audit(e, KEY)) and "time" in kinds(audit(e, KEY))


def test_inserted_entry_with_guessed_hash_is_found():
    e = make()
    fake = dict(e[1], data={"n": "вставка"})
    e.insert(2, fake)
    problems = audit(e, KEY)
    assert {"seq", "hash"} <= set(kinds(problems))
    assert problems[0].message == "нарушена нумерация: запись 1 после 1 (повтор или перестановка)"


def test_deleted_entries_are_reported_once_at_the_gap():
    """Удаление записи - одно сообщение о разрыве нумерации, а не по сообщению на каждую следующую запись."""
    e = make(8)
    del e[2]
    assert [(p.index, p.kind, p.message) for p in audit(e, KEY)] == [
        (2, "seq", "нарушена нумерация: пропущена запись 2"), (3, "chain", "обрыв цепочки")]
    e = make(8)
    del e[2:4]
    assert audit(e, KEY)[0].message == "нарушена нумерация: пропущены записи 2-3"


def test_checkpoint_survives_deletion_in_the_middle():
    e = make(6)
    cp = checkpoint(e, 5)
    del e[1]
    assert "checkpoint" not in kinds(audit(e, KEY, checkpoint=cp, device_code="P-101"))
    cp = checkpoint(make(6), 3)
    e = make(6)
    del e[3]
    last = audit(e, KEY, checkpoint=cp, device_code="P-101")[-1]
    assert last.message == "нет записи 3, подписанной контрольной точкой"


def test_only_tampered_entry_has_wrong_checksum():
    """Изменённая запись - «контрольная сумма»; следующие записи целы, цепочка рвётся только если
    подделыватель пересчитал хэш (без ключа он этого не может)."""
    e = copy.deepcopy(make(6))
    e[3]["ts"] = "2026-12-01T08:03:30"
    assert [(p.index, p.kind) for p in audit(e, KEY)] == [(3, "hash")]


def test_future_timestamp_found_relative_to_check_time():
    j = Journal(KEY, users=USERS)
    j.append("op", "event", {}, "2026-12-06T12:05:00")       # ровно на границе допуска 5 минут
    j.append("op", "event", {}, "2026-12-06T12:05:01")       # секундой позже
    problems = audit(j.entries, KEY, now=NOW)
    assert [(p.index, p.kind) for p in problems] == [(1, "time")]
    assert "из будущего" in problems[0].message
    assert audit(j.entries, KEY, now=NOW, skew=timedelta(minutes=10)) == []


def test_bad_timestamp_format_is_reported_once():
    e = copy.deepcopy(make(2))
    e[1]["ts"] = "01.12.2026 08:01"
    msgs = [p.message for p in audit(e, KEY)]
    assert "неверная метка времени" in msgs


def test_rights_are_checked_against_current_roles():
    e = make(4)
    assert audit(e, KEY, users=USERS) == []
    problems = audit(e, KEY, users={"op": "operator", "eng": "auditor"})
    assert {p.index for p in problems} == {0, 2} and set(kinds(problems)) == {"rights"}
    problems = audit(e, KEY, users={"eng": "engineer"})
    assert [p.message for p in problems][0] == "автор op не зарегистрирован"


def test_custom_roles():
    j = Journal(KEY, roles={"tech": {"config"}}, users={"t": "tech"})
    j.append("t", "config", {"v": 1}, "2026-12-01T08:00:00")
    assert audit(j.entries, KEY, users={"t": "tech"}, roles={"tech": {"config"}}) == []
    assert kinds(audit(j.entries, KEY, users={"t": "tech"})) == ["rights"]


def test_entry_with_missing_fields_is_format_problem():
    e = make(3)
    del e[1]["actor"]
    problems = audit(e, KEY)
    assert problems == [Problem(1, "format", "запись повреждена: нет полей actor")]


def checkpoint(entries, seq):
    return {"seq": seq, "hash": entries[seq]["hash"], "mac": seal(KEY, "P-101", seq, entries[seq]["hash"])}


def test_checkpoint_detects_removed_tail():
    """Удаление последних записей цепочка не замечает - замечает контрольная точка."""
    e = make(6)
    cp = checkpoint(e, 5)
    assert audit(e, KEY, checkpoint=cp, device_code="P-101") == []
    short = e[:4]
    assert verify(short, KEY) == []
    problems = audit(short, KEY, checkpoint=cp, device_code="P-101")
    assert problems == [Problem(4, "checkpoint", "журнал короче контрольной точки: нет записей с 4 по 5")]


def test_checkpoint_detects_rewritten_journal_and_forged_seal():
    e = make(6)
    cp = checkpoint(e, 3)
    rebuilt = Journal(KEY, users=USERS)
    for x in e[:3]:
        rebuilt.append(x["actor"], x["action"], x["data"], x["ts"])
    rebuilt.append("op", "event", {"n": "другое"}, "2026-12-01T08:03:00")
    problems = audit(rebuilt.entries, KEY, checkpoint=cp, device_code="P-101")
    assert kinds(problems) == ["checkpoint"] and "не совпадает" in problems[0].message
    forged = dict(cp, seq=1, hash=e[1]["hash"])
    assert "подделана" in audit(e, KEY, checkpoint=forged, device_code="P-101")[0].message


def test_dumps_and_loads_keep_only_journal_fields():
    e = [dict(x, extra="служебное") for x in make(3)]
    text = dumps(e)
    assert "служебное" not in text and verify(loads(text), KEY) == []


@settings(max_examples=60, deadline=None)
@given(st.lists(st.dictionaries(st.text(min_size=1, max_size=8), st.integers() | st.text(max_size=10),
                                max_size=3), min_size=1, max_size=6))
def test_any_journal_roundtrips_through_text(datas):
    j = Journal(KEY, users=USERS)
    for i, d in enumerate(datas):
        j.append("eng", "config", d, f"2026-12-01T08:00:{i:02d}")
    assert verify(loads(j.dumps()), KEY) == []


@settings(max_examples=60, deadline=None)
@given(st.integers(min_value=0, max_value=4), st.sampled_from(["ts", "actor", "action", "data", "seq"]))
def test_any_single_field_change_is_detected(index, fld):
    e = copy.deepcopy(make())
    e[index][fld] = {"ts": "2026-12-01T08:59:59", "actor": "aud", "action": "alarm", "data": {"x": 1},
                     "seq": 99}[fld]
    assert verify(e, KEY)


def test_verify_keeps_teacher_format():
    e = copy.deepcopy(make())
    e[1]["data"]["n"] = 5
    assert verify(e, KEY) == [(1, "контрольная сумма не совпала: запись изменена")]


@pytest.mark.parametrize("bad_key", [b"", b"x", device_key(b"other", "P-101")], ids=["empty", "short", "other-device"])
def test_wrong_keys(bad_key):
    assert verify(make(), bad_key)
