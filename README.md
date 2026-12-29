# cian-feed-sync

Сервис, который периодически читает Google-таблицу и синхронизирует её в PostgreSQL.
База служит единым источником данных для XML-фидов площадок недвижимости
(Циан, Яндекс, Авито и др.).

## Возможности

- чтение листа Google Sheets через отдельный `sheets-proxy` — учётные данные Google
  в этом приложении не хранятся;
- нормализация «человеческих» ячеек: `12 999 675₽`, `87,1`, `Да `, `5%`, `2 очередь`;
- валидация строк: ошибки не роняют весь прогон, попадают в журнал;
- идемпотентная запись в PostgreSQL: upsert по `external_id`, неизменённые строки
  пропускаются по `sha256`;
- запуск по расписанию (по умолчанию каждые 15 минут) и вручную через HTTP API;
- журнал прогонов, ошибки по строкам, история изменения цен;
- полное покрытие листа «Прайс с индикаторами»: цены, надбавки за отделку, акции,
  особенности квартир, параметры дома (см. [docs/SHEET.md](docs/SHEET.md));
- автоматическая сборка фидов Циан (квартиры и коммерция), Яндекса (квартиры и
  коммерция), Авито (квартиры и коммерция), ДомКлик, ДОМ.РФ и CSV-таблицы из БД
  после каждого синка, с проверками и атомарной записью (см.
  [docs/FEEDS.md](docs/FEEDS.md));
- опциональная запись статусов синка обратно в лист «Синк».

## Архитектура

```
Google Sheets ── HTTPS ──► sheets-proxy ── HTTP ──► cian-sync ──► PostgreSQL
(сервисный аккаунт,        (отдельный сервис,       (это приложение:
 прокси / VPN)              см. docs/PROXY.md)       нормализация, валидация,
                                                      планировщик, API)
```

- `sheets-proxy` — единственный компонент с доступом в Google. Настраивается отдельно:
  [docs/PROXY.md](docs/PROXY.md), примеры — [deploy/sheets-proxy](deploy/sheets-proxy).
- `cian-sync` — FastAPI + asyncio-планировщик + psycopg.

## Требования

- Linux-сервер (например, Ubuntu 22.04/24.04), 2 vCPU, 2–4 ГБ RAM, 20 ГБ диска.
- Docker Engine 24+ и Docker Compose v2.
- PostgreSQL 16 (схема `cian`), доступный с сервера.
- Запущенный `sheets-proxy` с доступом к Google и нужной таблице.

## Установка одной командой

```bash
git clone https://github.com/Ivan-Baidyk/cian-feed-sync.git
cd cian-feed-sync
./install.sh
```

Установщик:

1. создаёт `.env` из `.env.example` и спрашивает строку подключения к PostgreSQL,
   ID таблицы, ключ `sheets-proxy`, имя листа, docker-сеть и интервал синка;
2. генерирует `APP_API_KEY`;
3. создаёт `app/mapping.json` из шаблона и спрашивает ID/название ЖК и дома,
   адрес и телефон (можно поправить позже вручную);
4. применяет миграции `sql/001…011` (через `psql`, а если его нет — через контейнер
   `postgres:16-alpine`);
5. создаёт docker-сеть, если её нет;
6. собирает и запускает `cian-sync`, проверяет `/health` и предлагает сразу
   выполнить первый синк.

Полезные флаги:

| Флаг | Назначение |
|---|---|
| `--non-interactive` | не задавать вопросов, взять готовый `.env` и маппинг |
| `--skip-migrations` | не применять SQL-миграции |
| `--no-start` | только подготовить конфигурацию, не запускать контейнер |

Повторный запуск безопасен: существующие `.env` и `mapping.json` не перезаписываются
(кроме значений, которые вы вводите).

## Ручная установка

