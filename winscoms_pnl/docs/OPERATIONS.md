# Управление приложением (шпаргалка)

Все команды — на сервере, из папки с `docker-compose.yml`:
```bash
cd /root/projects/winscoms_pnl/winscoms_pnl
```
Сервисы compose: `db` (PostgreSQL), `backend` (API), `worker` (загрузки WB/Ozon и ежедневный планировщик), `frontend`, `proxy` (nginx, порт `127.0.0.1:8091`).

## Перезапуск

| Задача | Команда |
|---|---|
| **Обновить до новой версии с пересборкой** (миграции, бэкап БД, проверка, откат при сбое) — основной способ | `bash deploy/scripts/deploy.sh` |
| Просто перезапустить без пересборки | `docker compose restart` |
| Перезапустить один сервис | `docker compose restart backend` · `worker` · `frontend` · `proxy` |
| Перезапустить после смены `.env` (restart НЕ перечитывает `.env`) | `docker compose up -d --force-recreate backend worker` |
| Остановить / запустить всё | `docker compose stop` / `docker compose up -d --no-build` |
| Перезапустить автодеплой | `sudo systemctl restart winscoms-autodeploy` |
| Перезапуск сервера | `sudo reboot` — контейнеры поднимутся сами (`restart: unless-stopped`) |

**Никогда** не выполняйте `docker compose down -v` (удалит базу) и `git clean -fdx` (удалит `.env`).

После перезапуска проверьте:
```bash
docker compose ps                                       # все сервисы Up/healthy
curl -s http://127.0.0.1:8091/api/v1/health/ready      # {"status":"ok","database":"up"}
```

## Автоматический деплой из GitHub
Любое изменение в ветке `winscoms/main` (пуш или слияние PR) запускает workflow **Deploy to VPS** (`.github/workflows/deploy.yml`): он заходит на сервер по SSH,
обновляет код (`git reset --hard origin/winscoms/main`) и запускает `deploy/scripts/deploy.sh` (бэкап БД → миграции → пересборка → перезапуск → проверка → откат при сбое).
Результат виден во вкладке **Actions** репозитория; при неудаче шаг красный, предыдущая версия продолжает работать. Запустить вручную: Actions → Deploy to VPS → Run workflow.

Что должно быть настроено один раз (Settings → Secrets and variables → Actions, окружение `production`): `VPS_HOST`, `VPS_USER`, `VPS_SSH_KEY`.
На сервере `/root/projects/winscoms_pnl` — git-репозиторий с доступом на чтение, `.env` лежит в `winscoms_pnl/` (в git его нет).
Сервис `winscoms-autodeploy` (слежение за файлами) можно оставить: параллельный запуск блокируется. Если не нужен — `sudo systemctl disable --now winscoms-autodeploy`.

## Как доставить новую версию на сервер
Сервер берёт код из ветки `winscoms/main` (GitHub Actions делает `git reset --hard origin/winscoms/main`, затем автодеплой пересобирает приложение).
Изменения из ветки `claude/charming-volta-xbewiy` попадут на сервер после слияния в `winscoms/main`. Вручную:
```bash
git fetch origin && git checkout winscoms/main && git merge origin/claude/charming-volta-xbewiy && git push origin winscoms/main
```
Через 30–60 с автодеплой соберёт образы, выполнит миграции (бэкап БД в `~/backups/` делается автоматически) и перезапустит `backend` и `worker`.
Можно не ждать и сразу запустить `bash deploy/scripts/deploy.sh`.

## Логи и диагностика
```bash
docker compose ps
docker compose logs -f --tail=100 backend      # ошибки API (у ошибок 5xx в ответе есть код запроса X-Request-ID)
docker compose logs -f --tail=100 worker       # синхронизации; логгеры winscoms.ozon, winscoms.ozon.policy, winscoms.sync
journalctl -u winscoms-autodeploy -f           # автодеплой
docker compose logs --tail=50 proxy db
```
Полезно искать в логах worker: `ozon mode switched` (смена режима premium/base), `ozon retry` (повторы 429/5xx), `sync step failed`, `ozon month replaced by daily data`.

