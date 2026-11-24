"""Ядро: журнал событий оборудования - цепочка записей с HMAC-SHA256 (заготовка руководителя t17_journal).

Журнал - цепочка записей: каждая содержит HMAC от предыдущей записи, поэтому правка или удаление
любой записи ломает все последующие. Цепочка модулей: Permissions (кто что может писать) -> Journal.append
-> save/load (JSON-строки) -> verify (нашли ли подмену).
"""
import hashlib
import hmac
import json
from datetime import datetime

GENESIS = "0" * 64

ROLES = {"operator": {"event", "alarm"}, "engineer": {"event", "alarm", "config"}, "auditor": set()}

FIELDS = ("seq", "ts", "actor", "action", "data", "prev", "hash")


def device_key(master, device_code):
    """Ключ журнала устройства: HMAC(общий ключ, код устройства). Общий ключ хранится только в .env."""
    if isinstance(master, str):
        master = master.encode()
    return hmac.new(master, ("journal:" + device_code).encode(), hashlib.sha256).digest()


class AccessDenied(Exception):
    pass


def entry_hash(key, prev, seq, ts, actor, action, data):
    body = json.dumps([prev, seq, ts, actor, action, data], ensure_ascii=False, separators=(",", ":"))
    return hmac.new(key, body.encode(), hashlib.sha256).hexdigest()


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
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def verify(entries, key):
    """Возвращает список проблем (пусто - журнал цел)."""
    problems, prev, last_ts = [], GENESIS, None
    for i, e in enumerate(entries):
        if e["seq"] != i:
            problems.append((i, "нарушена нумерация (пропущена или добавлена запись)"))
        if e["prev"] != prev:
            problems.append((i, "обрыв цепочки"))
        expected = entry_hash(key, e["prev"], e["seq"], e["ts"], e["actor"], e["action"], e["data"])
        if not hmac.compare_digest(expected, e["hash"]):
            problems.append((i, "контрольная сумма не совпала: запись изменена"))
        try:
            ts = datetime.fromisoformat(e["ts"])
            if last_ts and ts < last_ts:
                problems.append((i, "время идёт назад"))
            last_ts = ts
        except ValueError:
            problems.append((i, "неверная метка времени"))
        prev = e["hash"]
    return problems