```bash
cp .env.example .env                     # заполнить и chmod 600
cp app/mapping.example.json app/mapping.json   # указать свои ID/названия/телефон

for f in sql/001_schema.sql sql/002_feed_parity.sql sql/003_relax_checks.sql sql/004_full_sheet_coverage.sql sql/005_feed_source_of_truth.sql sql/006_site_data.sql sql/007_sale_types.sql sql/008_cian_feed.sql; do
  psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f "$f"
done

docker compose up -d --build
curl -s http://127.0.0.1:8010/health
curl -s -X POST -H "X-API-Key: $APP_API_KEY" http://127.0.0.1:8010/sync
curl -s -H "X-API-Key: $APP_API_KEY" http://127.0.0.1:8010/runs
```

## Настройка листа и маппинга

Колонки сопоставляются по заголовкам, а не по номеру. Полный список колонок и
правила — в [docs/SHEET.md](docs/SHEET.md). Коротко:

- одна строка = один объект; первая строка — заголовки;
- обязательны `Квартира №`, `Этаж`, `Комнат`, `Площадь, м2`, `Статус`, `Стоимость`;
- `app/legacy_map.json` (необязателен) — сопоставление «номер квартиры → внешний ID»,
  иначе ID генерируется по шаблону `{prefix}{номер}` из `external_id`;
- значения справочников (статусы, отделка, паркинг, материал) задаются в `mapping.json`.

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
| `MAX_ERRORS_RATIO` | `0.2` | доля ошибок, после которой прогон `failed` |
| `REQUEST_TIMEOUT` | `60` | таймаут запросов |
| `SHARED_NETWORK` | `global-proxy-network` | общая docker-сеть с `sheets-proxy` |
| `APP_PORT` | `8010` | локальный порт API (только 127.0.0.1) |
| `FEED_ENABLED` | `0` | собирать XML-фид после синка/по расписанию |
| `FEED_TARGET_CODE` | `cian` | целевой код для операций по умолчанию |
| `FEED_ROOT` | `/srv/feeds` | корень, к которому добавляется `url_path` из `cian.feed_targets` |
| `FEED_OUTPUT_PATH` | `/srv/feeds/cian/river-house.xml` | запасной путь Циан, если у таргета нет `url_path` |
| `FEED_MIN_OBJECTS` | `1` | минимум объектов; пустой/подозрительно маленький фид не публикуется |
| `FEED_XSD_PATH` | — | необязательный официальный XSD (нужен `lxml`) |
| `FEED_IMAGE_BASE_URL` | — | публичный базовый URL изображений (например `https://feed.company.ru/images`) |
| `FEED_IMAGE_ROOT` | `/srv/feeds/images` | локальный корень зеркала изображений |

## Сборка фидов

При `FEED_ENABLED=1` после каждого синка (и при старте) сервис собирает все
включённые таргеты в каталог `FEED_ROOT` по их `url_path`: Циан (квартиры и
коммерция), Яндекс (квартиры и коммерция), Авито (квартиры и коммерция),
ДомКлик, пустые ДомКлик «готовое жильё» и ДОМ.РФ, CSV-таблицу. Каталог
`/srv/feeds` смонтирован в контейнер (см. `docker-compose.yml`). Ручной запуск:

```bash
# все включённые фиды
curl -s -X POST -H "X-API-Key: $APP_API_KEY" http://127.0.0.1:8010/feed/build
# один таргет
curl -s -X POST -H "X-API-Key: $APP_API_KEY" "http://127.0.0.1:8010/feed/build?target=yandex"
curl -s -H "X-API-Key: $APP_API_KEY" "http://127.0.0.1:8010/feed/preview?target=cian" > /tmp/cian.xml
```

Полный список таргетов, форматов и путей — [docs/FEEDS.md](docs/FEEDS.md).

Изображения для фида докачиваются сервисом `media-mirror` (в том же
`docker-compose.yml`) в `/srv/feeds/images`; ссылки в XML переписываются на
`FEED_IMAGE_BASE_URL`. Если `FEED_IMAGE_BASE_URL` не задан, используются исходные
URL из БД.

Файл пишется атомарно; объекты без медиа и без замапленного SaleType пропускаются
с причиной в логе. Полные правила — [docs/CIAN_FEED.md](docs/CIAN_FEED.md).

