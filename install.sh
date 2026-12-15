#!/usr/bin/env bash
# =====================================================================
# Установщик cian-sync: Google Sheets → PostgreSQL
# Использование:
#   ./install.sh                 интерактивная настройка + миграции + запуск
#   ./install.sh --non-interactive   взять готовый .env без вопросов
#   ./install.sh --skip-migrations   не применять sql/
#   ./install.sh --no-start          только подготовить .env/маппинг
# =====================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

NON_INTERACTIVE=0
SKIP_MIGRATIONS=0
NO_START=0

say()  { printf '\n\033[1m== %s\033[0m\n' "$*"; }
note() { printf '   %s\n' "$*"; }
die()  { printf '\nОШИБКА: %s\n' "$*" >&2; exit 1; }

usage() {
  sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --non-interactive) NON_INTERACTIVE=1 ;;
    --skip-migrations) SKIP_MIGRATIONS=1 ;;
    --no-start)        NO_START=1 ;;
    -h|--help)         usage; exit 0 ;;
    *) die "Неизвестный аргумент: $1 (см. --help)" ;;
  esac
  shift
done

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "Не найдена команда «$1». Установите её и повторите запуск."
}

require_cmd docker
if docker compose version >/dev/null 2>&1; then
  DC=(docker compose)
elif command -v docker-compose >/dev/null 2>&1; then
  DC=(docker-compose)
else
  die "Нужен Docker Compose: плагин «docker compose» или бинарник docker-compose."
fi

get_env() {
  local key="$1" file="$2"
  grep -E "^${key}=" "$file" 2>/dev/null | head -n1 | cut -d= -f2- || true
}

set_env() {
  local key="$1" value="$2" file="$3"
  if grep -qE "^${key}=" "$file" 2>/dev/null; then
    local tmp; tmp="$(mktemp)"
    awk -v k="$key" -v v="$value" 'BEGIN{FS=OFS="="} $1==k {print k"="v; next} {print}' "$file" > "$tmp"
    mv "$tmp" "$file"
  else
    printf '%s=%s\n' "$key" "$value" >> "$file"
  fi
}

# значение по умолчанию: не показываем секреты, если они уже заданы
ask_env() {
  local key="$1" prompt="$2" secret="${3:-0}" file=".env"
  local cur; cur="$(get_env "$key" "$file" || true)"
  local shown
  if [[ "$secret" == "1" && -n "$cur" && "$cur" != CHANGE_ME ]]; then
    shown="(уже задано, Enter — оставить)"
  elif [[ -n "$cur" && "$cur" != CHANGE_ME ]]; then
    shown="$cur"
  else
    shown=""
  fi
  local answer
  while true; do
    read -r -p "$prompt [$shown]: " answer || true
    [[ -z "$answer" ]] && answer="$cur"
    if [[ -z "$answer" || "$answer" == "CHANGE_ME" ]]; then
      note "Значение обязательно — повторите ввод."
      continue
    fi
    break
  done
  set_env "$key" "$answer" "$file"
}

# ---------- .env ----------
say "Настройка окружения (.env)"
if [[ ! -f .env ]]; then
  [[ -f .env.example ]] || die "Нет файла .env.example"
  cp .env.example .env
  chmod 600 .env
  note "Создан .env из .env.example"
fi

if [[ "$NON_INTERACTIVE" == "0" ]]; then
  ask_env DATABASE_URL "Строка подключения PostgreSQL (postgresql://user:pass@host:port/db)" 1
  ask_env SPREADSHEET_ID "ID таблицы Google Sheets" 1
  ask_env SHEETS_API_KEY "Ключ API sheets-proxy (X-API-Key)" 1
  ask_env SHEET_NAME "Имя листа" 0
  ask_env SHARED_NETWORK "Имя общей docker-сети с sheets-proxy" 0
  ask_env SYNC_INTERVAL_MINUTES "Интервал синхронизации, минут (0 — выключить)" 0

  if [[ -z "$(get_env APP_API_KEY .env || true)" || "$(get_env APP_API_KEY .env || true)" == "CHANGE_ME" ]]; then
    if command -v openssl >/dev/null 2>&1; then
      set_env APP_API_KEY "$(openssl rand -hex 24)" .env
    else
      set_env APP_API_KEY "$(python3 -c 'import secrets;print(secrets.token_hex(24))' 2>/dev/null || date +%s%N)" .env
    fi
    note "APP_API_KEY сгенерирован автоматически"
  fi
fi

# проверка, что плейсхолдеры заменены
for key in DATABASE_URL SPREADSHEET_ID SHEETS_API_KEY; do
  val="$(get_env "$key" .env || true)"
  if [[ -z "$val" || "$val" == "CHANGE_ME" ]]; then
    die "В .env не заполнено: $key. Заполните вручную или запустите ./install.sh без --non-interactive."
  fi
done

