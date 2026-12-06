"""Ворота качества пайплайна: то, что не проверяют flake8 и pytest. Только стандартная библиотека.

  1. все зависимости закреплены точной версией (==);
  2. в репозитории нет секретов и производных файлов (.env, резервных копий, баз 1С, ключей);
  3. в .env.example - только заглушки, не настоящие пароль и ключ;
  4. у каждого модуля app/ есть описание (docstring);
  5. покрытие тестами не ниже порога (по coverage.xml), тестов не меньше минимума (по отчёту JUnit).

Запуск: python scripts/quality_gate.py [--coverage coverage.xml --min-coverage 85]
                                      [--junit report-unit.xml --min-tests 10]
Код возврата 1, если хоть одна проверка не прошла - этап пайплайна красный.
"""
import argparse
import ast
import fnmatch
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN = (".env", "*.bak", "*.1CD", "*.pem", "*.key", "id_rsa*", "*.sqlite")


def tracked_files():
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
        return out.splitlines()
    except (OSError, subprocess.CalledProcessError):
        return [str(p.relative_to(ROOT)) for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts]


def check_pinned(path=ROOT / "requirements.txt"):
    bad = [line for line in path.read_text(encoding="utf-8").splitlines()
           if line.strip() and not line.startswith("#") and "==" not in line]
    return [f"зависимость без точной версии: {x}" for x in bad]


def check_forbidden(files):
    return [f"в репозитории файл, которого там быть не должно: {f}" for f in files
            if any(fnmatch.fnmatch(Path(f).name, mask) for mask in FORBIDDEN)]


def check_env_example(path=ROOT / ".env.example"):
    values = dict(line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines()
                  if "=" in line and not line.startswith("#"))
    problems = []
    if "change-me" not in values.get("JOURNAL_KEY", "").lower():
        problems.append(".env.example: JOURNAL_KEY похож на настоящий ключ - оставьте заглушку change-me-...")
    if "changeme" not in values.get("DB_PASSWORD", "").lower():
        problems.append(".env.example: DB_PASSWORD похож на настоящий пароль - оставьте заглушку ChangeMe_...")
    return problems


def check_docstrings(package=ROOT / "app"):
    return [f"нет описания модуля: {p.relative_to(ROOT)}" for p in sorted(package.glob("*.py"))
            if not ast.get_docstring(ast.parse(p.read_text(encoding="utf-8")))]


def check_coverage(path, minimum):
    rate = float(ET.parse(path).getroot().get("line-rate")) * 100
    print(f"  покрытие тестами: {rate:.1f}% (порог {minimum}%)")
    return [] if rate >= minimum else [f"покрытие {rate:.1f}% ниже порога {minimum}%"]


def check_tests(path, minimum):
    root = ET.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    total = sum(int(s.get("tests", 0)) for s in suites)
    failed = sum(int(s.get("failures", 0)) + int(s.get("errors", 0)) for s in suites)
    print(f"  тестов в отчёте: {total}, упало: {failed} (минимум {minimum})")
    problems = [] if total >= minimum else [f"тестов {total}, нужно не меньше {minimum}"]
    return problems + ([f"упавших тестов: {failed}"] if failed else [])


def main(argv=None):
    parser = argparse.ArgumentParser(description="Ворота качества")
    parser.add_argument("--coverage")
    parser.add_argument("--min-coverage", type=float, default=85)
    parser.add_argument("--junit")
    parser.add_argument("--min-tests", type=int, default=10)
    args = parser.parse_args(argv)
    checks = [("зависимости закреплены", check_pinned()),
              ("нет секретов и мусора в репозитории", check_forbidden(tracked_files())),
              (".env.example без настоящих значений", check_env_example()),
              ("у модулей есть описание", check_docstrings())]
    if args.coverage:
        checks.append(("покрытие тестами", check_coverage(args.coverage, args.min_coverage)))
    if args.junit:
        checks.append(("число тестов", check_tests(args.junit, args.min_tests)))
    failed = 0
    for title, problems in checks:
        print(("ok    " if not problems else "FAIL  ") + title)
        for p in problems:
            print("      - " + p)
        failed += bool(problems)
    print("ворота качества пройдены" if not failed else f"ворота качества НЕ пройдены: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
