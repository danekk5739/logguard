"""Сценарии: запись в журнал, приём потока событий, проверка целостности, обмен с 1С.

Хранилище, ключ и «текущее время» приходят параметрами - в тестах подставляются InMemoryRepository,
тестовый ключ и фиксированное время.
"""
import hashlib
import logging
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import journal, validate
from .domain import DeviceCheck

log = logging.getLogger("app.service")


@dataclass
class WriteResult:
    """Итог попытки записи: status 201 - записано, иначе код ошибки для API и причина."""
    status: int
    entry: dict | None = None
    errors: list = field(default_factory=list)
    category: str = ""


def local_now(tz_name="Europe/Kaliningrad", now=None):
    """Местное время без пояса - в таком виде метки времени пишет оборудование."""
    moment = now() if now else datetime.now(timezone.utc)
    return moment.astimezone(ZoneInfo(tz_name)).replace(tzinfo=None, microsecond=0)


def active_users(repo):
    return {u.login: u.role for u in repo.users().values() if u.active}


def write_event(raw, repo, key, now, source="api", skew=timedelta(minutes=5)):
    """Проверяет запрос и добавляет запись в журнал устройства. Отказ сохраняется с причиной."""
    event, errors = validate.check_event(raw, now, skew)
    device = str(raw.get("device", "")) if isinstance(raw, dict) else ""
    actor = str(raw.get("actor", "")) if isinstance(raw, dict) else ""
    if errors:
        return _reject(repo, source, raw, WriteResult(422, errors=errors, category="format"), device, actor)
    if event.device not in repo.devices():
        return _reject(repo, source, raw, WriteResult(404, errors=[f"устройства {event.device} нет в справочнике"],
                                                      category="device"), event.device, event.actor)
    users = repo.users()
    user = users.get(event.actor)
    if user is None or not user.active:
        why = "не зарегистрирован" if user is None else "отключён (нет допуска)"
        return _reject(repo, source, raw, WriteResult(403, errors=[f"пользователь {event.actor} {why}"],
                                                      category="user"), event.device, event.actor)
    chain = journal.Journal(journal.device_key(key, event.device), repo.roles(), active_users(repo),
                            repo.entries(event.device))
    try:
        entry = chain.append(event.actor, event.action, event.data, event.ts)
    except journal.AccessDenied as exc:
        return _reject(repo, source, raw, WriteResult(403, errors=[str(exc)], category="rights"),
                       event.device, event.actor)
    except ValueError as exc:
        last = chain.entries[-1]["ts"]
        return _reject(repo, source, raw, WriteResult(409, errors=[f"{exc} ({event.ts} < {last})"], category="time"),
                       event.device, event.actor)
    repo.append(event.device, entry)
    return WriteResult(201, entry)


def _reject(repo, source, raw, result, device, actor):
    repo.save_rejected(source, result.category, "; ".join(result.errors), raw, device, actor)
    return result


def ingest(events, repo, key, now, source="simulate"):
    """Поток событий от оборудования: каждое либо в журнал, либо в отклонённые с причиной."""
    stats = Counter()
    for raw in events:
        result = write_event(raw, repo, key, now, source)
        stats["принято" if result.status == 201 else result.category] += 1
    return stats


def check_device(code, name, repo, key, now, users, roles, skew=timedelta(minutes=5)):
    """Проверка журнала одного устройства: цепочка, контрольные суммы, время, права, контрольная точка."""
    entries = repo.entries(code)
    problems = journal.audit(entries, journal.device_key(key, code), users, roles, now, skew,
                             repo.checkpoint(code), code)
    head = entries[-1] if entries else None
    return DeviceCheck(code, name, len(entries), problems, head["seq"] if head else None,
                       head["hash"] if head else "")


def verify_all(repo, key, now, clock=None, codes=None, skew=timedelta(minutes=5)):
    """Проверяет журналы (все или выбранные), сохраняет результат. Целые журналы получают новую
    контрольную точку - подписанную ссылку на последнюю запись. Возвращает (номер проверки, итоги)."""
    clock = clock or (lambda: datetime.now(timezone.utc))
    started = clock()
    users = {u.login: u.role for u in repo.users().values()}
    roles = repo.roles()
    devices = repo.devices()
    checks = [check_device(code, devices[code].name, repo, key, now, users, roles, skew)
              for code in sorted(devices) if codes is None or code in codes]
    seals = {}
    for c in checks:
        if c.verdict == "ok":
            seals[c.code] = (c.head_seq, c.head_hash,
                             journal.seal(journal.device_key(key, c.code), c.code, c.head_seq, c.head_hash))
    ver_id = repo.save_verification(started, clock(), checks, seals)
    broken = [c.code for c in checks if c.verdict == "broken"]
    log.info("проверка %s: журналов %s, записей %s, нарушена целостность: %s", ver_id, len(checks),
             sum(c.entries for c in checks), ", ".join(broken) or "нет")
    return ver_id, checks


def export_journal(code, repo):
    """Журнал устройства в файл (JSON по строке на запись) и его SHA-256 - для передачи аудитору."""
    text = journal.dumps(repo.entries(code)) + "\n"
    return text, hashlib.sha256(text.encode("utf-8")).hexdigest()


def verify_file(text, code, key, now=None, users=None, roles=None):
    """Проверка выгруженного файла журнала без базы: нужен только ключ. Возвращает (записей, проблемы)."""
    code, errors = validate.check_code(code)
    if errors:
        return 0, [journal.Problem(0, "format", errors[0])]
    try:
        entries = journal.loads(text)
    except ValueError as exc:
        return 0, [journal.Problem(0, "format", f"файл не является журналом (строка не JSON): {exc}")]
    if not all(isinstance(e, dict) for e in entries):
        return len(entries), [journal.Problem(0, "format", "файл не является журналом: строки должны быть объектами")]
    return len(entries), journal.audit(entries, journal.device_key(key, code), users, roles, now,
                                       device_code=code)


def import_rows(rows, repo, check, upsert):
    added = updated = 0
    rejected = []
    for line_no, row in rows:
        item, errors = check(row)
        if errors:
            rejected.append((line_no, "; ".join(errors)))
            repo.save_rejected("1С", "format", f"строка {line_no}: " + "; ".join(errors), row)
            continue
        if upsert(item):
            added += 1
        else:
            updated += 1
    return added, updated, rejected


def import_devices(rows, repo):
    """Справочник оборудования из 1С: новые добавляются, существующие обновляются (ключ - Код)."""
    return import_rows(rows, repo, validate.check_device_row, repo.upsert_device)


def import_users(rows, repo):
    """Сотрудники с допуском к журналам из 1С (ключ - Логин). Роль определяет права на запись."""
    return import_rows(rows, repo, validate.check_user_row, repo.upsert_user)
