"""Формат обмена с 1С: CSV, разделитель «;», UTF-8 (BOM допустим), первая строка - заголовки.

Из 1С: справочник оборудования (ключ - Код) и сотрудники с допуском к журналам (ключ - Логин).
В 1С: итоги проверки целостности журналов по оборудованию.
Разбор и формирование файлов - чистые функции над текстом; чтение и запись файлов делает main.py.
"""
import csv
import io

DEVICE_COLUMNS = ("Код", "Наименование", "Тип", "Участок", "ИнвентарныйНомер")
USER_COLUMNS = ("Логин", "ФИО", "Роль", "Активен")
RESULT_COLUMNS = ("Код", "Наименование", "Дата", "Проверка", "Записей", "Нарушений", "ПоследняяЗапись",
                  "Отпечаток", "Итог")
DEVICES_FILE = "spravochnik_oborudovaniya.csv"
USERS_FILE = "sotrudniki.csv"
RESULTS_FILE = "rezultaty_proverki.csv"
VERDICT_1C = {"ok": "Журнал цел", "broken": "Нарушена целостность", "empty": "Нет записей"}


def read_rows(text, columns):
    """Возвращает список (номер строки, словарь). Пустые строки пропускаются."""
    text = text.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(text), delimiter=";")
    missing = [c for c in columns if c not in (reader.fieldnames or [])]
    if missing:
        raise ValueError("в файле нет колонок: " + ", ".join(missing))
    rows = []
    for row in reader:
        if not any((v or "").strip() for k, v in row.items() if k):
            continue
        # номер строки файла берём у читателя: совсем пустые строки он пропускает сам
        rows.append((reader.line_num, {k: (row.get(k) or "") for k in columns}))
    return rows


def read_devices(text):
    return read_rows(text, DEVICE_COLUMNS)


def read_users(text):
    return read_rows(text, USER_COLUMNS)


def write_results(rows):
    """rows - словари с ключами RESULT_COLUMNS. Возвращает текст CSV с BOM для 1С и Excel."""
    out = io.StringIO()
    w = csv.writer(out, delimiter=";", lineterminator="\r\n")
    w.writerow(RESULT_COLUMNS)
    for r in rows:
        w.writerow([r[c] for c in RESULT_COLUMNS])
    return "\ufeff" + out.getvalue()
