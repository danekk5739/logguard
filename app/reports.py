"""Отчёты: итоги проверки для 1С, разбор отклонённых записей. Данные берутся через хранилище."""
from collections import Counter
from datetime import timezone

from .exchange import VERDICT_1C

CATEGORIES = {"format": "Ошибка формата", "device": "Неизвестное устройство", "user": "Нет допуска",
              "rights": "Нет права на действие", "time": "Время раньше предыдущей записи"}


def local(ts, tz):
    """Время из базы (UTC без пояса) - в местное."""
    return ts.replace(tzinfo=timezone.utc).astimezone(tz)


def results_for_1c(repo, tz):
    """Итоги последней проверки по каждому устройству справочника (ключ обмена - Код)."""
    last = repo.verifications(1)
    ver = repo.verification(last[0]["id"]) if last else None
    checks = {c["code"]: c for c in (ver["checks"] if ver else [])}
    rows = []
    for d in sorted(repo.devices().values(), key=lambda d: d.code):
        c = checks.get(d.code)
        if c is None:
            rows.append({"Код": d.code, "Наименование": d.name, "Дата": "", "Проверка": 0, "Записей": 0,
                         "Нарушений": 0, "ПоследняяЗапись": "", "Отпечаток": "", "Итог": "Не проверялся"})
            continue
        rows.append({"Код": d.code, "Наименование": d.name, "Дата": f"{local(ver['started_at'], tz):%d.%m.%Y}",
                     "Проверка": ver["id"], "Записей": c["entries"], "Нарушений": c["problems"],
                     "ПоследняяЗапись": "" if c["head_seq"] is None else c["head_seq"],
                     "Отпечаток": (c["head_hash"] or "")[:16], "Итог": VERDICT_1C[c["verdict"]]})
    return rows


def rejected_totals(rows):
    """Сколько записей отклонено по каждой причине."""
    return Counter(CATEGORIES.get(r["category"], r["category"]) for r in rows)