## Загрузка данных (синхронизация)
- **Автоимпорт:** при первом добавлении ключа (WB и Ozon) сразу ставится в очередь загрузка за последние 3 месяца; дальше — ежедневное обновление после 06:00 МСК. Если первичная загрузка не завершилась успешно, она повторяется при ближайшем ежедневном запуске.
- Автоматически: раз в сутки после 06:00 МСК worker создаёт задание на каждый магазин. Ozon: 3 последних полных месяца + 3 дня по дням; WB: окно 7 дней.
- Вручную: «Подключения» → «Загрузить за 3 месяца»; при ошибке — «Повторить» в истории загрузок.
- Режим Ozon (Premium / Базовый) и статус последней загрузки видны в карточке магазина.
- Статус «Нужен новый токен» — ключ отклонён (401): «Заменить ключ». Ключ проверяется перед сохранением.
- Задание «зависло»: `docker compose restart worker` — задание продолжится с последнего чекпоинта, дублей не будет.
- Посмотреть задания в БД:
  ```bash
  docker compose exec db sh -c 'psql -U "$POSTGRES_USER" "$POSTGRES_DB" -c "select kind,status,mode,error_code,created_at from sync_jobs order by created_at desc limit 10"'
  ```
  (под RLS без контекста организации таблицы пусты — запрос от владельца БД `POSTGRES_USER` видит всё.)

## Администрирование
```bash
docker compose exec backend python -m app.cli create-admin --email you@example.com   # суперадминистратор
docker compose exec backend alembic current                                          # версия миграций (ожидается 0006)
docker compose exec backend alembic upgrade head                                     # применить миграции вручную
```
Пользователей и организации создаёт суперадминистратор в разделе «Администрирование».

## Бэкап и восстановление
```bash
mkdir -p ~/backups && docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' | gzip > ~/backups/winscoms_$(date +%F_%H%M).sql.gz
```
**Ежедневный бэкап:** `deploy/scripts/backup.sh` (таймер `winscoms-backup.timer` ставится `install-systemd.sh`; на уже работающем сервере выполните его один раз повторно). Хранятся последние 14 ежедневных копий и 10 копий перед миграциями (`pre-migration_*`); для копии вне сервера задайте `OFFSITE_DIR`. Раз в квартал проверяйте восстановление на тестовой БД.

Перед каждой миграцией `deploy.sh` делает бэкап сам (`~/backups/pre-migration_*.sql.gz`). Храните `ENCRYPTION_KEYS` из `.env` отдельно: без него сохранённые ключи магазинов не расшифровать.

### Копия бэкапа вне сервера (обязательно)
Бэкап на том же VPS не спасает от потери самого сервера. В `backup.sh` (запускается таймером) поддержаны три назначения; задайте нужное в окружении таймера (`systemctl edit winscoms-backup.service` → `Environment=`):
- `OFFSITE_RCLONE=remote:bucket/winscoms` — **рекомендуется**: S3-совместимое хранилище (Yandex Object Storage, Selectel, Backblaze B2 и т. п.) через `rclone`; независимо от VPS, стоит копейки; включите шифрование (`rclone crypt`), т. к. в дампе данные клиентов;
- `OFFSITE_RSYNC=user@host:/path/` — второй VPS по SSH (ключ без пароля);
- `OFFSITE_DIR=/mnt/disk` — подключённый диск (не тот же физический диск, что у БД).
Если копия вне сервера не удалась, скрипт завершается с кодом 3 (локальный бэкап при этом сохранён).

**Проверка восстановления** (раз в месяц и после настройки): `bash deploy/scripts/restore-test.sh` — разворачивает последний бэкап во временном контейнере, проверяет ключевые таблицы и версию миграции, боевую БД не трогает.