## API

| Метод | Путь | Описание |
|---|---|---|
| GET | `/health` | состояние БД, прокси, планировщика; последний прогон и экспорт фида |
| POST | `/sync` | запустить синк (`X-API-Key`); `?writeback=true` — записать статусы в лист «Синк» |
| GET | `/runs?limit=20` | журнал прогонов |
| POST | `/feed/build` | пересобрать все фиды или один (`?target=cian`) (`X-API-Key`) |
| GET | `/feed/preview` | фид в ответе без записи файла (`?target=..., X-API-Key`) |

## Как устроен прогон

1. `pg_try_advisory_lock('cian_sync')` — параллельный прогон не стартует.
2. `sync_runs` → `running`.
3. Чтение листа одним запросом через `sheets-proxy`.
4. Нормализация, валидация, `sha256` строки.
5. Если хэш в `sheet_row_map` не изменился — строка пропускается.
6. Иначе upsert объекта, цен, особенностей и параметров дома.
7. Ошибки строк — в `sync_row_errors`, статус прогона `partial`/`failed`.
8. Если `FEED_ENABLED=1`, после синка пересобирается XML-фид Циан; файл пишется
   атомарно, результат — в `feed_exports`. При ошибке прошлый валидный файл остаётся.

## Обновление

```bash
git pull
./install.sh --non-interactive
```

Миграции применяются повторно (идемпотентны), контейнер пересобирается.
Если менялись SQL-файлы — установщик применит их при запуске.

## Диагностика

| Симптом | Что смотреть |
|---|---|
| `/health` → `sheets_proxy: false` | запущен ли `sheets-proxy`, та же ли docker-сеть, верный `SHEETS_PROXY_URL` |
| прогон `failed` с ошибкой `sheets-proxy 401` | `SHEETS_API_KEY` не совпадает с `API_KEY` в `sheets-proxy` |
| прогон `failed` с `Ответ ... 403` | таблица не расшарена сервисному аккаунту или неверный `SPREADSHEET_ID` |
| прогон `partial` | смотрите `sync_row_errors` в БД или `/runs` |
| контейнер не стартует | `docker compose logs cian-sync`; проверьте `.env` |
| БД недоступна | `DATABASE_URL`; внутри контейнера хост БД — `host.docker.internal` |

Проверить синк из контейнера вручную:

```bash
docker compose logs --tail=50 cian-sync
psql "$DATABASE_URL" -c "select status, rows_read, rows_upserted, rows_failed from cian.sync_runs order by id desc limit 5;"
```

## Безопасность

- Сервисный аккаунт Google и его ключ — только в `sheets-proxy` (не в git).
- В этом приложении — только адрес прокси, ключ API и строка подключения к БД.
- `.env`, `app/mapping.json`, `app/legacy_map.json`, `secrets/` в `.gitignore`.
- Порт API публикуется только на `127.0.0.1`; наружу его открывать не нужно.
- Регулярно перевыпускайте ключи сервисного аккаунта и `API_KEY` прокси.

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
  feed_builder.py   XML Циан из БД, проверки, атомарная запись
  media_store.py    зеркало изображений: скачивание, пути, публичные URL
  sql_emitter.py    генерация идемпотентного SQL (CLI/отладка)
  cli.py            report / load
  mapping.example.json  шаблон маппинга
sql/                миграции схемы cian (001–008)
docs/PROXY.md       настройка доступа к Google (прокси/VPN)
docs/SHEET.md       структура листа и маппинг колонок
docs/CIAN_FEED.md   правила и эксплуатация XML-фида Циан
deploy/sheets-proxy пример compose и .env для sheets-proxy
install.sh          установщик
tests/              тесты нормализации, валидации и XML-фида
```

## Разработка и тесты

```bash
python -m unittest discover -s tests -t .
```

Тесты, которым нужна CSV-выгрузка листа, пропускаются, если файла нет.
Путь задаётся переменной `PRICE_CSV` (по умолчанию `tests/fixtures/price.csv`).

## Лицензия

MIT (см. `LICENSE`).
