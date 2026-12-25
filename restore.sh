#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 1 ]]; then
  echo "Использование: $0 <путь-к-архиву.tar.gz>" >&2
  exit 1
fi

ARCHIVE_PATH="$1"
PROJECT_DIR="${PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
COMPOSE_FILE="${COMPOSE_FILE:-${PROJECT_DIR}/docker-compose.yml}"
APP_UID="${APP_UID:-1000}"
APP_GID="${APP_GID:-1000}"
RESTART_STACK="${RESTART_STACK:-1}"

if [[ ! -f "${ARCHIVE_PATH}" ]]; then
  echo "Ошибка: архив не найден: ${ARCHIVE_PATH}" >&2
  exit 1
fi

# Проверяем архив на корректность и отсутствие небезопасных путей (../ или абсолютных)
ENTRIES="$(tar -tzf "${ARCHIVE_PATH}")"
while IFS= read -r entry; do
  [[ -z "${entry}" ]] && continue
  if [[ "${entry}" == /* || "${entry}" == *".."* ]]; then
    echo "Ошибка: обнаружен небезопасный путь в архиве: ${entry}" >&2
    exit 1
  fi
  case "${entry}" in
    chat_histories|chat_histories/*|.env|./.env|certbot/conf|certbot/conf/*)
      ;;
    *)
      echo "Ошибка: неожиданный элемент в архиве: ${entry}" >&2
      exit 1
      ;;
  esac
done <<< "${ENTRIES}"

# Файлы certbot/conf создаёт контейнер certbot от root: восстановить их может только root.
# Проверяем до остановки стека, чтобы не оставить его выключенным из-за отказа tar
if [[ "$(id -u)" -ne 0 ]] && grep -qE '^(\./)?certbot/conf(/|$)' <<< "${ENTRIES}"; then
  echo "Ошибка: в архиве есть certbot/conf (файлы принадлежат root). Запустите восстановление через sudo." >&2
  exit 1
fi

# Управление стеком: остановка перед восстановлением и запуск после него
manage_stack() {
  [[ "${RESTART_STACK}" == "1" && -f "${COMPOSE_FILE}" ]] && command -v docker >/dev/null 2>&1
}

start_stack() {
  # Явные имена сервисов включают их профили: nginx и certbot поднимутся и без --profile proxy
  if [[ ${#RUNNING_SERVICES[@]} -gt 0 ]]; then
    docker compose -f "${COMPOSE_FILE}" up -d "${RUNNING_SERVICES[@]}"
  else
    docker compose -f "${COMPOSE_FILE}" up -d
  fi
}

# Сервисы, работавшие на момент восстановления. Профиль proxy может быть не активен
# в текущем shell, поэтому список берётся у Compose, а не из аргументов запуска
RUNNING_SERVICES=()
STACK_STOPPED=0
if manage_stack; then
  mapfile -t RUNNING_SERVICES < <(docker compose -f "${COMPOSE_FILE}" ps --services --status running 2>/dev/null | sed '/^[[:space:]]*$/d' || true)
  if [[ ${#RUNNING_SERVICES[@]} -gt 0 ]]; then
    echo "Останавливаю контейнеры Docker Compose перед восстановлением: ${RUNNING_SERVICES[*]}"
    docker compose -f "${COMPOSE_FILE}" stop "${RUNNING_SERVICES[@]}" || true
    STACK_STOPPED=1
  fi
fi

# Если после остановки стека что-то пошло не так, возвращаем контейнеры в работу
on_error() {
  status=$?
  if [[ "${STACK_STOPPED}" -eq 1 ]]; then
    echo "Ошибка (код ${status}). Перезапускаю контейнеры Docker Compose..." >&2
    start_stack || true
  fi
  exit "${status}"
}
trap on_error ERR

# Сохраняем текущее состояние перед перезаписью на случай отката
ROLLBACK_DIR="${PROJECT_DIR}/.restore-rollback-$(date +%F_%H-%M-%S)"
mkdir -p "${ROLLBACK_DIR}"
for item in "chat_histories" ".env" "certbot/conf"; do
  if [[ -e "${PROJECT_DIR}/${item}" ]]; then
    mkdir -p "${ROLLBACK_DIR}/$(dirname "${item}")"
    cp -a "${PROJECT_DIR}/${item}" "${ROLLBACK_DIR}/${item}"
  fi
done

tar -xzpf "${ARCHIVE_PATH}" -C "${PROJECT_DIR}"

if [[ -f "${PROJECT_DIR}/.env" ]]; then
  chmod 600 "${PROJECT_DIR}/.env"
fi

# Контейнер n8n-gradio-chat работает от appuser (UID/GID 1000)
if [[ -d "${PROJECT_DIR}/chat_histories" ]]; then
  if [[ "$(id -u)" -eq 0 ]]; then
    chown -R "${APP_UID}:${APP_GID}" "${PROJECT_DIR}/chat_histories"
  else
    echo "Примечание: скрипт запущен не от root; при необходимости выполните: sudo chown -R ${APP_UID}:${APP_GID} ${PROJECT_DIR}/chat_histories"
  fi
fi

trap - ERR
if manage_stack; then
  echo "Запускаю контейнеры Docker Compose..."
  start_stack
fi

echo "Восстановление завершено из: ${ARCHIVE_PATH}"
echo "Прежние файлы сохранены в: ${ROLLBACK_DIR}"
