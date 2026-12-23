# n8n Gradio Chat

Веб-чат на Gradio для взаимодействия с self-hosted n8n через webhook. Поддерживает аутентификацию по Bearer Token, динамические дополнительные параметры запроса, вход пользователей, передачу `session_id` и сохранение/удаление истории диалогов.

## Содержание

1. [Возможности](#возможности)
2. [Требования](#требования)
3. [Структура проекта](#структура-проекта)
4. [Шаг 1. Проверка n8n webhook через curl](#шаг-1-проверка-n8n-webhook-через-curl)
5. [Шаг 2. Подготовка Python-окружения](#шаг-2-подготовка-python-окружения)
7. [Шаг 3. Установка зависимостей](#шаг-3-установка-зависимостей)
8. [Шаг 4. Настройка переменных окружения](#шаг-4-настройка-переменных-окружения)
9. [Шаг 5. Первый запуск](#шаг-5-первый-запуск)
10. [Шаг 6. Проверка работы](#шаг-6-проверка-работы)
11. [Шаг 7. Доступ из локальной сети](#шаг-7-доступ-из-локальной-сети)
12. [Шаг 8. Автозапуск через systemd](#шаг-8-автозапуск-через-systemd)
13. [Шаг 9. Открытие порта в UFW](#шаг-9-открытие-порта-в-ufw)
14. [Шаг 10 (опционально). Nginx reverse proxy](#шаг-10-опционально-nginx-reverse-proxy)
15. [Шаг 11. Git и контроль версий](#шаг-11-git-и-контроль-версий)
16. [Шаг 12. Резервное копирование](#шаг-12-резервное-копирование)
17. [Настройка n8n-воркфлоу](#настройка-n8n-воркфлоу)
18. [Устранение проблем](#устранение-проблем)
19. [Обновление приложения](#обновление-приложения)
20. [Остановка](#остановка)
21. [Безопасность](#безопасность)

## Возможности

- 💬 Чат-интерфейс на Gradio (`gr.Chatbot`, `type="messages"`)
- 🔐 Аутентификация запросов к n8n через **Header Auth (Bearer token)**
- ⚙️ Динамические дополнительные параметры webhook (добавляются из UI)
- 👤 Вход пользователей (логин/пароль Gradio)
- 🆔 Передача `session_id` в каждый запрос к n8n
- 📂 История диалогов: сохранение, загрузка, удаление
- 🧹 Кнопка очистки отображения без удаления истории

## Требования

- Ubuntu 24.04 (или другая ОС с Python 3.10+)
- Python 3.12 (поставляется с Ubuntu 24.04)
- `curl` для проверки связности
- Настроенный n8n с webhook-воркфлоу
- (Опционально) nginx и certbot для HTTPS

## Структура проекта
n8n-gradio-chat/
├── app.py # Основной код приложения
├── requirements.txt # Зависимости Python
├── .env # Переменные окружения (не коммитить в Git)
├── .gitignore # Исключения для Git
├── README.md # Этот файл
└── chat_histories/ # Каталог с историей диалогов (создаётся автоматически)


## Шаг 1. Проверка n8n webhook через curl

Прежде чем поднимать Gradio, убедитесь, что n8n доступен и отвечает на запросы.

```bash
# Установите curl, если ещё не установлен
sudo apt install curl -y

# Проверьте, что webhook отвечает (замените URL и токен на свои)
curl -X POST "https://ваш-n8n-хост/webhook/чат" \
  -H "Authorization: Bearer ваш-реальный-токен" \
  -H "Content-Type: application/json" \
  -d '{"message": "ping", "session_id": "test-123"}'
```

Ожидаемый результат: JSON с полем output (или reply / text / message).

Если curl возвращает 401 Unauthorized — проверьте токен и настройки Header Auth в n8n.
Если 404 Not Found — проверьте URL webhook (production URL в n8n отличается от test URL).
Если таймаут — проверьте доступность хоста n8n с машины Ubuntu.

## Шаг 2. Подготовка Python-окружения

Обновите пакеты и установите инструменты для виртуальных окружений:

```bash
sudo apt update
sudo apt install python3 python3-pip python3-venv -y
```

Проверьте версию Python:

```bash
python3 --version
```

Ожидается Python 3.12.x.


## Шаг 3. Установка зависимостей

* Создайте виртуальное окружение:

```bash
python3 -m venv venv
source venv/bin/activate
```

После активации в приглашении появится (venv). Все дальнейшие pip install будут устанавливаться внутрь этой папки.

* Установите зависимости:

```bash
pip install -r requirements.txt

#Проверьте установку:
python -c "import gradio; print(gradio.__version__)"
```


## Шаг 4. Настройка переменных окружения

Создайте файл .env:

```bash
cat > .env << 'ENV'
N8N_WEBHOOK_URL=https://ваш-n8n-хост/webhook/чат
N8N_BEARER_TOKEN=ваш-реальный-токен
ENV
```

Отредактируйте значения:

```bash
nano .env
```

Загрузите переменные в текущую сессию:

```bash
set -a
source .env
set +a

# Проверьте, что переменные применились:
echo "URL: $N8N_WEBHOOK_URL"
echo "TOKEN: ${N8N_BEARER_TOKEN:0:10}..."
```

! Важно: файл .env не должен попасть в Git. Он уже добавлен в .gitignore.

## Шаг 5. Первый запуск

Запустите приложение вручную:

```bash
python app.py
```

В терминале появится строка вида: `Running on local URL: http://127.0.0.1:7860`

Откройте этот адрес в браузере — появится форма входа Gradio.

Для остановки нажмите Ctrl+C.


## Шаг 6. Проверка работы

* Откройте http://127.0.0.1:7860 — должна появиться форма входа.
* Войдите под alice / pass123 (или другими учётными данными из USERS в app.py).
* Убедитесь, что в левой панели создался начальный диалог, а в правой работает чат.
* Отправьте тестовое сообщение — ответ должен прийти из n8n.
* Проверьте, что в левой панели появились записи в chat_histories/{username}_histories.json:

```bash
ls -la chat_histories/
cat chat_histories/alice_histories.json
```


## Шаг 7. Доступ из локальной сети

По умолчанию Gradio слушает только 127.0.0.1. 
Чтобы подключиться с других устройств (например, с телефона), измените вызов launch() в конце app.py:

```python
demo.launch(
    auth=[(u, d["password"]) for u, d in USERS.items()],
    server_name="0.0.0.0",   # слушать все сетевые интерфейсы
    server_port=7860,
    share=False,
)
```

Перезапустите приложение:

```bash
python app.py
```

Приложение будет доступно по адресу http://IP-адрес-компа:7860.

Узнать IP-адрес linux:

```bash
ip -4 addr show | grep inet
```

⚠️ Внимание: server_name="0.0.0.0" без аутентификации открывает чат всем в сети. Всегда оставляйте параметр auth включённым.


## Шаг 8. Автозапуск через systemd
Ручной запуск в терминале остановится при закрытии SSH-сессии. 
Чтобы приложение работало постоянно и перезапускалось после сбоев, создайте systemd-сервис.

Создайте файл /etc/systemd/system/n8n-gradio.service:

```bash
sudo nano /etc/systemd/system/n8n-gradio.service
```

Пример содержимого (замените ваш_пользователь на своё имя пользователя):

```ini
[Unit]
Description=n8n Gradio Chat
After=network.target

[Service]
Type=simple
User=ваш_пользователь
WorkingDirectory=/home/ваш_пользователь/n8n-gradio-chat
Environment="PATH=/home/ваш_пользователь/n8n-gradio-chat/venv/bin:/usr/bin:/bin"
EnvironmentFile=/home/ваш_пользователь/n8n-gradio-chat/.env
ExecStart=/home/ваш_пользователь/n8n-gradio-chat/venv/bin/python /home/ваш_пользователь/n8n-gradio-chat/app.py
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Ключевые моменты:
 - ExecStart должен указывать на Python из venv (абсолютный путь), иначе система может подхватить системный Python без Gradio.
 - EnvironmentFile подгрузит N8N_WEBHOOK_URL и N8N_BEARER_TOKEN из .env.
 - Restart=on-failure автоматически поднимет сервис, если он упадёт.

Активируйте и запустите:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now n8n-gradio
```

Проверьте статус:

```bash
sudo systemctl status n8n-gradio
```

Посмотрите последние логи:

```bash
sudo journalctl -u n8n-gradio -n 50 --no-pager
```

Следить за логами в реальном времени:

```bash
sudo journalctl -u n8n-gradio -f
```

## Шаг 9. Открытие порта в UFW

Если на linux (Ubuntu, Mint) включён файрвол UFW и вы хотите подключаться извне, разрешите порт 7860:

```bash
sudo ufw status
sudo ufw allow 7860/tcp
```

Проверьте, что правило добавилось:

```bash
sudo ufw status | grep 7860
```

Если доступ нужен только с самой машины (127.0.0.1), этот шаг не требуется.


## Шаг 10 (опционально). Nginx reverse proxy
Если вы планируете открыть приложение в интернет или использовать домен с HTTPS, поставьте nginx как reverse proxy.

Установка:

```bash
sudo apt install nginx certbot python3-certbot-nginx -y
```

Создайте конфиг /etc/nginx/sites-available/n8n-gradio:

```ini
server {
    listen 80;
    server_name chat.example.com;

    location / {
        proxy_pass http://127.0.0.1:7860;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;
    }
}
```

Активируйте сайт:

```bash
sudo ln -s /etc/nginx/sites-available/n8n-gradio /etc/nginx/sites-enabled/
sudo nginx -t
sudo systemctl reload nginx
```

Получите HTTPS-сертификат:

```bash
sudo certbot --nginx -d chat.example.com
```

После этого приложение будет доступно по https://chat.example.com.

⚠️ Внимание: при работе через nginx измените server_name в app.py на "127.0.0.1" (по умолчанию), чтобы Gradio не был доступен напрямую в обход прокси.