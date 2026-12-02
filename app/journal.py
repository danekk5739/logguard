"""Ядро: журнал событий оборудования - цепочка записей с HMAC-SHA256.

Основа - заготовка руководителя t17_journal (entry_hash, Journal, loads, verify, ROLES, AccessDenied):
каждая запись содержит HMAC от предыдущей, поэтому правка или удаление любой записи ломает все
последующие. Доработки проекта:
  device_key  - у каждого устройства свой ключ (выводится из общего), цепочку нельзя «пересадить»
                на другое устройство;
  audit       - подробная проверка: нумерация, цепочка, контрольная сумма, метки времени (порядок,
                формат, «из будущего»), права автора записи, контрольная точка (защита от удаления
                последних записей);
  seal        - подпись контрольной точки (последняя проверенная запись журнала).
Модуль не знает ни о базе, ни о вебе: только стандартная библиотека.
"""
import hashlib
import hmac
import json
from dataclasses import dataclass
from datetime import datetime, timedelta

GENESIS = "0" * 64

ROLES = {"operator": {"event", "alarm"}, "engineer": {"event", "alarm", "config"}, "auditor": set()}

FIELDS = ("seq", "ts", "actor", "action", "data", "prev", "hash")


class AccessDenied(Exception):
    pass


def entry_hash(key, prev, seq, ts, actor, action, data):
    body = json.dumps([prev, seq, ts, actor, action, data], ensure_ascii=False, separators=(",", ":"))
    return hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


def device_key(master, device_code):
    """Ключ журнала устройства: HMAC(общий ключ, код устройства). Общий ключ хранится только в .env."""
    if isinstance(master, str):
        master = master.encode()
    return hmac.new(master, ("journal:" + device_code).encode(), hashlib.sha256).digest()


class Journal:
    def __init__(self, key, roles=None, users=None, entries=None):
        self.key = key
        self.roles = roles or ROLES
        self.users = users or {}          # имя -> роль
        self.entries = list(entries or [])

    def append(self, actor, action, data, ts):
        role = self.users.get(actor)
        if action not in self.roles.get(role, set()):
            raise AccessDenied("%s (роль %s) не может записывать '%s'" % (actor, role, action))
        if self.entries and ts < self.entries[-1]["ts"]:
            raise ValueError("время записи раньше предыдущей")
        prev = self.entries[-1]["hash"] if self.entries else GENESIS
        seq = len(self.entries)
        h = entry_hash(self.key, prev, seq, ts, actor, action, data)
        entry = {"seq": seq, "ts": ts, "actor": actor, "action": action, "data": data, "prev": prev, "hash": h}
        self.entries.append(entry)
        return entry

    def dumps(self):
        return "\n".join(json.dumps(e, ensure_ascii=False) for e in self.entries)


def dumps(entries):
    """Журнал в текст: одна запись - одна строка JSON (формат файла выгрузки журнала)."""
    return "\n".join(json.dumps({k: e[k] for k in FIELDS}, ensure_ascii=False) for e in entries)


def loads(text):
    """Строки делятся только по \n: splitlines() режет и по символам U+0085, U+2028 внутри данных JSON."""
    return [json.loads(line) for line in text.split("\n") if line.strip()]


@dataclass(frozen=True)
class Problem:
    index: int          # позиция записи в журнале
    kind: str           # seq, chain, hash, time, rights, format, checkpoint
    message: str


KINDS = {
    "seq": "Нумерация",
    "chain": "Цепочка",
    "hash": "Контрольная сумма",
    "time": "Метка времени",
    "rights": "Права доступа",
    "format": "Формат записи",
    "checkpoint": "Контрольная точка",
}


def seal(key, device_code, seq, entry_hash_hex):
    """Подпись контрольной точки: без ключа её нельзя ни подделать, ни перенести на другое место."""
    body = "checkpoint:%s:%s:%s" % (device_code, seq, entry_hash_hex)
    return hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


