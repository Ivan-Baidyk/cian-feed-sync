# Доступ к Google: отдельный sheets-proxy

`cian-feed-sync` никогда не обращается к Google напрямую. За доступ отвечает
отдельный сервис **sheets-proxy** ([репозиторий](https://github.com/Ivan-Baidyk/sheets-proxy)):
он хранит сервисный аккаунт Google, получает токен и ходит в Sheets API — напрямую,
через корпоративный HTTP-прокси или VPN. Системный администратор настраивает
его независимо от этого приложения.

## Как это работает

```
cian-sync ──HTTP──► sheets-proxy:5000 ──HTTPS──► Google Sheets API
                         │
                         ├─ service_account.json (секрет, не в git)
                         └─ PROXY_URL / корпоративный VPN
```

`cian-sync` знает только два значения: `SHEETS_PROXY_URL` и `SHEETS_API_KEY`.
Оба задаются в `.env` и не содержат доступов к Google.

## Варианты сетевого выхода в Google

Выберите тот, который принят в компании:

1. **Корпоративный HTTP-прокси** (рекомендуется). В `sheets-proxy`:
   `PROXY_URL=http://user:pass@corp-proxy:3128`. Прокси должен разрешать `CONNECT`
   на `sheets.googleapis.com`, `oauth2.googleapis.com`, `www.googleapis.com` (443).
2. **VPN** (WireGuard/OpenVPN/site-to-site). Поднимите VPN-клиент рядом с
   `sheets-proxy` (sidecar) и направляйте трафик только на подсети Google.
3. **Прямой доступ**, если Google разрешён в сети — `PROXY_URL` не нужен.

Минимальный список доменов для egress (443/TCP):

| Домен | Зачем |
|---|---|
| `sheets.googleapis.com` | чтение/запись таблиц |
| `oauth2.googleapis.com` | токен сервисного аккаунта |
| `www.googleapis.com` | discovery / Drive API (опционально) |

## Сервисный аккаунт Google

1. В Google Cloud создать сервисный аккаунт, включить **Google Sheets API**.
2. Скачать JSON-ключ и положить его **только** в `sheets-proxy`:
   `secrets/service_account.json` (права `600`, смонтировать read-only, в git не коммитить).
3. Выдать сервисному аккаунту доступ к нужной таблице (просмотр/редактирование)
   или через доменную делегацию.
4. В `.env` `sheets-proxy`: `API_KEY` (ключ для `X-API-Key`), при необходимости
   `ALLOWED_SPREADSHEET_IDS` — белый список ID таблиц.

## Запуск sheets-proxy

Готовые примеры — в [`deploy/sheets-proxy`](../deploy/sheets-proxy):

```bash
git clone https://github.com/Ivan-Baidyk/sheets-proxy
cd sheets-proxy
cp ../deploy/sheets-proxy/.env.example .env   # заполнить API_KEY, PROXY_URL, ALLOWED_SPREADSHEET_IDS
mkdir -p secrets && cp /path/to/service_account.json secrets/
docker compose up -d --build
curl -s http://127.0.0.1:5000/health
```

Проверка: в `/health` должно быть `"status":"ok"`, `"proxy_reachable": true`,
`"google_reachable": true`, `"token_valid": true`. Периодические `google_reachable: false`
при рабочем токене — признак нестабильного канала до Google; добавьте ретраи/алерт.

## Связка с cian-sync

Сервисы должны быть в одной docker-сети:

- `sheets-proxy` — в сети `SHARED_NETWORK` (по умолчанию `global-proxy-network`);
- `cian-sync` — в `.env`: `SHEETS_PROXY_URL=http://sheets-proxy:5000`,
  `SHEETS_API_KEY=<API_KEY из sheets-proxy>`, `SHARED_NETWORK=<та же сеть>`.

Наружу порт `5000` публиковать не нужно (достаточно `127.0.0.1` для отладки).

## Безопасность

- Приватный ключ сервисного аккаунта — только на стороне `sheets-proxy`, не в
  `cian-sync` и не в git.
- `API_KEY` прокси — отдельный от `APP_API_KEY` этого приложения.
- Ограничьте `ALLOWED_SPREADSHEET_IDS` рабочими таблицами.
- При подозрении на утечку перевыпустите ключ сервисного аккаунта в Google Cloud
  и замените `secrets/service_account.json`, затем перезапустите контейнер.
