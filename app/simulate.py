"""Генератор потока событий оборудования с внедрением сбоев.

Повторяемый: одинаковый seed - одинаковый поток. Большая часть событий корректна; часть намеренно
испорчена, чтобы было видно, что проверки работают:
  ~4% - запись без права (оператор меняет настройки, аудитор пишет событие);
  ~2% - неизвестный пользователь;
  ~2% - метка времени раньше предыдущей записи устройства (сбитые часы);
  ~2% - ошибка формата (дата не по формату, неизвестное действие, данные не объект);
  ~1% - неизвестное устройство.
"""
import random
from datetime import datetime, timedelta

PARAMS = {
    "насос": [("pressure", "давление, бар", 3.5, 6.5), ("flow", "расход, м3/ч", 40, 120), ("temp", "температура, °C",
                                                                                           30, 70)],
    "компрессор": [("pressure", "давление, бар", 6, 9), ("temp", "температура, °C", 50, 95)],
    "котёл": [("temp", "температура, °C", 60, 115), ("pressure", "давление, бар", 1.5, 4)],
    "контроллер": [("cpu", "загрузка ЦП, %", 5, 80)],
    "преобразователь": [("freq", "частота, Гц", 20, 50), ("current", "ток, А", 10, 60)],
}
ALARMS = [(101, "давление выше нормы"), (102, "давление ниже нормы"), (201, "перегрев"),
          (301, "обрыв связи с датчиком"), (401, "аварийный останов")]
SETTINGS = [("setpoint", 3.0, 8.0), ("max_temp", 70, 110), ("ramp_time", 5, 30)]


def _params(kind):
    for key, value in PARAMS.items():
        if key in kind.lower():
            return value
    return PARAMS["контроллер"]


def generate(count, devices, users, seed=17, start=datetime(2026, 12, 1, 8, 0)):
    """devices - список (код, тип); users - словарь логин -> роль. Возвращает список запросов на запись."""
    rnd = random.Random(seed)
    by_role = {}
    for login, role in sorted(users.items()):
        by_role.setdefault(role, []).append(login)
    operators = by_role.get("operator") or sorted(users)
    engineers = by_role.get("engineer") or operators
    auditors = by_role.get("auditor") or operators
    clock = start
    last = {}
    events = []
    for _ in range(count):
        clock += timedelta(seconds=rnd.randint(40, 420))
        code, kind = rnd.choice(devices)
        roll = rnd.random()
        if roll < 0.70:
            key, title, lo, hi = rnd.choice(_params(kind))
            ev = {"device": code, "actor": rnd.choice(operators), "action": "event",
                  "data": {"param": key, "value": round(rnd.uniform(lo, hi), 1), "unit": title.split(", ")[-1]}}
        elif roll < 0.85:
            alarm, text = rnd.choice(ALARMS)
            ev = {"device": code, "actor": rnd.choice(operators + engineers), "action": "alarm",
                  "data": {"code": alarm, "message": text}}
        else:
            key, lo, hi = rnd.choice(SETTINGS)
            ev = {"device": code, "actor": rnd.choice(engineers), "action": "config",
                  "data": {"param": key, "value": round(rnd.uniform(lo, hi), 1)}}
        ev["ts"] = clock.strftime("%Y-%m-%dT%H:%M:%S")
        fault = rnd.random()
        if fault < 0.04:
            if rnd.random() < 0.5:
                ev.update(actor=rnd.choice(operators), action="config", data={"param": "setpoint", "value": 9.9})
            else:
                ev.update(actor=rnd.choice(auditors), action="event")
        elif fault < 0.06:
            ev["actor"] = rnd.choice(["guest", "service", "admin1"])
        elif fault < 0.08 and code in last:
            ev["ts"] = (last[code] - timedelta(minutes=rnd.randint(3, 50))).strftime("%Y-%m-%dT%H:%M:%S")
        elif fault < 0.10:
            broken = rnd.choice(["ts", "action", "data"])
            if broken == "ts":
                ev["ts"] = clock.strftime("%d.%m.%Y %H:%M")
            elif broken == "action":
                ev["action"] = "reboot"
            else:
                ev["data"] = "value=4.2"
        elif fault < 0.11:
            ev["device"] = "P-999"
        try:
            moment = datetime.fromisoformat(ev["ts"])
        except ValueError:
            moment = None
        if moment and ev["device"] == code and moment > last.get(code, start):
            last[code] = moment
        events.append(ev)
    return events