## Оповещения о сбоях загрузки
Воркер раз в `ALERT_CHECK_MINUTES` (15) ищет проблемы: ключ магазина недействителен; `ALERT_FAILED_JOBS` (3) загрузки подряд с ошибкой; данные старше `ALERT_STALE_HOURS` (48 ч). Сообщение уходит в Telegram (`ALERT_TELEGRAM_TOKEN` + `ALERT_TELEGRAM_CHAT_ID`) и/или на `ALERT_WEBHOOK_URL` (JSON `{"text": ...}`), повтор того же сообщения — не чаще раза в сутки; без настроек пишется только в лог (`level=WARNING, alert`). После изменения: `docker compose up -d --force-recreate worker`.

## Проверка перед выкладкой
Workflow `ci.yml` (pytest с PostgreSQL, tsc, vitest, сборка фронтенда) запускается на каждый push в ветки и PR; `deploy.yml` вызывает его перед выкладкой, и при красных тестах деплоя нет. Рекомендуется в настройках репозитория включить защиту ветки `winscoms/main` с обязательной проверкой CI.

## Откат
- Автоматически: если новая версия не прошла `/health/ready`, `deploy.sh` возвращает предыдущие образы.
- Вручную:
  ```bash
  docker tag winscoms_pnl-backend:previous winscoms_pnl-backend:latest
  docker tag winscoms_pnl-frontend:previous winscoms_pnl-frontend:latest
  docker compose up -d --no-build
  ```
- Миграцию `0006` откатывает `alembic downgrade 0005` (только вместе с откатом кода).

## Настройки загрузки Ozon (`.env` → переменные `OZON_*`, необязательно)
`OZON_FULL_MONTHS=3`, `OZON_INITIAL_DAILY_DAYS=30`, `OZON_UPDATE_DAILY_DAYS=3`, `OZON_DAILY_RETENTION_DAYS=90`, `OZON_RETRY_ATTEMPTS=4`, `OZON_MIN_INTERVAL_SECONDS=0.4`, `OZON_REALIZATION_API=new` (или `legacy` — прежние методы до 17.01.2027), `OZON_REPORT_POLL_SECONDS=2`, `OZON_REPORT_POLL_ATTEMPTS=15`.
После изменения: `docker compose up -d --force-recreate backend worker`.

## Интерфейс
- Левое меню: кнопка «‹‹» в шапке сворачивает его до иконок (запоминается в браузере); на телефоне — кнопка «☰».
- P&L: вкладки Wildberries / Ozon переключают отчёты; у каждого маркетплейса своя структура. Нажатие на название строки показывает, из чего она сложена.
- Дашборд: выбор периода и маркетплейса в правом верхнем углу.

## Внешнее хранилище копий в интерфейсе (заглушка)
«Администрирование → Резервные копии»: суперадмин сохраняет тип хранилища (S3-совместимое, SFTP, rsync), адрес, бакет/папку и ключи доступа. Ключи хранятся зашифрованно (`backup_settings`, миграция 0028) и наружу не отдаются. Пока это только настройки: фактическую отправку копий делает серверный скрипт `deploy/scripts/backup.sh` по `OFFSITE_*` (см. выше); подключение скрипта к сохранённым настройкам — следующий шаг.

## Диагностика магазинов (Логи → Магазины)
По каждому магазину: состояние (ключ, последняя загрузка), последняя успешная загрузка, число успешных/ошибочных загрузок за 7 дней, дата последних данных и отставание, число дней с данными за последние 30. «Проблема» — ключ недействителен, последняя загрузка с ошибкой, ≥ `ALERT_FAILED_JOBS` ошибок за 7 дней, данных нет или они старше `ALERT_STALE_HOURS`. Те же условия использует оповещение в Telegram. `GET /admin/logs/stores[?organization_id]`.
