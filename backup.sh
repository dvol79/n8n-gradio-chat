#!/usr/bin/env bash
set -euo pipefail

# Каталог проекта и каталог для архивов (можно переопределить переменными окружения)
PROJECT_DIR="${PROJECT_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)}"
BACKUP_DIR="${BACKUP_DIR:-${PROJECT_DIR}/backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"
TIMESTAMP="$(date +%F_%H-%M-%S)"
ARCHIVE_PATH="${BACKUP_DIR}/n8n-gradio-docker-${TIMESTAMP}.tar.gz"
TMP_ARCHIVE="${ARCHIVE_PATH}.tmp"

umask 077
mkdir -p "${BACKUP_DIR}"

# Собираем только реально существующие цели из списка chat_histories, .env и certbot/conf
TARGETS=()
for item in "chat_histories" ".env" "certbot/conf"; do
  if [[ -e "${PROJECT_DIR}/${item}" ]]; then
    TARGETS+=("${item}")
  else
    echo "Предупреждение: ${PROJECT_DIR}/${item} не найден, пропускаю." >&2
  fi
done

if [[ ${#TARGETS[@]} -eq 0 ]]; then
  echo "Ошибка: ни один из каталогов/файлов (chat_histories, .env, certbot/conf) не найден в ${PROJECT_DIR}." >&2
  exit 1
fi

cleanup() {
  rm -f "${TMP_ARCHIVE}"
}
trap cleanup EXIT

# Сохраняем симлинки Certbot (live/ -> archive/) без разыменования
tar -czf "${TMP_ARCHIVE}" -C "${PROJECT_DIR}" "${TARGETS[@]}"
mv "${TMP_ARCHIVE}" "${ARCHIVE_PATH}"

# Проверяем целостность созданного архива
tar -tzf "${ARCHIVE_PATH}" > /dev/null

# Удаляем архивы старше RETENTION_DAYS дней (если задано положительное число)
if [[ "${RETENTION_DAYS}" =~ ^[0-9]+$ ]] && [[ "${RETENTION_DAYS}" -gt 0 ]]; then
  find "${BACKUP_DIR}" -maxdepth 1 -type f -name "n8n-gradio-docker-*.tar.gz" -mtime +"${RETENTION_DAYS}" -delete
fi

echo "Резервная копия создана: ${ARCHIVE_PATH}"
echo "Включено: ${TARGETS[*]}"
