"""Хранилище журналов. Сервис знает только интерфейс (Protocol), а не конкретную базу:
InMemoryRepository - для тестов, MssqlRepository - Microsoft SQL Server (запросы только с параметрами %s)."""
import json
from collections import Counter
from datetime import datetime, timezone
from typing import Protocol

from .domain import ACTIONS, Device, User


def to_utc_naive(ts: datetime) -> datetime:
    """В базе служебное время (проверки, отклонения) хранится в UTC без пояса (DATETIME2)."""
    return ts.astimezone(timezone.utc).replace(tzinfo=None)


def _day(ts):
    return ts[:10]


class Repository(Protocol):
    def devices(self) -> dict: ...

    def users(self) -> dict: ...

    def roles(self) -> dict: ...

    def entries(self, code: str) -> list: ...

    def append(self, code: str, entry: dict) -> None: ...

    def save_rejected(self, source: str, category: str, reason: str, raw, device: str = "",
                      actor: str = "") -> None: ...

    def rejected(self, limit=200) -> list: ...

    def checkpoint(self, code: str): ...

    def save_verification(self, started: datetime, finished: datetime, checks: list, seals: dict) -> int: ...

    def verifications(self, limit=20) -> list: ...

    def verification(self, ver_id: int): ...

    def upsert_device(self, device: Device) -> bool: ...

    def upsert_user(self, user: User) -> bool: ...

    def set_user_active(self, login: str, active: bool) -> bool: ...

    def summary(self) -> list: ...

    def activity(self, date_from: str, date_to: str) -> list: ...


def verification_row(ver_id, started, finished, checks):
    return {"id": ver_id, "started_at": to_utc_naive(started), "finished_at": to_utc_naive(finished),
            "devices": len(checks), "entries": sum(c.entries for c in checks),
            "problems": sum(len(c.problems) for c in checks),
            "broken": sum(c.verdict == "broken" for c in checks)}


