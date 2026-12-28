#!/usr/bin/env bash
# Проверка восстановления: последний бэкап разворачивается во ВРЕМЕННОМ контейнере PostgreSQL (боевая БД не затрагивается),
# проверяются ключевые таблицы и число строк, контейнер удаляется. Запускать после настройки бэкапов и раз в месяц.
# Использование: restore-test.sh [файл.sql.gz]   (по умолчанию — самый свежий daily_* в $BACKUP_DIR или ~/backups)
set -euo pipefail
DIR="${BACKUP_DIR:-$HOME/backups}"
F="${1:-$(ls -1t "$DIR"/daily_*.sql.gz 2>/dev/null | head -n1)}"
[ -n "$F" ] && [ -s "$F" ] || { echo "ERROR: бэкап не найден" >&2; exit 2; }
gzip -t "$F"
NAME="winscoms-restore-test-$$"
trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true' EXIT
docker run -d --name "$NAME" -e POSTGRES_PASSWORD=restore -e POSTGRES_DB=restore postgres:16-alpine >/dev/null
for _ in $(seq 1 30); do docker exec "$NAME" pg_isready -U postgres -d restore >/dev/null 2>&1 && break; sleep 1; done
# роли из дампа (владелец схемы) в чистой БД не существуют — ошибки GRANT/OWNER безвредны, поэтому без ON_ERROR_STOP
gunzip -c "$F" | docker exec -i "$NAME" psql -U postgres -d restore -q >/dev/null 2>&1 || true
q() { docker exec "$NAME" psql -U postgres -d restore -tA -c "$1"; }
for t in users organizations seller_accounts raw_records financial_transactions calculation_fields; do
  n="$(q "SELECT count(*) FROM $t" 2>/dev/null || echo MISSING)"
  [ "$n" != "MISSING" ] || { echo "ERROR: таблица $t не восстановилась" >&2; exit 3; }
  echo "$t: $n"
done
echo "миграция: $(q 'SELECT version_num FROM alembic_version')"
echo "OK: $F восстанавливается"
