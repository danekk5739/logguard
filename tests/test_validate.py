"""Правила проверки входных данных: корректный, некорректный и граничный случай для каждого правила."""
from datetime import datetime

import pytest

from app import validate
from app.domain import Event, User

NOW = datetime(2026, 12, 6, 12, 0)


def ev(**kw):
    raw = {"device": "P-101", "actor": "ivanov.a", "action": "event", "data": {"param": "pressure", "value": 4.2},
           "ts": "2026-12-06T11:59:00"}
    raw.update(kw)
    return raw


def test_correct_event():
    event, errors = validate.check_event(ev(device=" p-101 ", actor="Ivanov.A", action="EVENT"), NOW)
    assert errors == [] and event == Event("P-101", "ivanov.a", "event", {"param": "pressure", "value": 4.2},
                                           "2026-12-06T11:59:00")


@pytest.mark.parametrize("code, ok", [
    ("PL", True),                 # минимум - 2 символа
    ("P", False),
    ("A" * 20, True),             # максимум - 20 символов
    ("A" * 21, False),
    ("1-AB", False),              # с цифры нельзя
    ("P_101", False),
    ("Р-101", False),             # кириллическая Р
    ("", False),
])
def test_device_code_bounds(code, ok):
    assert (validate.check_code(code)[1] == []) == ok


@pytest.mark.parametrize("login, ok", [("ab", True), ("a", False), ("a" * 32, True), ("a" * 33, False),
                                       ("1ab", False), ("ivanov a", False), ("иванов", False), (None, False)])
def test_login_bounds(login, ok):
    assert (validate.check_login(login)[1] == []) == ok


@pytest.mark.parametrize("ts, ok", [
    ("2026-12-06T12:05:00", True),        # ровно на границе допуска «вперёд»
    ("2026-12-06T12:05:01", False),       # на секунду позже
    ("2026-12-06T11:00:00", True),
    ("2026-02-30T10:00:00", False),       # такой даты нет
    ("2026-12-06 11:00:00", False),       # пробел вместо T
    ("2026-12-06T11:00", False),          # без секунд
    ("06.12.2026 11:00", False),
    ("", False),
])
def test_timestamp(ts, ok):
    assert (validate.check_ts(ts, NOW)[1] == []) == ok


def test_timestamp_without_now_is_not_checked_for_future():
    assert validate.check_ts("2099-01-01T00:00:00")[1] == []


@pytest.mark.parametrize("data, ok", [
    ({"v": 1}, True), ('{"v": 1}', True), ("", True), (None, True),
    ("value=4.2", False), ([1, 2], False), ('"строка"', False),
    ({"t": "x" * (validate.MAX_DATA - 10)}, True),
    ({"t": "x" * validate.MAX_DATA}, False),
])
def test_data(data, ok):
    assert (validate.check_data(data)[1] == []) == ok


def test_data_size_exact_boundary():
    import json
    base = len(json.dumps({"t": ""}, ensure_ascii=False))
    assert validate.check_data({"t": "x" * (validate.MAX_DATA - base)})[1] == []
    assert validate.check_data({"t": "x" * (validate.MAX_DATA - base + 1)})[1] != []


def test_all_errors_are_collected():
    event, errors = validate.check_event(ev(device="?", actor="", action="reboot", ts="вчера", data="x"), NOW)
    assert event is None and len(errors) == 5


@pytest.mark.parametrize("raw", [None, [], "строка"])
def test_event_must_be_object(raw):
    assert validate.check_event(raw)[0] is None


def device_row(**kw):
    row = {"Код": "B-302", "Наименование": "Котёл водогрейный №2", "Тип": "котёл", "Участок": "Котельная",
           "ИнвентарныйНомер": "ОС-000207"}
    row.update(kw)
    return row


def test_device_row():
    device, errors = validate.check_device_row(device_row(Код="b-302"))
    assert errors == [] and device.code == "B-302" and device.inventory == "ОС-000207"
    assert validate.check_device_row(device_row(ИнвентарныйНомер=""))[1] == []


@pytest.mark.parametrize("field, value", [("Код", "TMP 1"), ("Наименование", " "), ("Тип", ""),
                                          ("ИнвентарныйНомер", "000207"), ("ИнвентарныйНомер", "ОС-00207")])
def test_device_row_errors(field, value):
    assert validate.check_device_row(device_row(**{field: value}))[0] is None


def user_row(**kw):
    row = {"Логин": "kozlov.i", "ФИО": "Козлов Иван Сергеевич", "Роль": "оператор", "Активен": "Да"}
    row.update(kw)
    return row


@pytest.mark.parametrize("role, expected", [("оператор", "operator"), ("Инженер", "engineer"),
                                            ("АУДИТОР", "auditor")])
def test_user_roles_from_1c(role, expected):
    assert validate.check_user_row(user_row(Роль=role))[0].role == expected


@pytest.mark.parametrize("active, expected", [("Да", True), ("", True), ("Нет", False), ("нет", False)])
def test_user_active_flag(active, expected):
    assert validate.check_user_row(user_row(Активен=active))[0].active is expected


@pytest.mark.parametrize("field, value", [("Роль", "стажёр"), ("Роль", ""), ("Логин", "Козлов"), ("ФИО", ""),
                                          ("Активен", "может быть")])
def test_user_row_errors(field, value):
    user, errors = validate.check_user_row(user_row(**{field: value}))
    assert user is None and errors


def test_user_row_result():
    assert validate.check_user_row(user_row())[0] == User("kozlov.i", "Козлов Иван Сергеевич", "operator", True)
