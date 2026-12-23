# n8n Gradio Chat

Веб-чат на Gradio для взаимодействия с self-hosted n8n через webhook. Поддерживает аутентификацию по Bearer Token, автоматическую загрузку `.env`, настройку пользователей через `GRADIO_USERS`, динамические дополнительные параметры запроса с удалением отдельных строк, передачу `session_id`, атомарное сохранение/удаление истории диалогов, локальный запуск в Docker Compose (только чат, порт публикуется на хосте) и продакшен-схему за nginx с SSL/TLS, WebSocket и автоматическим продлением сертификатов через сервис `certbot` (профиль `proxy`).

## Содержание

1. [Возможности](#возможности)
2. [Требования](#требования)
3. [Структура проекта](#структура-проекта)
4. [Запуск в Docker Compose (рекомендуемый способ)](#запуск-в-docker-compose-рекомендуемый-способ)
   - [Локальный запуск](#локальный-запуск)
   - [Продакшен за nginx с SSL/TLS (профиль proxy)](#продакшен-за-nginx-с-ssltls-профиль-proxy)
5. [Шаг 1. Проверка n8n webhook через curl](#шаг-1-проверка-n8n-webhook-через-curl)
6. [Шаг 2. Подготовка Python-окружения (без Docker)](#шаг-2-подготовка-python-окружения-без-docker)
7. [Шаг 3. Установка зависимостей](#шаг-3-установка-зависимостей)
8. [Шаг 4. Настройка переменных окружения](#шаг-4-настройка-переменных-окружения)
9. [Шаг 5. Первый запуск](#шаг-5-первый-запуск)
10. [Шаг 6. Проверка работы](#шаг-6-проверка-работы)
11. [Шаг 7. Доступ из локальной сети](#шаг-7-доступ-из-локальной-сети)
12. [Шаг 8. Автозапуск через systemd](#шаг-8-автозапуск-через-systemd)
13. [Шаг 9. Открытие порта в UFW](#шаг-9-открытие-порта-в-ufw)
14. [Шаг 10 (опционально). Системный nginx reverse proxy с SSL/TLS и WebSocket](#шаг-10-опционально-системный-nginx-reverse-proxy-с-ssltls-и-websocket)
15. [Шаг 11. Git и контроль версий](#шаг-11-git-и-контроль-версий)
16. [Шаг 12. Резервное копирование и восстановление](#шаг-12-резервное-копирование-и-восстановление)
17. [Настройка n8n-воркфлоу](#настройка-n8n-воркфлоу)
18. [Устранение проблем](#устранение-проблем)
19. [Обновление приложения](#обновление-приложения)
20. [Остановка](#остановка)
21. [Безопасность](#безопасность)

## Возможности

- 💬 Чат-интерфейс на Gradio (`gr.Chatbot`, формат `messages`)
- 🔐 Аутентификация запросов к n8n через **Header Auth (Bearer token)**
- 📄 Автоматическая загрузка переменных из `.env` через `load_dotenv()`
- ⚙️ Динамические дополнительные параметры webhook: добавление строк и удаление любой отдельной строки кнопкой `✖` без потери значений в остальных строках; системные ключи `message`, `session_id`, `history` защищены от перезаписи
- 👤 Вход пользователей (логин/пароль Gradio) через переменную окружения `GRADIO_USERS` с безопасной нормализацией имени файла истории
- ✅ Проверка конфигурации при старте: приложение не запустится с заглушками из `.env.example` (`N8N_WEBHOOK_URL`, `N8N_BEARER_TOKEN`, `GRADIO_USERS`), с адресом без `http://` / `https://` или без прав на запись в `chat_histories`
- 🆔 Передача `session_id` в каждый запрос к n8n
- 📂 История диалогов: автозагрузка первого диалога при входе, атомарное сохранение в JSON, переключение и удаление; новое сообщение дописывается к сохранённой истории, поэтому «Очистить отображение» и отправка из второй вкладки не стирают прежние сообщения
- 🧵 Разные пользователи не ждут друг друга: до `WEBHOOK_CONCURRENCY` (по умолчанию `10`) обращений к webhook выполняются одновременно
- 🐳 Docker Compose: локальный запуск одной командой (только чат, адрес и порт на хосте задаются в `.env`) и продакшен-схема за `nginx:1.27-alpine` с автоматическим продлением TLS каждые 12 часов (`certbot/certbot:latest`, профиль `proxy`); контейнер работает от пользователя с UID/GID хоста, корневая ФС только для чтения, логи ротируются, версии зависимостей зафиксированы
- 🧹 Кнопка очистки отображения без удаления истории

## Требования

- Ubuntu 24.04 (или другая Linux-ОС)
- Для запуска в контейнерах: Docker Engine и плагин Docker Compose (`docker compose`)
- Для запуска напрямую на хосте: Python 3.10+ (в Ubuntu 24.04 — Python 3.12)
- `curl` для проверки связности
- Настроенный n8n с webhook-воркфлоу

## Структура проекта

```text
n8n-gradio-chat/
├── app.py                       # Основной код приложения
├── requirements.txt             # Зависимости Python
├── .env                         # Переменные окружения (не коммитить в Git и не копировать в образ)
├── .env.example                 # Шаблон переменных окружения
├── .gitignore                   # Исключения для Git
├── .dockerignore                # Исключения для контекста сборки Docker
├── Dockerfile                   # Образ приложения (python:3.12-slim, UID/GID из APP_UID/APP_GID)
├── docker-compose.yml           # Чат — всегда; nginx и certbot — в профиле proxy
├── n8n-gradio.nginx.conf        # Конфиг nginx для контейнера (SSL/TLS + WebSocket)
├── backup.sh                    # Скрипт резервного копирования chat_histories, .env и certbot/conf
├── restore.sh                   # Скрипт восстановления из архива с откатом и перезапуском стека
├── n8n-gradio.service           # Unit-файл для systemd (запуск без Docker)
├── n8n-gradio-ssl.nginx.conf    # Конфиг системного nginx (запуск без Docker)
├── README.md                    # Этот файл
├── backups/                     # Каталог с архивами резервных копий (создаётся автоматически)
├── certbot/                     # Данные Certbot при запуске в Docker (www и conf)
└── chat_histories/              # Каталог с историей диалогов (для Docker создаётся заранее, без Docker — приложением)
```

> Каталоги `backups/`, `certbot/` и `.restore-rollback-*/` исключены из Git: в них лежат копия `.env` и приватные ключи TLS.

## Запуск в Docker Compose (рекомендуемый способ)

Docker-схема имеет два режима:

- **Локальный запуск** (по умолчанию) — поднимается только `n8n-gradio-chat`, его порт публикуется на хосте (`127.0.0.1:7860` по умолчанию). Домен, nginx и сертификаты не нужны.
- **Продакшен за nginx с SSL/TLS** (`--profile proxy`) — добавляются `nginx:1.27-alpine` и `certbot/certbot:latest`: наружу открыты только порты `80` и `443`, сам чат доступен только во внутренней сети `app_net` по имени `http://n8n-gradio-chat:7860`. Сервис `certbot` проверяет срок действия сертификата каждые `12` часов (`certbot renew --webroot -w /var/www/certbot --quiet`), а `nginx` каждые `6` часов выполняет `nginx -s reload` и подхватывает обновлённые файлы без остановки и без монтирования Docker-сокета.

Контейнер чата работает от непривилегированного пользователя (по умолчанию UID/GID `1000`), с корневой файловой системой только для чтения (временные файлы Gradio лежат в `tmpfs` `/tmp`), без capabilities и с `no-new-privileges`. Логи всех контейнеров ротируются (3 файла по 10 МБ). Версии зависимостей в `requirements.txt` зафиксированы, поэтому образ собирается одинаково на любой машине. Файл `.dockerignore` исключает `.env`, `venv/`, `chat_histories/`, `.git/` и служебные файлы из контекста сборки образа.

### Локальный запуск

1. Подготовьте `.env` на основе `.env.example` и закройте его от чтения другими пользователями:

```bash
cp .env.example .env
nano .env
chmod 600 .env
```

   Что проверить в `.env` для Docker (формат `GRADIO_USERS` описан в [Шаге 4](#шаг-4-настройка-переменных-окружения)):

   - **Адрес webhook.** Внутри контейнера `localhost` — это сам контейнер. Если n8n запущен на этом же хосте (в Docker с опубликованным портом или напрямую), пишите `N8N_WEBHOOK_URL=http://host.docker.internal:5678/webhook/...` — это имя добавлено в `docker-compose.yml` через `host-gateway`.
   - **Адрес и токен webhook обязательны.** С значениями из `.env.example` (`https://example.com`, `your-bearer-token-here`) приложение откажется стартовать; причина будет в `docker compose logs n8n-gradio-chat`.
   - **Порт на хосте.** Если `7860` уже занят другим приложением, задайте `HOST_PORT` (например, `7861`).
   - **Доступ из локальной сети.** По умолчанию чат слушает только `127.0.0.1`; чтобы открывать его с других устройств, задайте `BIND_ADDRESS=0.0.0.0`.
   - **UID/GID.** Если ваш пользователь на хосте имеет UID/GID не `1000` (`id -u`, `id -g`), задайте `APP_UID` и `APP_GID` — под этим пользователем контейнер пишет историю в `chat_histories`.

2. Создайте каталог истории от своего пользователя:

```bash
mkdir -p chat_histories
```

   Compose настроен так, что Docker не создаёт этот каталог сам: иначе он достался бы `root`, и контейнер не смог бы писать в него.

3. Соберите образ и запустите чат:

```bash
docker compose up -d --build
```

4. Откройте [http://127.0.0.1:7860](http://127.0.0.1:7860) (или порт из `HOST_PORT`) и войдите под учётной записью из `GRADIO_USERS`.

5. Проверьте состояние контейнера и логи:

```bash
docker compose ps
docker compose logs -f n8n-gradio-chat
```

6. Обновление и остановка:

```bash
# Обновление после правки app.py или requirements.txt
docker compose up -d --build

# Остановка контейнера (каталог chat_histories и его содержимое остаются на хосте)
docker compose down
```

### Продакшен за nginx с SSL/TLS (профиль proxy)

1. Выполните шаги 1–2 локального запуска (`.env` и каталог `chat_histories`) и создайте каталоги для сертификатов:

```bash
mkdir -p certbot/www certbot/conf
```

2. Укажите ваш домен в `n8n-gradio.nginx.conf` вместо `chat.example.com`:

```bash
sed -i 's/chat.example.com/ваш-домен.ru/g' n8n-gradio.nginx.conf
```

3. Выполните первичный выпуск сертификата Let's Encrypt в `./certbot/conf` один раз до первого старта стека (чтобы `fullchain.pem` и `privkey.pem` уже существовали к моменту запуска `nginx`):

```bash
docker run --rm \
  -p 80:80 \
  -v "$(pwd)/certbot/conf:/etc/letsencrypt" \
  -v "$(pwd)/certbot/www:/var/www/certbot" \
  certbot/certbot certonly --standalone -d ваш-домен.ru
```

4. Соберите образ и запустите все три сервиса (`n8n-gradio-chat`, `nginx`, `certbot`):

```bash
docker compose --profile proxy up -d --build
```

5. Проверьте состояние контейнеров и логи:

```bash
docker compose --profile proxy ps
docker compose --profile proxy logs -f n8n-gradio-chat nginx certbot
```

6. Дальнейшее продление работает автоматически по расписанию внутри контейнера `certbot`. При необходимости выполнить тестовую проверку (`--dry-run`) или внепланово перечитать сертификат вручную:

```bash
docker compose --profile proxy exec certbot certbot renew --webroot -w /var/www/certbot --dry-run
docker compose --profile proxy exec nginx nginx -s reload
```

7. Обновление и остановка Docker-стека:

```bash
# Обновление после правки app.py или requirements.txt
docker compose --profile proxy up -d --build

# Остановка всех сервисов стека
docker compose --profile proxy down
```

> Команды с `--profile proxy` запускают и останавливают `nginx` с `certbot`; без этого флага они работают только с чатом. Порт чата на хосте остаётся доступен только на `127.0.0.1`, поэтому в продакшене наружу смотрят одни порты `80`/`443`.

## Шаг 1. Проверка n8n webhook через curl

Прежде чем поднимать Gradio, убедитесь, что n8n доступен и отвечает на запросы.

```bash
sudo apt install curl -y

curl -X POST "https://ваш-n8n-хост/webhook/чат" \
  -H "Authorization: Bearer ваш-реальный-токен" \
  -H "Content-Type: application/json" \
  -d '{"message": "ping", "session_id": "test-123"}'
```

Ожидаемый результат: JSON-объект (или массив с объектом) с полем `output` (или `reply` / `text` / `message`), либо обычный текст.

- Если curl возвращает `401 Unauthorized` — проверьте токен и настройки Header Auth в n8n.
- Если `404 Not Found` — проверьте URL webhook (production URL в n8n отличается от test URL).
- Если таймаут — проверьте доступность хоста n8n с машины Ubuntu.

## Шаг 2. Подготовка Python-окружения (без Docker)

Обновите пакеты и установите инструменты для виртуальных окружений:

```bash
sudo apt update
sudo apt install python3 python3-pip python3-venv -y
python3 --version
```

Ожидается Python 3.12.x.

## Шаг 3. Установка зависимостей

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python -c "import gradio; print(gradio.__version__)"
```

## Шаг 4. Настройка переменных окружения

Скопируйте шаблон `.env.example` в `.env` или создайте файл вручную:

```bash
cat > .env << 'ENV'
N8N_WEBHOOK_URL=https://ваш-n8n-хост/webhook/чат
N8N_BEARER_TOKEN=ваш-реальный-токен
GRADIO_USERS=alice:надежный-пароль-админа:admin,bob:надежный-пароль-пользователя:user
ENV
```

Формат `GRADIO_USERS`:

- Записи перечисляются через запятую в виде `login:password[:role]`.
- Роль необязательна (`admin` или `user`; если не указана, подставляется `user`).
- Двоеточия внутри пароля поддерживаются, если роль указана явно (`login:часть1:часть2:user`); запятые внутри пароля использовать нельзя.
- Если `GRADIO_USERS` не задана или содержит ошибку формата (пустой логин или пароль, повторяющийся логин, неизвестная роль), приложение завершится при старте с описанием проблемы.

Роль сохраняется вместе с учётной записью, но сейчас ни на что не влияет: все вошедшие пользователи имеют одинаковые возможности. Параметр оставлен для будущих разграничений, чтобы не менять формат `.env`.

`N8N_WEBHOOK_URL` и `N8N_BEARER_TOKEN` проверяются так же, как `GRADIO_USERS`: приложение не запустится, если они не заданы, остались значениями из `.env.example` или адрес не начинается с `http://` / `https://` (например, `localhost:5678/webhook/chat` без схемы). Токен короче 32 символов даёт предупреждение при старте, но не блокирует запуск.

`app.py` автоматически читает `.env` при старте через `load_dotenv()`. При желании можно дополнительно проверить переменные в оболочке:

```bash
set -a
source .env
set +a

echo "URL: $N8N_WEBHOOK_URL"
echo "TOKEN: ${N8N_BEARER_TOKEN:0:10}..."
echo "USERS set: $([ -n "$GRADIO_USERS" ] && echo yes || echo no)"
```

> Важно: файл `.env` не должен попасть в Git или в образ Docker. Он добавлен и в `.gitignore`, и в `.dockerignore`. Закройте его от чтения другими пользователями хоста: `chmod 600 .env`.

## Шаг 5. Первый запуск

```bash
python app.py
```

В терминале появится строка вида: `Running on local URL: http://127.0.0.1:7860`. Для остановки нажмите `Ctrl+C`.

## Шаг 6. Проверка работы

- Откройте интерфейс в браузере — должна появиться форма входа.
- Войдите под логином и паролем, заданными в `GRADIO_USERS` в файле `.env`.
- Убедитесь, что в левой панели создался или выбрался начальный диалог, а его сообщения сразу подгрузились в окно чата.
- Раскройте блок «Доп. параметры Webhook (динамически)», добавьте пару строк кнопкой «➕ Добавить параметр» и проверьте удаление отдельной строки кнопкой `✖` — значения остальных строк должны сохраниться.
- Отправьте тестовое сообщение — ответ должен прийти из n8n.
- Проверьте, что история сохранилась в `chat_histories/{username}_histories.json` (спецсимволы в имени пользователя заменяются на `_`):

```bash
ls -la chat_histories/
cat chat_histories/alice_histories.json
```

## Шаг 7. Доступ из локальной сети

По умолчанию при запуске без Docker Gradio слушает только `127.0.0.1`. Адрес и порт задаются переменными окружения, код менять не нужно:

```bash
GRADIO_SERVER_NAME=0.0.0.0 GRADIO_SERVER_PORT=7860 python app.py
```

В Docker те же параметры задаются в `.env` (`BIND_ADDRESS`, `HOST_PORT`) — см. [Локальный запуск](#локальный-запуск).

⚠️ Внимание: прослушивание `0.0.0.0` без аутентификации открывает чат всем в сети. Приложение всегда работает с аутентификацией: без корректного `GRADIO_USERS` оно не стартует.

## Шаг 8. Автозапуск через systemd

Если вы запускаете проект без Docker, установите unit-файл `n8n-gradio.service`:

```bash
sudo cp n8n-gradio.service /etc/systemd/system/n8n-gradio.service
sudo nano /etc/systemd/system/n8n-gradio.service
```

Замените `appuser` и путь `/home/appuser/n8n-gradio-chat` на вашего пользователя и каталог проекта, затем включите сервис:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now n8n-gradio
sudo systemctl status n8n-gradio
```

## Шаг 9. Открытие порта в UFW

При работе за nginx (в Docker Compose или на хосте) достаточно открыть HTTP/HTTPS:

```bash
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
```

Если нужен прямой доступ к порту `7860` без прокси:

```bash
sudo ufw allow 7860/tcp
```

## Шаг 10 (опционально). Системный nginx reverse proxy с SSL/TLS и WebSocket

Если `app.py` работает через `systemd` на `127.0.0.1:7860`, используйте `n8n-gradio-ssl.nginx.conf`:

```bash
sudo apt install nginx certbot -y
sudo mkdir -p /var/www/html
sudo certbot certonly --webroot -w /var/www/html -d chat.example.com

sudo cp n8n-gradio-ssl.nginx.conf /etc/nginx/sites-available/n8n-gradio
sudo sed -i 's/chat.example.com/ваш-домен.ru/g' /etc/nginx/sites-available/n8n-gradio
sudo ln -s /etc/nginx/sites-available/n8n-gradio /etc/nginx/sites-enabled/n8n-gradio
sudo nginx -t
sudo systemctl reload nginx
```

- Если в основном `/etc/nginx/nginx.conf` уже объявлена директива `map $http_upgrade $connection_upgrade`, удалите дублирующий блок `map` из конфига сайта.
- Если используется nginx старше `1.25.1`, замените `listen 443 ssl;` + `http2 on;` (и для `[::]:443`) на `listen 443 ssl http2;` и `listen [::]:443 ssl http2;`.

## Шаг 11. Git и контроль версий

Если `.env` попал в индекс Git — проверьте `.gitignore` и уберите файл из отслеживания:

```bash
git rm --cached .env
```

Создайте удалённый репозиторий и запушьте изменения:

```bash
git remote add origin git@github.com:ваш-логин/n8n-gradio-chat.git
git branch -M main
git push -u origin main
```

## Шаг 12. Резервное копирование и восстановление

Для Docker-версии используйте скрипты `backup.sh` и `restore.sh`. Они сохраняют и восстанавливают `chat_histories`, `.env` и `certbot/conf` (включая относительные симлинки Certbot `live/` → `archive/`).

### Ручной запуск и настройка cron

1. Выдайте права на выполнение и проверьте ручной запуск:

```bash
chmod +x backup.sh restore.sh
sudo ./backup.sh
```

Архив сохранится в `backups/n8n-gradio-docker-ГГГГ-ММ-ДД_ЧЧ-ММ-СС.tar.gz` с правами `umask 077`, пройдёт проверку целостности `tar -tzf`, а копии старше `14` дней будут автоматически удалены. При запуске от `root` скрипт гарантированно читает приватные ключи внутри `certbot/conf`.

2. Добавьте ежедневный запуск в `root`-crontab (ежедневно в `03:00` с хранением копий `30` дней):

```bash
sudo crontab -e
```

```cron
0 3 * * * PROJECT_DIR=/opt/n8n-gradio-chat BACKUP_DIR=/opt/n8n-gradio-chat/backups RETENTION_DAYS=30 /opt/n8n-gradio-chat/backup.sh >> /var/log/n8n-gradio-backup.log 2>&1
```

Замените `/opt/n8n-gradio-chat` на фактический путь к каталогу проекта. Поддерживаемые переменные окружения `backup.sh`:

- `PROJECT_DIR` — каталог проекта (по умолчанию каталог, где лежит `backup.sh`);
- `BACKUP_DIR` — каталог для сохранения архивов (по умолчанию `${PROJECT_DIR}/backups`);
- `RETENTION_DAYS` — срок хранения архивов в днях (по умолчанию `14`; значение `0` отключает автоудаление).

### Восстановление из архива

Передайте путь к нужному архиву в `restore.sh`:

```bash
sudo ./restore.sh backups/n8n-gradio-docker-2026-12-23_03-00-01.tar.gz
```

Что делает `restore.sh`:

- Проверяет архив на корректность и отсутствие абсолютных путей, `..` и посторонних файлов;
- если в архиве есть `certbot/conf`, требует прав root (эти файлы создаёт контейнер `certbot` от root) — проверка выполняется до остановки контейнеров;
- останавливает только те сервисы, которые работали на момент запуска, включая `nginx` и `certbot` из профиля `proxy`;
- копирует прежние `chat_histories`, `.env` и `certbot/conf` в каталог отката `.restore-rollback-ГГГГ-ММ-ДД_ЧЧ-ММ-СС`;
- распаковывает архив с сохранением прав и симлинков (`tar -xzpf`), выставляет `chmod 600` на `.env` и `chown -R` с `APP_UID`/`APP_GID` (по умолчанию `1000:1000`) на `chat_histories`;
- запускает обратно те же сервисы. Если после остановки стека что-то пошло не так, контейнеры всё равно будут запущены, а скрипт завершится с кодом ошибки.

Если нужно распаковать файлы без остановки и запуска Docker Compose, передайте `RESTART_STACK=0`:

```bash
sudo RESTART_STACK=0 ./restore.sh backups/n8n-gradio-docker-2026-12-23_03-00-01.tar.gz
```

После проверки работоспособности каталоги `.restore-rollback-*` можно удалить вручную.

## Настройка n8n-воркфлоу

На стороне n8n webhook должен:

- Принимать метод `POST`;
- Использовать Header Auth с заголовком `Authorization: Bearer <ваш-токен>`;
- Принимать JSON с полями:
  - `message` — текст сообщения пользователя;
  - `session_id` — UUID сессии;
  - `history` — массив предыдущих сообщений в формате `[{"role": "user", "content": "..."}, ...]`;
  - дополнительные параметры (например, `language`, `user_id`) из активных строк UI (удалённые кнопкой `✖` строки в запрос не попадают). Ключи `message`, `session_id` и `history` игнорируются и не перезаписывают системные поля;
- Возвращать JSON-объект (или массив `[{"output": "..."}]`) с полем `output` (или `reply` / `text` / `message`), либо обычный текст.

## Устранение проблем

### Контейнер перезапускается: каталог истории недоступен для записи

При старте приложение проверяет, что `chat_histories` доступен для записи, и сразу завершает работу с сообщением «Каталог истории … недоступен для записи» (`docker compose logs n8n-gradio-chat`). Контейнер работает от пользователя образа — по умолчанию UID/GID `1000`. Либо передайте каталог ему:

```bash
sudo chown -R 1000:1000 chat_histories
```

либо задайте в `.env` `APP_UID`/`APP_GID` равными `id -u`/`id -g` и пересоберите образ: `docker compose up -d --build`.

### Ошибка `bind source path does not exist` при запуске Compose

Каталога `./chat_histories` нет. Создайте его от своего пользователя (`mkdir -p chat_histories`) и повторите `docker compose up -d`.

### Ошибка `port is already allocated` или чат недоступен на порту 7860

Порт на хосте занят другим приложением. Задайте в `.env` свободный `HOST_PORT` (например, `7861`) и выполните `docker compose up -d`.

### В Docker чат отвечает «Ошибка запроса», а без Docker webhook работает

В контейнере `localhost` указывает на сам контейнер. Если n8n запущен на этом же хосте, укажите в `.env` адрес через `host.docker.internal` (например, `http://host.docker.internal:5678/webhook/...`) и выполните `docker compose up -d`.

### Контейнер nginx не стартует из-за отсутствующего сертификата

Сначала выполните первичный выпуск сертификата в `./certbot/conf` (пункт 3 раздела [Продакшен за nginx](#продакшен-за-nginx-с-ssltls-профиль-proxy)), чтобы существовали файлы `fullchain.pem` и `privkey.pem`, затем выполните `docker compose --profile proxy up -d`.

### Сервис certbot не продлевает сертификат

Проверьте логи `docker compose --profile proxy logs certbot`, убедитесь, что порт `80` доступен снаружи, каталог `./certbot/www` примонтирован в оба контейнера (`nginx` на чтение, `certbot` на запись), и выполните пробный прогон `docker compose --profile proxy exec certbot certbot renew --webroot -w /var/www/certbot --dry-run`.

### Приложение не запускается из-за GRADIO_USERS

Приложение завершает работу при старте с сообщением «Ошибка в GRADIO_USERS: …» и указанием номера записи. Проверьте, что в `.env` переменная задана в формате `login:password[:role]` через запятую, без пустых логинов/паролей и без запятых внутри пароля.

### Приложение не запускается из-за адреса или токена webhook

В логах (`docker compose logs n8n-gradio-chat`) видно «Ошибка в конфигурации webhook: …». Приложение отказывается стартовать, если `N8N_WEBHOOK_URL` или `N8N_BEARER_TOKEN` не заданы, остались значениями из `.env.example` или адрес записан без схемы (`localhost:5678/...` вместо `http://localhost:5678/...`). Заполните оба значения и перезапустите приложение.

### Таймаут при обращении к webhook

```bash
curl -X POST "$N8N_WEBHOOK_URL" \
  -H "Authorization: Bearer $N8N_BEARER_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"message": "ping", "session_id": "test"}'
```

## Обновление приложения

- Docker Compose: `docker compose up -d --build` (в продакшене — с тем же `--profile proxy`, что и при запуске)
- Systemd:

```bash
cd ~/n8n-gradio-chat
source venv/bin/activate
pip install -r requirements.txt --upgrade
sudo systemctl restart n8n-gradio
```

## Остановка

- Docker Compose: `docker compose down` (в продакшене — `docker compose --profile proxy down`, иначе `nginx` и `certbot` останутся работать)
- Systemd: `sudo systemctl stop n8n-gradio`
- Ручной запуск: `Ctrl+C`

## Безопасность

- Не храните токен и пароли в коде — используйте `.env` и переменные окружения (`N8N_BEARER_TOKEN`, `GRADIO_USERS`).
- Держите `.env` в `.gitignore` и `.dockerignore`, чтобы секреты не попадали ни в репозиторий, ни в слои Docker-образа; на хосте выставляйте ему `chmod 600`.
- Каталоги `certbot/` (приватные ключи TLS), `backups/` (архивы с копией `.env`) и `.restore-rollback-*/` исключены из Git — не добавляйте их принудительно.
- В Docker контейнер чата работает без root и capabilities, с корневой ФС только для чтения; по умолчанию его порт опубликован только на `127.0.0.1` — не открывайте `7860` наружу в продакшене, трафик должен идти через `nginx` по HTTPS.
- Список пользователей в `GRADIO_USERS` подходит для небольшого числа учётных записей; в крупном продакшене замените его на БД или внешнюю аутентификацию. Разграничения прав внутри приложения нет: роль в `GRADIO_USERS` ни на что не влияет.
- Используйте длинные случайные Bearer-токены (минимум 32 символа) и ограничивайте доступ к `chat_histories/` и `backups/` (в архивах лежат `.env` и приватные ключи TLS).