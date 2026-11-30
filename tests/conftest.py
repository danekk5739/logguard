from datetime import datetime, timezone
from pathlib import Path

import pytest

from app import service, simulate
from app.domain import Device, User
from app.repository import InMemoryRepository

ROOT = Path(__file__).resolve().parent.parent
KEY = b"test-key-for-journals-2026"
# «сейчас» во всех тестах фиксировано: 06.12.2026 12:00 по Калининграду (10:00 UTC)
NOW = datetime(2026, 12, 6, 12, 0)
NOW_UTC = datetime(2026, 12, 6, 10, 0, tzinfo=timezone.utc)

# то же оборудование и те же сотрудники, что заполняет db/init.sql (проверяется интеграционным тестом)
DEVICES = [
    Device("P-101", "Насос сетевой №1", "насос", "Насосная станция №1", "ОС-000201"),
    Device("P-102", "Насос сетевой №2", "насос", "Насосная станция №1", "ОС-000202"),
    Device("C-201", "Компрессор воздушный", "компрессор", "Компрессорная", "ОС-000203"),
    Device("B-301", "Котёл водогрейный №1", "котёл", "Котельная", "ОС-000204"),
    Device("PLC-01", "Контроллер насосной станции", "контроллер", "Насосная станция №1", "ОС-000205"),
    Device("VFD-11", "Частотный преобразователь насоса P-101", "преобразователь", "Насосная станция №1", "ОС-000206"),
]
USERS = [
    User("ivanov.a", "Иванов Алексей Петрович", "operator"),
    User("smirnova.e", "Смирнова Елена Викторовна", "operator"),
    User("petrov.s", "Петров Сергей Николаевич", "engineer"),
    User("volkov.d", "Волков Дмитрий Андреевич", "engineer"),
    User("orlova.m", "Орлова Марина Игоревна", "auditor"),
]


def events(count=400, seed=17):
    return simulate.generate(count, [(d.code, d.kind) for d in DEVICES], {u.login: u.role for u in USERS}, seed=seed)


def filled(count=400, seed=17):
    """Хранилище с журналами, заполненными генератором (как при первом запуске стенда)."""
    repo = InMemoryRepository(DEVICES, USERS)
    service.ingest(events(count, seed), repo, KEY, NOW)
    return repo


@pytest.fixture
def repo():
    return InMemoryRepository(DEVICES, USERS)


@pytest.fixture
def full():
    return filled()
