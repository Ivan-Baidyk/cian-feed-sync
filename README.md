# cian-feed-sync

Сервис, который периодически читает Google-таблицу и синхронизирует её в PostgreSQL.
Данные в БД служат единым источником для дальнейшей генерации XML-фидов площадок
недвижимости (Циан, Яндекс, Авито и др.).

## Что делает

- читает лист Google Sheets через отдельный сервис `sheets-proxy`
  (учётные данные Google в этом приложении не хранятся);
- нормализует «человеческий» формат ячеек (`12 999 675₽`, `87,1`, `Да `, `5%`);
- валидирует строки, ошибки пишет в журнал, не роняя весь прогон;
- идемпотентно пишет в PostgreSQL (upsert по `external_id`, хэш строки — неизменённые пропускаются);
- запускается по расписанию (по умолчанию каждые 15 минут) и по HTTP;
- ведёт журнал прогонов, ошибок по строкам и историю изменения цен;
- опционально пишет статусы синка обратно в лист «Синк».

## Архитектура

```
Google Sheets ── HTTPS ──► sheets-proxy ── HTTP ──► cian-sync ──► PostgreSQL
(сервисный аккаунт,        (отдельный сервис,       (это приложение:
 прокси / VPN)              см. docs/PROXY.md)       нормализация, валидация,
                                                      планировщик, API)
```

- `sheets-proxy` — отдельный компонент, единственный, у кого есть доступ в Google.
  Настройка прокси/сервисного аккаунта описана в [docs/PROXY.md](docs/PROXY.md)
  и в каталоге [deploy/sheets-proxy](deploy/sheets-proxy).
- `cian-sync` — этот сервис: FastAPI + asyncio-планировщик + psycopg.

## Быстрый старт

1. Подготовить PostgreSQL и применить миграции из `sql/` по порядку:

   ```bash
   psql "$DATABASE_URL" -f sql/001_schema.sql
   psql "$DATABASE_URL" -f sql/002_feed_parity.sql
   psql "$DATABASE_URL" -f sql/003_relax_checks.sql
   psql "$DATABASE_URL" -f sql/004_full_sheet_coverage.sql
   ```

2. Поднять `sheets-proxy` и настроить доступ к Google — см. [docs/PROXY.md](docs/PROXY.md).

3. Скопировать пример маппинга и заполнить своими значениями:

   ```bash
   cp app/mapping.example.json app/mapping.json
   ```

   В `mapping.json` укажите ID ЖК/дома в Циан, название, адрес, телефон отдела продаж
   и при необходимости поправьте заголовки колонок под свой лист.

4. Создать `.env` (см. `.env.example`), заполнить `DATABASE_URL`, `SPREADSHEET_ID`,
   `SHEETS_API_KEY` (ключ самого `sheets-proxy`), `APP_API_KEY`.

5. Запустить:

   ```bash
   docker compose up -d --build
   curl -s http://127.0.0.1:8010/health
   curl -s -X POST -H "X-API-Key: $APP_API_KEY" http://127.0.0.1:8010/sync
   curl -s -H "X-API-Key: $APP_API_KEY" http://127.0.0.1:8010/runs
   ```

## Конфигурация

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `DATABASE_URL` | — | строка подключения PostgreSQL |
| `SHEETS_PROXY_URL` | `http://sheets-proxy:5000` | адрес `sheets-proxy` |
| `SHEETS_API_KEY` | — | ключ `X-API-Key` для `sheets-proxy` |
| `SPREADSHEET_ID` | — | ID таблицы Google Sheets |
| `SHEET_NAME` | `Прайс с индикаторами` | имя листа |
| `APP_API_KEY` | — | ключ для `/sync` и `/runs` |
| `SYNC_INTERVAL_MINUTES` | `15` | интервал планировщика; `0` — выключить |
| `SYNC_ON_START` | `1` | прогнать синк сразу после старта |
| `MAX_ERRORS_RATIO` | `0.2` | доля ошибок, после которой прогон считается `failed` |
| `REQUEST_TIMEOUT` | `60` | таймаут запросов |

Секреты и рабочие настройки в репозиторий не коммитятся (см. `.gitignore`):
`.env`, `app/mapping.json`, `app/legacy_map.json`, `secrets/`.

## API

| Метод | Путь | Описание |
|---|---|---|
| GET | `/health` | состояние БД, прокси и планировщика, последний прогон |
| POST | `/sync` | запустить синк (заголовок `X-API-Key`), `?writeback=true` — записать статусы в лист |
| GET | `/runs?limit=20` | журнал прогонов |

## Как устроен прогон

1. `pg_try_advisory_lock('cian_sync')` — параллельный прогон не стартует.
2. `sync_runs` → `running`.
3. Чтение листа одним запросом через `sheets-proxy`.
4. Нормализация, валидация, `sha256` строки.
5. Если хэш в `sheet_row_map` не изменился — строка пропускается.
6. Иначе upsert объекта, цен, особенностей и параметров дома.
7. Ошибки строк — в `sync_row_errors`, статус прогона `partial`/`failed`.

## Структура

```
app/
  main.py           FastAPI + планировщик
  config.py         настройки из env
  sheets_client.py  HTTP-клиент sheets-proxy
  normalize.py      разбор чисел, флагов, статусов
  validate.py       UnitRecord, валидация, разбор колонок дома
  repo.py           PostgreSQL: upsert, цены, особенности, журнал
  sync_service.py   сценарий прогона
  sql_emitter.py    генерация идемпотентного SQL (CLI/отладка)
  cli.py            report / load
  mapping.example.json  шаблон маппинга колонок
sql/                миграции схемы cian
tests/              тесты нормализации и валидации
docs/PROXY.md       как настроить доступ к Google (прокси/VPN)
deploy/sheets-proxy пример compose и .env для sheets-proxy
```

## Тесты

```bash
python -m unittest discover -s tests -t .
```

Тесты, требующие CSV-выгрузку листа, пропускаются, если файл не найден.
Путь можно задать переменной `PRICE_CSV` (по умолчанию `tests/fixtures/price.csv`).

## Безопасность

- Сервисный аккаунт Google и ключи лежат только в `sheets-proxy` (секреты не в git).
- В этом приложении хранятся только адрес прокси, ключ API и строка подключения к БД.
- Скрипт Google-таблицы не должен быть публичным: доступ выдаётся сервисному аккаунту.
- Регулярно перевыпускайте ключи сервисного аккаунта и ключ `API_KEY` прокси.

## Лицензия

MIT (см. `LICENSE`).
