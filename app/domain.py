"""Предметные объекты. Только стандартная библиотека: ни базы, ни веба."""
from dataclasses import dataclass, field

ACTIONS = {"event": "Событие", "alarm": "Авария", "config": "Изменение настроек"}
ROLE_NAMES = {"operator": "Оператор", "engineer": "Инженер", "auditor": "Аудитор"}
ROLES_FROM_1C = {"оператор": "operator", "инженер": "engineer", "аудитор": "auditor"}
ROLES_TO_1C = {v: k for k, v in ROLES_FROM_1C.items()}
VERDICTS = {"ok": "Журнал цел", "broken": "Нарушена целостность", "empty": "Нет записей"}


@dataclass(frozen=True)
class Device:
    code: str
    name: str
    kind: str
    location: str = ""
    inventory: str = ""


@dataclass(frozen=True)
class User:
    login: str
    full_name: str
    role: str
    active: bool = True


@dataclass(frozen=True)
class Event:
    """Запись, которую оборудование или человек просит добавить в журнал (ещё без хэшей)."""
    device: str
    actor: str
    action: str
    data: dict
    ts: str


@dataclass
class DeviceCheck:
    """Результат проверки журнала одного устройства."""
    code: str
    name: str
    entries: int
    problems: list = field(default_factory=list)
    head_seq: int | None = None
    head_hash: str = ""

    @property
    def verdict(self):
        if self.problems:
            return "broken"
        return "ok" if self.entries else "empty"