def _numbering(seq, last):
    """Номер записи должен быть на единицу больше предыдущего. Ошибка - одна на место разрыва."""
    expected = last + 1
    if not isinstance(seq, int) or isinstance(seq, bool):
        return Problem(expected, "seq", "нарушена нумерация: номер записи не число")
    if seq > expected:
        gap = str(expected) if seq == expected + 1 else "%s-%s" % (expected, seq - 1)
        return Problem(expected, "seq", "нарушена нумерация: пропущена запись " + gap if seq == expected + 1
                       else "нарушена нумерация: пропущены записи " + gap)
    if seq < expected:
        return Problem(seq, "seq", "нарушена нумерация: запись %s после %s (повтор или перестановка)" % (seq, last))
    return None


def audit(entries, key, users=None, roles=None, now=None, skew=timedelta(minutes=5), checkpoint=None,
          device_code=None):
    """Полная проверка журнала. Возвращает список Problem (пусто - журнал цел); Problem.index - номер записи.

    users/roles - права (если не заданы, права не проверяются); now - время проверки (метки позже
    now + skew считаются «из будущего»); checkpoint - словарь seq, hash, mac последней контрольной точки.
    """
    problems, prev, last_ts, last_seq = [], GENESIS, None, -1
    for i, e in enumerate(entries):
        n = e.get("seq", i) if isinstance(e.get("seq", i), int) else i
        missing = [f for f in FIELDS if f not in e]
        if missing:
            problems.append(Problem(n, "format", "запись повреждена: нет полей " + ", ".join(missing)))
            prev, last_seq = e.get("hash", prev), n
            continue
        wrong = _numbering(e["seq"], last_seq)
        if wrong:
            problems.append(wrong)
        if e["prev"] != prev:
            problems.append(Problem(n, "chain", "обрыв цепочки"))
        expected = entry_hash(key, e["prev"], e["seq"], e["ts"], e["actor"], e["action"], e["data"])
        if not hmac.compare_digest(expected, str(e["hash"])):
            problems.append(Problem(n, "hash", "контрольная сумма не совпала: запись изменена"))
        problems.extend(_time(n, e["ts"], last_ts, now, skew))
        try:
            last_ts = datetime.fromisoformat(e["ts"])
        except (TypeError, ValueError):
            pass
        if users is not None:
            problems.extend(_rights(n, e, users, roles or ROLES))
        prev, last_seq = e["hash"], n
    if checkpoint:
        problems.extend(check_checkpoint(entries, key, checkpoint, device_code))
    return problems


def _time(n, value, last_ts, now, skew):
    try:
        ts = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return [Problem(n, "time", "неверная метка времени")]
    problems = []
    if last_ts and ts < last_ts:
        problems.append(Problem(n, "time", "время идёт назад"))
    if now is not None and ts > now + skew:
        minutes = int((ts - now).total_seconds() // 60)
        problems.append(Problem(n, "time", "метка времени из будущего (на %s мин позже проверки)" % minutes))
    return problems


def _rights(n, e, users, roles):
    role = users.get(e["actor"])
    if role is None:
        return [Problem(n, "rights", "автор %s не зарегистрирован" % e["actor"])]
    if e["action"] not in roles.get(role, set()):
        return [Problem(n, "rights", "у %s (роль %s) нет права на '%s'" % (e["actor"], role, e["action"]))]
    return []


def check_checkpoint(entries, key, cp, device_code):
    """Запись, подписанная при прошлой проверке, должна остаться в журнале и не измениться."""
    seq, h = cp["seq"], cp["hash"]
    if device_code is not None and not hmac.compare_digest(seal(key, device_code, seq, h), cp["mac"]):
        return [Problem(seq, "checkpoint", "контрольная точка подделана (подпись не совпала)")]
    found = next((e for e in entries if e.get("seq") == seq), None)
    if found is None:
        last = max((e["seq"] for e in entries if isinstance(e.get("seq"), int)), default=-1)
        if last < seq:
            return [Problem(last + 1, "checkpoint",
                            "журнал короче контрольной точки: нет записей с %s по %s" % (last + 1, seq))]
        return [Problem(seq, "checkpoint", "нет записи %s, подписанной контрольной точкой" % seq)]
    if found.get("hash") != h:
        return [Problem(seq, "checkpoint", "запись %s не совпадает с контрольной точкой" % seq)]
    return []


def verify(entries, key):
    """Возвращает список проблем (пусто - журнал цел). Формат заготовки: [(номер записи, описание)]."""
    return [(p.index, p.message) for p in audit(entries, key)]