class InMemoryRepository:
    """Для тестов и для проверки логики без базы."""

    def __init__(self, devices=(), users=(), roles=None, journals=None):
        from .journal import ROLES

        self._devices = {d.code: d for d in devices}
        self._users = {u.login: u for u in users}
        self._roles = {k: set(v) for k, v in (roles or ROLES).items()}
        self.journals = {code: list(v) for code, v in (journals or {}).items()}
        self._rejected = []
        self._checkpoints = {}
        self._verifications = []

    def devices(self):
        return dict(self._devices)

    def users(self):
        return dict(self._users)

    def roles(self):
        return {k: set(v) for k, v in self._roles.items()}

    def entries(self, code):
        return [dict(e) for e in self.journals.get(code, [])]

    def append(self, code, entry):
        if code not in self._devices:
            raise ValueError(f"устройства {code} нет в справочнике")
        journal = self.journals.setdefault(code, [])
        if any(e["seq"] == entry["seq"] for e in journal):
            raise ValueError(f"запись {entry['seq']} уже есть в журнале {code}")
        journal.append(dict(entry))

    def save_rejected(self, source, category, reason, raw, device="", actor=""):
        text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False, default=str)
        self._rejected.append({"id": len(self._rejected) + 1, "created_at": to_utc_naive(datetime.now(timezone.utc)),
                               "source": source, "category": category, "reason": reason, "raw": text,
                               "device_code": device, "actor": actor})

    def rejected(self, limit=200):
        return list(reversed(self._rejected))[:limit]

    def checkpoint(self, code):
        return self._checkpoints.get(code)

    def save_verification(self, started, finished, checks, seals):
        ver_id = len(self._verifications) + 1
        row = verification_row(ver_id, started, finished, checks)
        row["checks"] = [{"code": c.code, "name": c.name, "entries": c.entries, "problems": len(c.problems),
                          "verdict": c.verdict, "head_seq": c.head_seq, "head_hash": c.head_hash} for c in checks]
        row["problems_list"] = [{"code": c.code, "seq": p.index, "kind": p.kind, "message": p.message}
                                for c in checks for p in c.problems]
        self._verifications.append(row)
        for code, (seq, h, mac) in seals.items():
            self._checkpoints[code] = {"seq": seq, "hash": h, "mac": mac, "verification_id": ver_id}
        return ver_id

    def verifications(self, limit=20):
        keep = ("id", "started_at", "finished_at", "devices", "entries", "problems", "broken")
        return [{k: v[k] for k in keep} for v in reversed(self._verifications)][:limit]

    def verification(self, ver_id):
        v = next((x for x in self._verifications if x["id"] == ver_id), None)
        if v is None:
            return None
        return dict(v, problems_list=list(v["problems_list"]), checks=list(v["checks"]))

    def upsert_device(self, device):
        is_new = device.code not in self._devices
        self._devices[device.code] = device
        return is_new

    def upsert_user(self, user):
        is_new = user.login not in self._users
        self._users[user.login] = user
        return is_new

    def set_user_active(self, login, active):
        user = self._users.get(login)
        if user is None:
            return False
        self._users[login] = User(user.login, user.full_name, user.role, active)
        return True

    def _last_checks(self):
        result = {}
        for v in self._verifications:
            for c in v["checks"]:
                result[c["code"]] = dict(c, verification_id=v["id"])
        return result

    def summary(self):
        last = self._last_checks()
        rows = []
        for d in sorted(self._devices.values(), key=lambda d: d.code):
            journal = self.journals.get(d.code, [])
            check = last.get(d.code, {})
            cp = self._checkpoints.get(d.code)
            rows.append({"code": d.code, "name": d.name, "kind": d.kind, "location": d.location,
                         "entries": len(journal), "last_ts": journal[-1]["ts"] if journal else None,
                         "verdict": check.get("verdict"), "problems": check.get("problems"),
                         "verification_id": check.get("verification_id"),
                         "checkpoint_seq": cp["seq"] if cp else None})
        return rows

    def activity(self, date_from, date_to):
        rows = []
        for d in sorted(self._devices.values(), key=lambda d: d.code):
            counts = Counter(e["action"] for e in self.journals.get(d.code, [])
                             if date_from <= _day(e["ts"]) <= date_to)
            rows.append({"code": d.code, "name": d.name, **{a: counts.get(a, 0) for a in ACTIONS},
                         "total": sum(counts.values())})
        return rows


