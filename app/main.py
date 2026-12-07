"""Командная строка: python -m app.main <команда>.

  init                               применить db/init.sql (повторный запуск безопасен)
  simulate --count N --seed S        поток событий оборудования с внедрёнными сбоями
           [--if-empty]              (только если журналы пусты - для первого запуска стенда)
  verify [--device CODE] [--strict]  проверить целостность журналов и сохранить результат
  export-journal CODE [--file F]     выгрузить журнал устройства в .jsonl и .sha256
  verify-file FILE --device CODE     проверить файл журнала без базы (нужен только ключ)
  import1c [--devices F] [--users F] загрузить справочник оборудования и сотрудников из 1С (CSV)
  export1c [--file F]                выгрузить итоги последней проверки для 1С (CSV)
  report                             отчёт в консоль
  serve                              запустить HTTP API и веб-панель
"""
import argparse
import logging
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import db, exchange, journal, reports, service, simulate
from .domain import ACTIONS, VERDICTS
from .repository import MssqlRepository
from .settings import Settings

log = logging.getLogger("app")


def repo_for(settings):
    return MssqlRepository(db.connect(settings))


def now_for(settings):
    return service.local_now(settings.timezone)


def cmd_init(settings, args):
    db.init_schema(settings)


def cmd_simulate(settings, args):
    repo = repo_for(settings)
    devices = repo.devices()
    last = max((e[-1]["ts"] for e in (repo.entries(code) for code in devices) if e), default=None)
    if args.if_empty and last:
        log.info("журналы уже заполнены - генератор не запускается")
        return
    # поток продолжается после последней записи журналов: иначе почти всё было бы «раньше предыдущей»
    start = datetime.fromisoformat(last) + timedelta(minutes=1) if last else simulate.START
    users = {u.login: u.role for u in repo.users().values() if u.active}
    events = simulate.generate(args.count, [(d.code, d.kind) for d in devices.values()], users, seed=args.seed,
                               start=start)
    stats = service.ingest(events, repo, settings.key(), now_for(settings))
    log.info("поток событий: %s (seed=%s), записано в журналы %s", args.count, args.seed, stats["принято"])
    for key, title in reports.CATEGORIES.items():
        if stats[key]:
            log.info("  отклонено - %-30s %s", title.lower(), stats[key])


def cmd_verify(settings, args):
    repo = repo_for(settings)
    codes = {c.upper() for c in args.device} if args.device else None
    ver_id, checks = service.verify_all(repo, settings.key(), now_for(settings), codes=codes,
                                        skew=timedelta(minutes=settings.skew_minutes))
    for c in checks:
        mark = {"ok": "ok  ", "empty": "--  ", "broken": "FAIL"}[c.verdict]
        print(f"  {mark} {c.code:<7} записей {c.entries:>4}  {VERDICTS[c.verdict]}")
        for p in c.problems:
            print(f"         запись {p.index:>4}: [{journal.KINDS[p.kind]}] {p.message}")
    broken = sum(c.verdict == "broken" for c in checks)
    print(f"проверка {ver_id}: журналов {len(checks)}, записей {sum(c.entries for c in checks)}, "
          f"нарушена целостность: {broken}, нарушений: {sum(len(c.problems) for c in checks)}")
    if args.strict and broken:
        sys.exit(1)


def cmd_export_journal(settings, args):
    repo = repo_for(settings)
    code = args.device.upper()
    if code not in repo.devices():
        sys.exit(f"устройства {code} нет в справочнике")
    text, digest = service.export_journal(code, repo)
    path = Path(args.file or Path(settings.exchange_dir) / "journals" / f"{code}.jsonl")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.with_suffix(".sha256").write_text(f"{digest}  {path.name}\n", encoding="utf-8")
    log.info("журнал %s: %s записей -> %s (SHA-256 %s)", code, text.count("\n"), path, digest[:16])


def cmd_verify_file(settings, args):
    path = Path(args.file)
    count, problems = service.verify_file(path.read_text(encoding="utf-8-sig"), args.device, settings.key())
    print(f"файл {path.name}, устройство {args.device.upper()}, записей {count}")
    for p in problems:
        print(f"  запись {p.index:>4}: [{journal.KINDS[p.kind]}] {p.message}")
    print("журнал цел" if not problems else f"целостность нарушена: {len(problems)}")
    if problems:
        sys.exit(1)