# ---------- mapping.json ----------
say "Настройка маппинга колонок"
if [[ ! -f app/mapping.json ]]; then
  [[ -f app/mapping.example.json ]] || die "Нет app/mapping.example.json"
  cp app/mapping.example.json app/mapping.json
  note "Создан app/mapping.json из шаблона"
  if [[ "$NON_INTERACTIVE" == "0" ]]; then
    read -r -p "ID ЖК в Циан (число, можно оставить 0): " jk_id || true
    read -r -p "Название ЖК: " jk_name || true
    read -r -p "ID дома/корпуса в Циан (можно 0): " house_id || true
    read -r -p "Название дома: " house_name || true
    read -r -p "Адрес дома: " house_addr || true
    read -r -p "Телефон отдела продаж (например +7XXXXXXXXXX): " phone || true
    MAP_JK_ID="${jk_id:-0}" MAP_JK_NAME="${jk_name:-}" MAP_HOUSE_ID="${house_id:-0}" \
    MAP_HOUSE_NAME="${house_name:-}" MAP_ADDR="${house_addr:-}" MAP_PHONE="${phone:-}" \
    python3 - <<'PY' 2>/dev/null || note "python3 не найден — поправьте app/mapping.json вручную"
import json, os
p = "app/mapping.json"
d = json.load(open(p, encoding="utf-8"))
b = d["building"]
if os.environ.get("MAP_JK_ID"): b["jk_cian_id"] = int(os.environ["MAP_JK_ID"])
if os.environ.get("MAP_JK_NAME"): b["jk_name"] = os.environ["MAP_JK_NAME"]
if os.environ.get("MAP_HOUSE_ID"): b["house_cian_id"] = int(os.environ["MAP_HOUSE_ID"])
if os.environ.get("MAP_HOUSE_NAME"): b["house_name"] = os.environ["MAP_HOUSE_NAME"]
if os.environ.get("MAP_ADDR"): b["address"] = os.environ["MAP_ADDR"]
if os.environ.get("MAP_PHONE"): b["sales_phone"] = os.environ["MAP_PHONE"]
json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
PY
  fi
else
  note "app/mapping.json уже существует — не изменяю"
fi

# ---------- миграции ----------
run_sql_file() {
  local file="$1" dburl="$2"
  if command -v psql >/dev/null 2>&1; then
    psql "$dburl" -v ON_ERROR_STOP=1 -q -f "$file"
  else
    docker run --rm -i --network host postgres:16-alpine \
      psql "$dburl" -v ON_ERROR_STOP=1 -q -f - < "$file"
  fi
}

if [[ "$SKIP_MIGRATIONS" == "0" ]]; then
  say "Применение миграций"
  DATABASE_URL_VAL="$(get_env DATABASE_URL .env)"
  shopt -s nullglob
  migrations=(sql/*.sql)
  shopt -u nullglob
  [[ ${#migrations[@]} -gt 0 ]] || die "В каталоге sql/ нет миграций"
  for f in "${migrations[@]}"; do
    note "$f"
    run_sql_file "$f" "$DATABASE_URL_VAL"
  done
else
  note "Миграции пропущены (--skip-migrations)"
fi

# ---------- сеть ----------
NET="$(get_env SHARED_NETWORK .env || true)"
NET="${NET:-global-proxy-network}"
if ! docker network inspect "$NET" >/dev/null 2>&1; then
  note "Создаю docker-сеть $NET"
  docker network create "$NET" >/dev/null
fi

if [[ "$NO_START" == "1" ]]; then
  say "Готово (запуск пропущен)"
  exit 0
fi

# ---------- запуск ----------
say "Сборка и запуск контейнера"
"${DC[@]}" up -d --build

if ! docker ps --format '{{.Names}}' | grep -qx 'sheets-proxy'; then
  printf '\n\033[33mВнимание: контейнер sheets-proxy не найден.\033[0m\n'
  printf 'Настройте доступ к Google по инструкции docs/PROXY.md — без прокси синк не пойдёт.\n'
fi

# ---------- health ----------
say "Ожидание готовности"
APP_PORT="$(get_env APP_PORT .env || true)"
APP_PORT="${APP_PORT:-8010}"
ok=0
for _ in $(seq 1 30); do
  if command -v curl >/dev/null 2>&1; then
    if curl -fsS "http://127.0.0.1:${APP_PORT}/health" 2>/dev/null | grep -q '"status"'; then ok=1; break; fi
  elif command -v wget >/dev/null 2>&1; then
    if wget -qO- "http://127.0.0.1:${APP_PORT}/health" 2>/dev/null | grep -q '"status"'; then ok=1; break; fi
  fi
  sleep 2
done
if [[ "$ok" == "1" ]]; then
  note "Сервис отвечает: http://127.0.0.1:${APP_PORT}/health"
else
  note "Сервис пока не отвечает. Логи: ${DC[*]} logs --tail=100 cian-sync"
fi

# ---------- первый синк ----------
if [[ "$NON_INTERACTIVE" == "0" && "$ok" == "1" ]]; then
  read -r -p "Запустить первый синк сейчас? [y/N]: " run_sync || true
  if [[ "${run_sync,,}" == "y" || "${run_sync,,}" == "да" ]]; then
    api_key="$(get_env APP_API_KEY .env)"
    if command -v curl >/dev/null 2>&1; then
      curl -sS -X POST -H "X-API-Key: ${api_key}" "http://127.0.0.1:${APP_PORT}/sync" || true
      printf '\n'
    fi
  fi
fi

say "Установка завершена"
note "Логи:  ${DC[*]} logs -f cian-sync"
note "Health: http://127.0.0.1:${APP_PORT}/health"
note "Синк:    POST http://127.0.0.1:${APP_PORT}/sync (заголовок X-API-Key: APP_API_KEY из .env)"
note "Прокси:  docs/PROXY.md (сервис sheets-proxy должен быть запущен)"
