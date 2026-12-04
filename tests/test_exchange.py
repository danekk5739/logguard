"""Формат обмена с 1С и итоги для 1С."""
from zoneinfo import ZoneInfo

import pytest

from app import exchange, reports, service
from tests.conftest import KEY, NOW, NOW_UTC, ROOT


def test_sample_files_from_1c_are_readable():
    devices = exchange.read_devices((ROOT / "exchange" / exchange.DEVICES_FILE).read_text(encoding="utf-8-sig"))
    users = exchange.read_users((ROOT / "exchange" / exchange.USERS_FILE).read_text(encoding="utf-8-sig"))
    assert len(devices) == 9 and len(users) == 8
    assert devices[0] == (2, {"Код": "B-301", "Наименование": "Котёл водогрейный №1", "Тип": "котёл",
                              "Участок": "Котельная", "ИнвентарныйНомер": "ОС-000204"})


def test_missing_columns():
    with pytest.raises(ValueError, match="Роль"):
        exchange.read_users("Логин;ФИО;Активен\nx;y;Да\n")


def test_empty_lines_and_column_order():
    rows = exchange.read_devices("Тип;Код;Наименование;ИнвентарныйНомер;Участок\n\n;;;;\nнасос;P-1;Насос;;\n")
    assert rows == [(4, {"Код": "P-1", "Наименование": "Насос", "Тип": "насос", "Участок": "",
                         "ИнвентарныйНомер": ""})]


def test_results_file_has_bom_crlf_and_header():
    text = exchange.write_results([{c: i for i, c in enumerate(exchange.RESULT_COLUMNS)}])
    assert text.startswith("﻿Код;Наименование;Дата;Проверка;") and text.endswith("0;1;2;3;4;5;6;7;8\r\n")


def test_results_for_1c(full):
    tz = ZoneInfo("Europe/Kaliningrad")
    assert {r["Итог"] for r in reports.results_for_1c(full, tz)} == {"Не проверялся"}
    service.verify_all(full, KEY, NOW, clock=lambda: NOW_UTC)
    full.journals["P-101"][0]["data"] = {"tampered": 1}
    service.verify_all(full, KEY, NOW, clock=lambda: NOW_UTC)
    rows = {r["Код"]: r for r in reports.results_for_1c(full, tz)}
    assert rows["P-101"]["Итог"] == "Нарушена целостность" and rows["P-101"]["Нарушений"] == 1
    b = rows["B-301"]
    entries = full.entries("B-301")
    assert (b["Дата"], b["Проверка"], b["Записей"], b["Итог"]) == ("06.12.2026", 2, len(entries), "Журнал цел")
    assert (b["ПоследняяЗапись"], b["Отпечаток"]) == (entries[-1]["seq"], entries[-1]["hash"][:16])
