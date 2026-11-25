"""Правила проверки входных данных - чистые функции: данные на входе, список ошибок на выходе.

Проверяется формат: код устройства, логин, действие, метка времени, данные записи, строки файлов 1С.
Права доступа и порядок времени внутри журнала проверяет ядро (journal.Journal.append).
"""
import json
import re
from datetime import datetime, timedelta

from .domain import ACTIONS, ROLES_FROM_1C, Device, Event, User

CODE_RE = re.compile(r"^[A-Z][A-Z0-9-]{1,19}$")
LOGIN_RE = re.compile(r"^[a-z][a-z0-9_.]{1,31}$")
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
INVENTORY_RE = re.compile(r"^[A-ZА-ЯЁ]{2,3}-\d{6}$")
MAX_DATA = 2000          # символов JSON в одной записи


def _text(value):
    return "" if value is None else str(value).strip()


def check_code(value):
    code = _text(value).upper()
    if not code:
        return code, ["не указан код устройства"]
    if not CODE_RE.match(code):
        return code, [f"код устройства «{code}»: латинские буквы, цифры и дефис, 2-20 символов"]
    return code, []


def check_login(value):
    login = _text(value).lower()
    if not login:
        return login, ["не указан автор записи"]
    if not LOGIN_RE.match(login):
        return login, [f"логин «{login}»: латинские буквы, цифры, точка и подчёркивание, 2-32 символа"]
    return login, []


def check_ts(value, now=None, skew=timedelta(minutes=5)):
    """Метка времени записи: YYYY-MM-DDTHH:MM:SS (местное время оборудования), не из будущего."""
    ts = _text(value)
    if not ts:
        return ts, ["не указана метка времени"]
    if not TS_RE.match(ts):
        return ts, [f"метка времени «{ts}»: ожидается формат ГГГГ-ММ-ДДTЧЧ:ММ:СС"]
    try:
        moment = datetime.fromisoformat(ts)
    except ValueError:
        return ts, [f"метка времени «{ts}»: такой даты или времени нет"]
    if now is not None and moment > now + skew:
        return ts, [f"метка времени {ts} из будущего (сейчас {now:%Y-%m-%dT%H:%M:%S})"]
    return ts, []


def check_data(value):
    """Данные записи - объект JSON (словарь) не длиннее MAX_DATA символов."""
    if value is None or value == "":
        return {}, []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None, ["данные записи - не JSON"]
    if not isinstance(value, dict):
        return None, ["данные записи должны быть объектом JSON: {\"параметр\": значение}"]
    if len(json.dumps(value, ensure_ascii=False)) > MAX_DATA:
        return None, [f"данные записи длиннее {MAX_DATA} символов"]
    return value, []


def check_event(raw, now=None, skew=timedelta(minutes=5)):
    """Запрос на запись в журнал. Возвращает (Event или None, список ошибок)."""
    if not isinstance(raw, dict):
        return None, ["запись должна быть объектом JSON"]
    errors = []
    device, e = check_code(raw.get("device"))
    errors += e
    actor, e = check_login(raw.get("actor"))
    errors += e
    action = _text(raw.get("action")).lower()
    if action not in ACTIONS:
        errors.append(f"действие «{action}»: допустимо " + ", ".join(ACTIONS))
    ts, e = check_ts(raw.get("ts"), now, skew)
    errors += e
    data, e = check_data(raw.get("data"))
    errors += e
    if errors:
        return None, errors
    return Event(device, actor, action, data, ts), []


def check_device_row(row):
    """Строка справочника оборудования из 1С. Возвращает (Device или None, ошибки)."""
    errors = []
    code, e = check_code(row.get("Код"))
    errors += e
    name = _text(row.get("Наименование"))
    if not name:
        errors.append("не указано наименование")
    kind = _text(row.get("Тип"))
    if not kind:
        errors.append("не указан тип оборудования")
    inventory = _text(row.get("ИнвентарныйНомер")).upper()
    if inventory and not INVENTORY_RE.match(inventory):
        errors.append(f"инвентарный номер «{inventory}»: ожидается вида ОС-000123")
    if errors:
        return None, errors
    return Device(code, name[:100], kind[:40], _text(row.get("Участок"))[:60], inventory), []


def check_user_row(row):
    """Строка списка сотрудников с допуском к журналам из 1С. Возвращает (User или None, ошибки)."""
    errors = []
    login, e = check_login(row.get("Логин"))
    errors += e
    full_name = _text(row.get("ФИО"))
    if not full_name:
        errors.append("не указаны ФИО")
    role_ru = _text(row.get("Роль")).lower()
    role = ROLES_FROM_1C.get(role_ru)
    if role is None:
        errors.append(f"роль «{role_ru}»: допустимо " + ", ".join(ROLES_FROM_1C))
    active = _text(row.get("Активен")).lower()
    if active not in ("да", "нет", ""):
        errors.append(f"Активен «{active}»: ожидается Да или Нет")
    if errors:
        return None, errors
    return User(login, full_name[:100], role, active != "нет"), []
