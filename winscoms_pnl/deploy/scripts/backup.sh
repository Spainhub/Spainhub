#!/usr/bin/env bash
# Ежедневный бэкап БД: ~/backups/daily_ГГГГ-ММ-ДД.sql.gz, хранятся последние KEEP (по умолчанию 14); копии pre-migration_* — последние PRE_KEEP (10).
# Копию нужно хранить и вне сервера: задайте OFFSITE_DIR (смонтированный диск / rclone-точка) — файл будет скопирован туда же.
set -euo pipefail
APP_DIR="${APP_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
KEEP="${KEEP:-14}"
PRE_KEEP="${PRE_KEEP:-10}"          # копии перед миграциями (делает deploy.sh) тоже не копятся бесконечно
DIR="${BACKUP_DIR:-$HOME/backups}"
cd "$APP_DIR"
mkdir -p "$DIR"
F="$DIR/daily_$(date +%F).sql.gz"
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' | gzip > "$F.tmp" || { rm -f "$F.tmp"; echo "ERROR: бэкап не создан" >&2; exit 2; }
[ -s "$F.tmp" ] && gzip -t "$F.tmp" || { rm -f "$F.tmp"; echo "ERROR: бэкап пуст или повреждён" >&2; exit 2; }
mv "$F.tmp" "$F"
ls -1t "$DIR"/daily_*.sql.gz 2>/dev/null | tail -n +"$((KEEP + 1))" | xargs -r rm -f
ls -1t "$DIR"/pre-migration_*.sql.gz 2>/dev/null | tail -n +"$((PRE_KEEP + 1))" | xargs -r rm -f
# Копии вне сервера (любая комбинация; сбой копии = код 3, локальный бэкап при этом сохранён):
#   OFFSITE_DIR=/mnt/disk            — смонтированный диск
#   OFFSITE_RSYNC=user@host:/path/   — другой VPS по SSH (ключ без пароля у пользователя, от которого идёт таймер)
#   OFFSITE_RCLONE=remote:bucket/dir — S3-совместимое хранилище через rclone (предпочтительно: независимо от VPS и провайдера)
RC=0
[ -n "${OFFSITE_DIR:-}" ] && { { mkdir -p "$OFFSITE_DIR" && cp "$F" "$OFFSITE_DIR/"; } || { echo "ERROR: OFFSITE_DIR" >&2; RC=3; }; }
[ -n "${OFFSITE_RSYNC:-}" ] && { rsync -a "$F" "$OFFSITE_RSYNC" || { echo "ERROR: OFFSITE_RSYNC" >&2; RC=3; }; }
[ -n "${OFFSITE_RCLONE:-}" ] && { rclone copy "$F" "$OFFSITE_RCLONE" || { echo "ERROR: OFFSITE_RCLONE" >&2; RC=3; }; }
echo "OK: $F ($(du -h "$F" | cut -f1))"
exit $RC