class MssqlRepository:
    """SQL Server. Соединение приходит снаружи; значения - только через параметры %s."""

    def __init__(self, conn):
        self.conn = conn

    def _cur(self):
        return self.conn.cursor()

    def query(self, sql, params=()):
        cur = self.conn.cursor(as_dict=True)
        cur.execute(sql, params)
        return cur.fetchall()

    # ---------- справочники и права ----------

    def devices(self):
        return {r["code"]: Device(r["code"], r["name"], r["kind"], r["location"] or "", r["inventory"] or "")
                for r in self.query("SELECT code, name, kind, location, inventory FROM dbo.device ORDER BY code")}

    def users(self):
        return {r["login"]: User(r["login"], r["full_name"], r["role_code"], bool(r["active"]))
                for r in self.query("SELECT login, full_name, role_code, active FROM dbo.app_user ORDER BY login")}

    def roles(self):
        roles = {r["code"]: set() for r in self.query("SELECT code FROM dbo.role")}
        for r in self.query("SELECT role_code, action FROM dbo.role_action"):
            roles[r["role_code"]].add(r["action"])
        return roles

    def upsert_device(self, device):
        cur = self._cur()
        cur.execute("UPDATE dbo.device SET name = %s, kind = %s, location = %s, inventory = %s, "
                    "updated_at = SYSUTCDATETIME() WHERE code = %s",
                    (device.name, device.kind, device.location, device.inventory, device.code))
        if cur.rowcount:
            return False
        cur.execute("INSERT INTO dbo.device (code, name, kind, location, inventory) VALUES (%s, %s, %s, %s, %s)",
                    (device.code, device.name, device.kind, device.location, device.inventory))
        return True

    def upsert_user(self, user):
        cur = self._cur()
        cur.execute("UPDATE dbo.app_user SET full_name = %s, role_code = %s, active = %s, "
                    "updated_at = SYSUTCDATETIME() WHERE login = %s",
                    (user.full_name, user.role, user.active, user.login))
        if cur.rowcount:
            return False
        cur.execute("INSERT INTO dbo.app_user (login, full_name, role_code, active) VALUES (%s, %s, %s, %s)",
                    (user.login, user.full_name, user.role, user.active))
        return True

    def set_user_active(self, login, active):
        cur = self._cur()
        cur.execute("UPDATE dbo.app_user SET active = %s, updated_at = SYSUTCDATETIME() WHERE login = %s",
                    (active, login))
        return cur.rowcount == 1

    # ---------- журналы ----------

    def entries(self, code):
        return [{"seq": r["seq"], "ts": r["ts"], "actor": r["actor"], "action": r["action"],
                 "data": json.loads(r["data"]), "prev": r["prev_hash"], "hash": r["hash"]}
                for r in self.query("SELECT e.seq, e.ts, e.actor, e.action, e.data, e.prev_hash, e.hash "
                                    "FROM dbo.journal_entry e JOIN dbo.device d ON d.id = e.device_id "
                                    "WHERE d.code = %s ORDER BY e.seq, e.id", (code,))]

    def append(self, code, entry):
        """Запись добавляется, только если устройство есть в справочнике; дубль номера отвергает UNIQUE."""
        import pymssql

        cur = self._cur()
        try:
            cur.execute("INSERT INTO dbo.journal_entry (device_id, seq, ts, actor, action, data, prev_hash, hash) "
                        "SELECT id, %s, %s, %s, %s, %s, %s, %s FROM dbo.device WHERE code = %s",
                        (entry["seq"], entry["ts"], entry["actor"], entry["action"],
                         json.dumps(entry["data"], ensure_ascii=False), entry["prev"], entry["hash"], code))
        except pymssql.IntegrityError:
            raise ValueError(f"запись {entry['seq']} уже есть в журнале {code}")
        if cur.rowcount == 0:
            raise ValueError(f"устройства {code} нет в справочнике")

    def save_rejected(self, source, category, reason, raw, device="", actor=""):
        text = raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False, default=str)
        self._cur().execute("INSERT INTO dbo.rejected_entry (source, category, device_code, actor, raw, reason) "
                            "VALUES (%s, %s, %s, %s, %s, %s)",
                            (source, category, (device or "")[:20], (actor or "")[:32], text[:4000], reason[:500]))

    def rejected(self, limit=200):
        return self.query("SELECT TOP (%s) id, created_at, source, category, device_code, actor, raw, reason "
                          "FROM dbo.rejected_entry ORDER BY id DESC", (limit,))

    # ---------- проверки и контрольные точки ----------

    def checkpoint(self, code):
        rows = self.query("SELECT TOP 1 c.seq, c.hash, c.mac, c.verification_id FROM dbo.journal_checkpoint c "
                          "JOIN dbo.device d ON d.id = c.device_id WHERE d.code = %s ORDER BY c.id DESC", (code,))
        return rows[0] if rows else None

    def save_verification(self, started, finished, checks, seals):
        """Проверка, её итоги по устройствам, найденные нарушения и новые контрольные точки - одной транзакцией."""
        row = verification_row(None, started, finished, checks)
        ids = {r["code"]: r["id"] for r in self.query("SELECT id, code FROM dbo.device")}
        self.conn.autocommit(False)
        try:
            cur = self._cur()
            cur.execute("INSERT INTO dbo.verification (started_at, finished_at, devices, entries, problems, broken) "
                        "OUTPUT INSERTED.id VALUES (%s, %s, %s, %s, %s, %s)",
                        (row["started_at"], row["finished_at"], row["devices"], row["entries"], row["problems"],
                         row["broken"]))
            ver_id = cur.fetchone()[0]
            for c in checks:
                cur.execute("INSERT INTO dbo.verification_device (verification_id, device_id, entries, problems, "
                            "verdict, head_seq, head_hash) VALUES (%s, %s, %s, %s, %s, %s, %s)",
                            (ver_id, ids[c.code], c.entries, len(c.problems), c.verdict, c.head_seq,
                             c.head_hash or None))
                for p in c.problems:
                    cur.execute("INSERT INTO dbo.verification_problem (verification_id, device_id, seq, kind, message) "
                                "VALUES (%s, %s, %s, %s, %s)", (ver_id, ids[c.code], p.index, p.kind, p.message[:300]))
            for code, (seq, h, mac) in seals.items():
                cur.execute("INSERT INTO dbo.journal_checkpoint (device_id, seq, hash, mac, verification_id) "
                            "VALUES (%s, %s, %s, %s, %s)", (ids[code], seq, h, mac, ver_id))
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise
        finally:
            self.conn.autocommit(True)
        return ver_id

    def verifications(self, limit=20):
        return self.query("SELECT TOP (%s) id, started_at, finished_at, devices, entries, problems, broken "
                          "FROM dbo.verification ORDER BY id DESC", (limit,))

    def verification(self, ver_id):
        rows = self.query("SELECT id, started_at, finished_at, devices, entries, problems, broken "
                          "FROM dbo.verification WHERE id = %s", (ver_id,))
        if not rows:
            return None
        v = rows[0]
        v["checks"] = self.query(
            "SELECT d.code, d.name, vd.entries, vd.problems, vd.verdict, vd.head_seq, vd.head_hash "
            "FROM dbo.verification_device vd JOIN dbo.device d ON d.id = vd.device_id "
            "WHERE vd.verification_id = %s ORDER BY d.code", (ver_id,))
        for c in v["checks"]:
            c["head_hash"] = c["head_hash"] or ""
        v["problems_list"] = self.query(
            "SELECT d.code, p.seq, p.kind, p.message FROM dbo.verification_problem p "
            "JOIN dbo.device d ON d.id = p.device_id WHERE p.verification_id = %s ORDER BY d.code, p.seq, p.id",
            (ver_id,))
        return v

    # ---------- отчёты ----------

    def summary(self):
        """Сводка по оборудованию: LEFT JOIN - устройство без записей и проверок тоже в списке."""
        return self.query(
            "SELECT d.code, d.name, d.kind, d.location, COUNT(e.id) AS entries, MAX(e.ts) AS last_ts, "
            "lv.verdict, lv.problems, lv.verification_id, cp.seq AS checkpoint_seq "
            "FROM dbo.device d "
            "LEFT JOIN dbo.journal_entry e ON e.device_id = d.id "
            "OUTER APPLY (SELECT TOP 1 vd.verdict, vd.problems, vd.verification_id FROM dbo.verification_device vd "
            "             WHERE vd.device_id = d.id ORDER BY vd.verification_id DESC) lv "
            "OUTER APPLY (SELECT TOP 1 c.seq FROM dbo.journal_checkpoint c WHERE c.device_id = d.id "
            "             ORDER BY c.id DESC) cp "
            "GROUP BY d.code, d.name, d.kind, d.location, lv.verdict, lv.problems, lv.verification_id, cp.seq "
            "ORDER BY d.code")

    def activity(self, date_from, date_to):
        """Записи по устройствам и видам действий за период (по метке времени записи)."""
        return self.query(
            "SELECT d.code, d.name, "
            "SUM(CASE WHEN e.action = 'event' THEN 1 ELSE 0 END) AS event, "
            "SUM(CASE WHEN e.action = 'alarm' THEN 1 ELSE 0 END) AS alarm, "
            "SUM(CASE WHEN e.action = 'config' THEN 1 ELSE 0 END) AS config, COUNT(e.id) AS total "
            "FROM dbo.device d LEFT JOIN dbo.journal_entry e ON e.device_id = d.id "
            "AND e.ts_day BETWEEN %s AND %s "
            "GROUP BY d.code, d.name ORDER BY d.code", (date_from, date_to))


def connect_mssql(settings, database=None):
    """Импорт драйвера внутри функции: код, которому база не нужна (тесты), его и не требует."""
    import pymssql

    return pymssql.connect(
        server=settings.db_host, port=settings.db_port, user=settings.db_user,
        password=settings.db_password, database=database or settings.db_name, autocommit=True,
    )
