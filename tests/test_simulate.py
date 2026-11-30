"""Генератор событий: повторяемость, доля сбоев, порядок времени."""
from collections import Counter

from app import validate
from tests.conftest import NOW, events


def test_same_seed_same_stream():
    assert events(200, 5) == events(200, 5)
    assert events(200, 5) != events(200, 6)


def test_mostly_valid_with_some_faults():
    stream = events(1000, 17)
    bad = sum(bool(validate.check_event(e, NOW)[1]) for e in stream)
    assert 10 <= bad <= 60
    assert Counter(e["action"] for e in stream)["event"] > 500
    assert sum(e["device"] == "P-999" for e in stream) > 0


def test_time_mostly_moves_forward():
    stream = [e for e in events(500, 3) if not validate.check_event(e, NOW)[1]]
    back = sum(a["ts"] > b["ts"] for a, b in zip(stream, stream[1:]))
    assert 0 < back < 30
    assert stream[0]["ts"].startswith("2026-12-01T08:")