def cmd_import1c(settings, args):
    repo = repo_for(settings)
    for what, default, reader, action in (
            ("справочник оборудования", exchange.DEVICES_FILE, exchange.read_devices, service.import_devices),
            ("сотрудники", exchange.USERS_FILE, exchange.read_users, service.import_users)):
        path = Path(getattr(args, "devices" if reader is exchange.read_devices else "users")
                    or Path(settings.exchange_dir) / default)
        if not path.exists():
            log.warning("%s: файла %s нет - пропущено", what, path)
            continue
        added, updated, rejected = action(reader(path.read_text(encoding="utf-8-sig")), repo)
        log.info("%s (%s): добавлено %s, обновлено %s, отклонено %s", what, path.name, added, updated, len(rejected))
        for line_no, reason in rejected:
            log.info("  строка %s: %s", line_no, reason)


def cmd_export1c(settings, args):
    path = Path(args.file or Path(settings.exchange_dir) / exchange.RESULTS_FILE)
    rows = reports.results_for_1c(repo_for(settings), ZoneInfo(settings.timezone))
    path.write_text(exchange.write_results(rows), encoding="utf-8")
    ver = next((r["Проверка"] for r in rows if r["Проверка"]), 0)
    log.info("итоги проверки %s: %s устройств -> %s", ver, len(rows), path)


def cmd_report(settings, args):
    tz = ZoneInfo(settings.timezone)
    repo = repo_for(settings)
    rows = repo.summary()
    print(f"Оборудование: {len(rows)}, записей в журналах: {sum(r['entries'] for r in rows)}")
    vers = repo.verifications(1)
    if vers:
        v = vers[0]
        print(f"Последняя проверка №{v['id']} ({reports.local(v['started_at'], tz):%d.%m.%Y %H:%M}): журналов "
              f"{v['devices']}, нарушена целостность {v['broken']}, нарушений {v['problems']}")
    print(f"\n  {'Код':<7} {'Записей':>7}  {'Последняя запись':<19}  Целостность")
    for r in rows:
        verdict = VERDICTS.get(r["verdict"], "не проверялся") if r["verdict"] else "не проверялся"
        print(f"  {r['code']:<7} {r['entries']:>7}  {(r['last_ts'] or '-').replace('T', ' '):<19}  {verdict}")
    today = service.local_now(settings.timezone).date()
    activity = repo.activity((today - timedelta(days=30)).isoformat(), today.isoformat())
    print("\nЗаписи за 30 дней по видам действий:")
    print(f"  {'Код':<7} " + " ".join(f"{v:>18}" for v in ACTIONS.values()))
    for r in activity:
        print(f"  {r['code']:<7} " + " ".join(f"{r[a] or 0:>18}" for a in ACTIONS))
    rejected = Counter(reports.rejected_totals(repo.rejected(100000)))
    print("\nОтклонено записей: " + (", ".join(f"{k.lower()} {v}" for k, v in rejected.most_common()) or "нет"))


def cmd_serve(settings, args):
    import uvicorn

    uvicorn.run("app.server:app", host="0.0.0.0", port=args.port, log_level="info")


def main(argv=None):
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="python -m app.main",
                                     description="Контроль целостности журналов событий оборудования")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    p = sub.add_parser("simulate")
    p.add_argument("--count", type=int, default=400)
    p.add_argument("--seed", type=int, default=17)
    p.add_argument("--if-empty", action="store_true", help="только если журналы пусты")
    p = sub.add_parser("verify")
    p.add_argument("--device", action="append", help="код устройства (можно несколько раз)")
    p.add_argument("--strict", action="store_true", help="код возврата 1, если целостность нарушена")
    p = sub.add_parser("export-journal")
    p.add_argument("device")
    p.add_argument("--file")
    p = sub.add_parser("verify-file")
    p.add_argument("file")
    p.add_argument("--device", required=True)
    p = sub.add_parser("import1c")
    p.add_argument("--devices", help="справочник оборудования (по умолчанию exchange/" + exchange.DEVICES_FILE + ")")
    p.add_argument("--users", help="сотрудники (по умолчанию exchange/" + exchange.USERS_FILE + ")")
    p = sub.add_parser("export1c")
    p.add_argument("--file")
    sub.add_parser("report")
    p = sub.add_parser("serve")
    p.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    {"init": cmd_init, "simulate": cmd_simulate, "verify": cmd_verify, "export-journal": cmd_export_journal,
     "verify-file": cmd_verify_file, "import1c": cmd_import1c, "export1c": cmd_export1c, "report": cmd_report,
     "serve": cmd_serve}[args.cmd](settings, args)


if __name__ == "__main__":
    main()
