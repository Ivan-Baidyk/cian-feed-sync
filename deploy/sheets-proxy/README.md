# Пример запуска sheets-proxy

Эти файлы — образец. Сам `sheets-proxy` берётся из отдельного репозитория
<https://github.com/Ivan-Baidyk/sheets-proxy>.

1. Склонируйте `sheets-proxy` и положите в него `docker-compose.yml` из этого каталога.
2. Скопируйте `.env.example` → `.env`, заполните `API_KEY`, `PROXY_URL`, `ALLOWED_SPREADSHEET_IDS`.
3. Положите JSON-ключ сервисного аккаунта в `secrets/service_account.json` (chmod 600, в git не коммитить).
4. Запустите:

```bash
docker compose up -d --build
curl -s http://127.0.0.1:5000/health
```

Подробности и варианты VPN/прокси — в [docs/PROXY.md](../../docs/PROXY.md).
