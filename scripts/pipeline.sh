#!/bin/sh
# Тот же пайплайн, что в .github/workflows/ci.yml, но на своём компьютере (если раннера нет).
# Этапы: 1) качество кода  2) тесты без базы + покрытие  3) тесты на SQL Server  4) сборка и артефакты.
# Все артефакты - в папке dist/. Запуск из корня проекта: sh scripts/pipeline.sh
set -e
cd "$(dirname "$0")/.."
VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' app/__init__.py)
COMMIT=$(git rev-parse --short HEAD 2>/dev/null || echo local)
rm -rf dist && mkdir -p dist
# разовая команда в контейнере приложения, без базы; dist/ проекта виден внутри
run() { docker compose run --rm --no-deps -e DB_HOST= -v "$(pwd)/dist:/srv/dist" app "$@"; }

echo "== 1/4 Качество кода: flake8 и ворота качества"
docker compose build -q app
run sh -c "flake8 app tests --tee --output-file=dist/flake8.txt && echo 'flake8: замечаний нет'"
python3 scripts/quality_gate.py

echo "== 2/4 Тесты без базы, покрытие"
run pytest -q -p no:cacheprovider --junitxml=dist/report-unit.xml --cov=app --cov-report=term \
  --cov-report=xml:dist/coverage.xml --cov-report=html:dist/htmlcov --cov-fail-under=85
python3 scripts/quality_gate.py --coverage dist/coverage.xml --junit dist/report-unit.xml | tail -3

echo "== 3/4 Все тесты на SQL Server"
docker compose up -d --wait db
docker compose --profile test run --rm -v "$(pwd)/dist:/srv/dist" test \
  pytest -q -p no:cacheprovider --junitxml=dist/report-integration.xml

echo "== 4/4 Сборка и артефакты"
docker build -q --build-arg VERSION="$VERSION" --build-arg COMMIT="$COMMIT" -t "logguard:$VERSION" . >/dev/null
docker save "logguard:$VERSION" | gzip > "dist/logguard-image-$VERSION.tar.gz"
git archive --format=zip -o "dist/logguard-$VERSION-src.zip" HEAD
cat > dist/build-info.json <<JSON
{"name": "logguard", "version": "$VERSION", "commit": "$COMMIT", "built_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
 "tests_unit": "report-unit.xml", "tests_integration": "report-integration.xml", "coverage": "coverage.xml"}
JSON
(cd dist && shasum -a 256 logguard-* build-info.json coverage.xml report-*.xml > SHA256SUMS)
(cd dist && shasum -a 256 -c SHA256SUMS)
echo "== Артефакты (dist/):"
ls -lh dist | tail -n +2
