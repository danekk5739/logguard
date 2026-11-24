"""Тесты заготовки руководителя t17_journal - без изменений, кроме пути импорта."""
import copy

import pytest

from app.journal import AccessDenied, Journal, loads, verify

KEY = b"k"
USERS = {"op": "operator", "eng": "engineer", "aud": "auditor"}


def make():
    j = Journal(KEY, users=USERS)
    j.append("op", "event", {"n": 1}, "2026-10-24T08:00:00")
    j.append("eng", "config", {"n": 2}, "2026-10-24T08:01:00")
    j.append("op", "alarm", {"n": 3}, "2026-10-24T08:02:00")
    return j


def test_intact_journal_verifies():
    assert verify(make().entries, KEY) == []


def test_roundtrip_through_text():
    j = make()
    assert verify(loads(j.dumps()), KEY) == []


def test_modified_data_detected():
    e = copy.deepcopy(make().entries)
    e[1]["data"]["n"] = 999
    assert any("изменена" in p for _, p in verify(e, KEY))


def test_deleted_entry_detected():
    e = make().entries
    del e[1]
    assert verify(e, KEY)


def test_wrong_key_detected():
    assert verify(make().entries, b"other")


def test_recomputing_hash_without_key_fails():
    import hashlib
    e = copy.deepcopy(make().entries)
    e[0]["data"] = {"n": 5}
    e[0]["hash"] = hashlib.sha256(b"guess").hexdigest()
    assert verify(e, KEY)


def test_permissions():
    j = Journal(KEY, users=USERS)
    with pytest.raises(AccessDenied):
        j.append("op", "config", {}, "2026-10-24T08:00:00")
    with pytest.raises(AccessDenied):
        j.append("aud", "event", {}, "2026-10-24T08:00:00")
    with pytest.raises(AccessDenied):
        j.append("ghost", "event", {}, "2026-10-24T08:00:00")


def test_time_going_backwards_refused_and_detected():
    j = make()
    with pytest.raises(ValueError):
        j.append("op", "event", {}, "2026-10-24T07:00:00")
    e = copy.deepcopy(j.entries)
    e[2]["ts"] = "2026-10-24T07:00:00"
    assert verify(e, KEY)
