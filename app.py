import hashlib
import json
import os
import re
import sys
import tempfile
import threading
import urllib.parse
import uuid
from datetime import datetime
from typing import Any, Dict, List, NamedTuple, Optional, Set, Tuple

import gradio as gr
import requests
from dotenv import load_dotenv

load_dotenv()

# ==================== Конфигурация ====================
HISTORY_DIR = "chat_histories"

# Роль хранится вместе с паролем, но сейчас ни на что не влияет: все вошедшие
# пользователи имеют одинаковые возможности. Оставлена, чтобы не менять формат GRADIO_USERS
ROLES = {"admin", "user"}

# Значения из .env.example: с ними приложение не стартует
PLACEHOLDER_WEBHOOK_HOSTS = {"example.com", "your-n8n.example.com"}
PLACEHOLDER_BEARER_TOKEN = "your-bearer-token-here"
MIN_BEARER_TOKEN_LENGTH = 32

# Сколько строк «ключ + значение» в блоке «Доп. параметры Webhook»
EXTRA_PARAM_ROWS = 3

# Поля запроса, которые приложение формирует само. В «Доп. параметрах» они игнорируются;
# имена поля сообщения и ключа сессии агента добавляются к ним при отправке.
# history уходит в запрос любого агента, поэтому не может быть его MESSAGE_KEY/SESSION_KEY
FIXED_KEYS = {"history"}
RESERVED_KEYS = {"message", "session_id"} | FIXED_KEYS

# Агент в .env — переменные N8N_WEBHOOK_N_<СУФФИКС>, N — номер с 1
ENDPOINT_VAR = re.compile(r"^N8N_WEBHOOK_(\d+)_(URL|NAME|TOKEN|MESSAGE_KEY|SESSION_KEY|PARAMS)$")
# Имя поля JSON в запросе: как к нему обращается выражение n8n (body.session_id)
FIELD_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Сколько обращений к webhook выполняется одновременно. По умолчанию Gradio обрабатывает
# каждое событие по одному на всех пользователей: пока один ждёт ответа агента, второй
# ждёт первого.
WEBHOOK_CONCURRENCY = 10

# Сколько секунд ждать ответ агента (WEBHOOK_TIMEOUT в .env). Агент с LLM отвечает
# и дольше двух минут: чат к этому времени покажет ошибку, а n8n всё равно завершит запуск
# и сохранит реплику в памяти агента
DEFAULT_WEBHOOK_TIMEOUT = 120

# Чтение и запись файлов истории сериализуются между потоками, пока обработчики
# отправки работают параллельно
HISTORY_LOCK = threading.Lock()


class Endpoint(NamedTuple):
    """AI-агент n8n: вебхук, токен и имена полей JSON, которые ждёт его workflow."""

    name: str
    url: str
    token: str
    message_key: str  # поле с текстом сообщения (в ноде AI Agent — «User Message»)
    session_key: str  # поле с ключом сессии (в ноде Postgres Chat Memory — «Key»)
    params: Tuple[Tuple[str, str], ...]  # начальные значения строк «Доп. параметров»


def ensure_writable_dir(path: str) -> None:
    try:
        os.makedirs(path, exist_ok=True)
        writable = os.access(path, os.W_OK | os.X_OK)
    except OSError:
        writable = False
    if not writable:
        raise SystemExit(
            f"Каталог истории «{os.path.abspath(path)}» недоступен для записи.\n"
            "В Docker он должен принадлежать пользователю образа (по умолчанию UID/GID 1000): "
            "выполните sudo chown -R 1000:1000 chat_histories либо задайте APP_UID/APP_GID в .env "
            "(id -u и id -g) и пересоберите образ командой docker compose up -d --build."
        )


def parse_users(raw: Optional[str]) -> Dict[str, Dict[str, str]]:
    """Разбирает GRADIO_USERS: записи через запятую в формате login:password[:role]."""
    users: Dict[str, Dict[str, str]] = {}
    for number, entry in enumerate((raw or "").split(","), start=1):
        entry = entry.strip()
        if not entry:
            continue
        parts = entry.split(":")
        login = parts[0].strip()
        password, role = parts[1], "user"
        if len(parts) >= 3:
            # Пароль с «:» допустим только с явной ролью в конце
            password, role = ":".join(parts[1:-1]), parts[-1].strip()
            if role not in ROLES:
                raise ValueError(
                    f"запись {number} ({login}): неизвестная роль (допустимо admin или user). "
                    "Если пароль содержит «:», роль нужно указать явно"
                )
        if not login or not password:
            raise ValueError(f"запись {number}: пустой логин или пароль")
        if login in users:
            raise ValueError(f"запись {number}: логин «{login}» повторяется")
        users[login] = {"password": password, "role": role}
    if not users:
        raise ValueError("не задана ни одна учётная запись")
    return users


def load_users() -> Dict[str, Dict[str, str]]:
    try:
        return parse_users(os.getenv("GRADIO_USERS"))
    except ValueError as e:
        raise SystemExit(
            f"Ошибка в GRADIO_USERS: {e}. "
            "Ожидаемый формат: login:password[:role] через запятую."
        ) from None


def validate_webhook_url(raw: Optional[str], label: str) -> str:
    url = (raw or "").strip()
    try:
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname or ""
    except ValueError:  # например, незакрытые квадратные скобки в адресе
        parsed, host = None, ""
    if not url or host in PLACEHOLDER_WEBHOOK_HOSTS:
        raise ValueError(f"{label} не задан или оставлен значением из .env.example")
    if parsed is None or parsed.scheme not in ("http", "https"):
        raise ValueError(f"{label} должен начинаться с http:// или https://")
    if not host:
        raise ValueError(f"в {label} не указан хост")
    return url


def validate_token(raw: Optional[str], label: str) -> str:
    token = (raw or "").strip()
    if not token or token == PLACEHOLDER_BEARER_TOKEN:
        raise ValueError(f"{label} не задан или оставлен значением из .env.example")
    if len(token) < MIN_BEARER_TOKEN_LENGTH:
        print(
            f"Предупреждение: {label} короче {MIN_BEARER_TOKEN_LENGTH} символов — "
            "используйте длинный случайный токен.",
            file=sys.stderr,
        )
    return token


def validate_field_key(raw: Optional[str], label: str) -> str:
    key = (raw or "").strip()
    if not FIELD_KEY.fullmatch(key):
        raise ValueError(f"{label} = «{key}» — ожидается имя поля из латинских букв, цифр и знака _")
    return key


def webhook_slug(url: str) -> str:
    """Короткое имя агента по адресу вебхука: последний сегмент пути (…/webhook/car-assistant → car-assistant)."""
    parsed = urllib.parse.urlsplit(url)
    segment = parsed.path.rstrip("/").rsplit("/", 1)[-1] or parsed.netloc
    return re.sub(r"[^A-Za-z0-9_-]", "_", segment)[:64]


def parse_endpoint_params(raw: Optional[str], label: str, reserved: Set[str]) -> Tuple[Tuple[str, str], ...]:
    """Разбирает N8N_WEBHOOK_N_PARAMS: пары «ключ=значение» через запятую.

    Значение может быть пустым: тогда в строке «Доп. параметров» заполнен только ключ,
    а значение вводит пользователь.
    """
    if not (raw or "").strip():
        return ()
    pairs: Dict[str, str] = {}
    for entry in raw.split(","):
        key, _, value = entry.strip().partition("=")
        if not FIELD_KEY.fullmatch(key):
            raise ValueError(f"{label}: «{entry.strip()}» — ожидается пара ключ=значение")
        if key in reserved or key in pairs:
            raise ValueError(f"{label}: ключ «{key}» повторяется или совпадает с полем, которое формирует приложение")
        pairs[key] = value.strip()
    if len(pairs) > EXTRA_PARAM_ROWS:
        raise ValueError(f"{label}: не больше {EXTRA_PARAM_ROWS} пар — столько строк в блоке «Доп. параметры»")
    return tuple(pairs.items())


def parse_endpoint(number: int, values: Dict[str, str], common_token: str) -> Endpoint:
    prefix = f"N8N_WEBHOOK_{number}_"
    url = validate_webhook_url(values.get("URL"), prefix + "URL")
    name = (values.get("NAME") or "").strip() or webhook_slug(url)
    token = validate_token(
        (values.get("TOKEN") or "").strip() or common_token,
        f"токен агента «{name}» ({prefix}TOKEN, иначе N8N_BEARER_TOKEN)",
    )
    message_key = validate_field_key(values.get("MESSAGE_KEY") or "message", prefix + "MESSAGE_KEY")
    session_key = validate_field_key(values.get("SESSION_KEY") or "session_id", prefix + "SESSION_KEY")
    if message_key == session_key or message_key in FIXED_KEYS or session_key in FIXED_KEYS:
        raise ValueError(
            f"{prefix}MESSAGE_KEY и {prefix}SESSION_KEY должны различаться "
            f"и не совпадать с полем {', '.join(sorted(FIXED_KEYS))}"
        )
    params = parse_endpoint_params(values.get("PARAMS"), prefix + "PARAMS", RESERVED_KEYS | {message_key, session_key})
    return Endpoint(name, url, token, message_key, session_key, params)


def load_endpoints() -> List[Endpoint]:
    """Читает агентов N8N_WEBHOOK_N_*; порядок номеров — порядок в списке чата."""
    common_token = (os.getenv("N8N_BEARER_TOKEN") or "").strip()
    declared: Dict[int, Dict[str, str]] = {}
    for name, value in os.environ.items():
        match = ENDPOINT_VAR.match(name)
        if match:
            declared.setdefault(int(match.group(1)), {})[match.group(2)] = value

    if not declared:
        raise ValueError("не задан ни один агент (N8N_WEBHOOK_1_URL)")

    numbers = sorted(declared)
    if numbers != list(range(1, len(numbers) + 1)):
        raise ValueError("номера агентов должны идти подряд с 1 (заданы: " + ", ".join(map(str, numbers)) + ")")

    endpoints, problems = [], []
    for number in numbers:
        try:
            endpoints.append(parse_endpoint(number, declared[number], common_token))
        except ValueError as e:
            problems.append(str(e))
    seen: Dict[str, str] = {}
    for endpoint in endpoints:
        if endpoint.url in seen:
            problems.append(f"у агентов «{seen[endpoint.url]}» и «{endpoint.name}» один адрес вебхука")
        seen[endpoint.url] = endpoint.name
    if problems:
        raise ValueError("; ".join(problems))
    return endpoints


def load_webhook_config() -> List[Endpoint]:
    """Возвращает список агентов, не давая запуститься со значениями-заглушками."""
    try:
        return load_endpoints()
    except ValueError as e:
        raise SystemExit(
            "Ошибка в конфигурации webhook: " + str(e) + ". "
            "Укажите агентов n8n (N8N_WEBHOOK_N_NAME и N8N_WEBHOOK_N_URL — production URL, метод POST) "
            "и токен Header Auth их webhook-нод (N8N_BEARER_TOKEN либо N8N_WEBHOOK_N_TOKEN) "
            "в .env рядом с app.py или в переменных окружения."
        ) from None


def load_webhook_timeout() -> int:
    raw = (os.getenv("WEBHOOK_TIMEOUT") or "").strip()
    if not raw:
        return DEFAULT_WEBHOOK_TIMEOUT
    if not raw.isdigit() or int(raw) <= 0:
        raise SystemExit(
            f"Ошибка в конфигурации webhook: WEBHOOK_TIMEOUT = «{raw}» — ожидается целое число секунд. "
            "Значение задаётся в .env рядом с app.py или в переменных окружения."
        )
    return int(raw)


ensure_writable_dir(HISTORY_DIR)
USERS = load_users()
ENDPOINTS = load_webhook_config()
DEFAULT_ENDPOINT = ENDPOINTS[0]
WEBHOOK_TIMEOUT = load_webhook_timeout()


# ==================== Управление историей ====================
def safe_username(username: Optional[str]) -> str:
    login = username or "anonymous"
    safe = re.sub(r"[^a-zA-Z0-9_.-]", "_", login)
    if safe != login:
        # Спецсимволы заменены: добавляем хеш исходного логина, чтобы разные логины
        # (например, кириллицей) не получили один и тот же файл истории
        safe = f"{safe}-{hashlib.sha1(login.encode('utf-8')).hexdigest()[:8]}"
    return safe


def history_path(username: Optional[str]) -> str:
    return os.path.join(HISTORY_DIR, f"{safe_username(username)}_histories.json")


def load_all_histories(username: Optional[str]) -> Dict[str, Dict[str, Any]]:
    path = history_path(username)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_all_histories(username: Optional[str], histories: Dict[str, Dict[str, Any]]) -> None:
    target = history_path(username)
    fd, tmp_path = tempfile.mkstemp(dir=HISTORY_DIR, prefix=".tmp_", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(histories, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, target)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def new_chat_id() -> str:
    return str(uuid.uuid4())[:8]


def create_empty_chat(cid: str, endpoint: Endpoint) -> Dict[str, Any]:
    return {
        "title": f"Диалог {cid}",
        "messages": [],
        "created": datetime.now().isoformat(),
        # С каким агентом ведётся диалог: при открытии диалога выбирается тот же агент
        "agent": endpoint.url,
        # «Доп. параметры» последнего сообщения появляются после первой отправки
    }


def find_endpoint(url: Optional[str]) -> Optional[Endpoint]:
    for endpoint in ENDPOINTS:
        if endpoint.url == (url or "").strip():
            return endpoint
    return None


def chat_endpoint(chat: Dict[str, Any]) -> Endpoint:
    """Агент диалога; если он больше не настроен — агент по умолчанию."""
    return find_endpoint(chat.get("agent")) or DEFAULT_ENDPOINT


def chat_params(chat: Dict[str, Any], endpoint: Endpoint) -> Dict[str, str]:
    """Строки «Доп. параметров» диалога: последние отправленные, иначе начальные значения агента."""
    params = chat.get("params")
    if isinstance(params, dict):
        return {str(key): str(value) for key, value in params.items()}
    return dict(endpoint.params)


def chat_choices(histories: Dict[str, Dict[str, Any]]) -> List[Tuple[str, str]]:
    """Варианты списка диалогов: подпись с агентом и id диалога."""
    return [(f"{chat_endpoint(chat).name} · {cid}", cid) for cid, chat in histories.items()]


def fill_param_rows(params: Dict[str, str]) -> List[str]:
    """Значения полей строк «Доп. параметров»: параметры по порядку, остальные строки пустые."""
    values = list(params.items())[:EXTRA_PARAM_ROWS] + [("", "")] * EXTRA_PARAM_ROWS
    return [part for pair in values[:EXTRA_PARAM_ROWS] for part in pair]


# ==================== Вызов webhook ====================
def build_session_id(endpoint: Endpoint, username: str, chat_id: str) -> str:
    """Ключ сессии для n8n: один диалог с одним агентом — одна нить памяти.

    Агенты стека хранят память в одной таблице n8n_chat_histories, поэтому в ключ входят
    агент, пользователь и диалог. Ключ привязан к диалогу, а не к загрузке страницы:
    пока открыт тот же диалог, агент в n8n помнит его контекст.
    """
    return f"{webhook_slug(endpoint.url)}:{username[:64]}:{chat_id}"


def normalize_history(history: Optional[List[Dict[str, Any]]]) -> List[Dict[str, str]]:
    """Приводит историю к виду [{"role": ..., "content": "<строка>"}].

    Gradio 6 отдаёт сообщения из Chatbot как content-список частей
    ([{"type": "text", "text": ...}]) с ключами metadata и options.
    """
    normalized: List[Dict[str, str]] = []
    for msg in history or []:
        if not isinstance(msg, dict):
            continue
        content = msg.get("content")
        if isinstance(content, list):
            content = "".join(
                part.get("text", "") if isinstance(part, dict) else str(part) for part in content
            )
        elif not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False)
        normalized.append({"role": msg.get("role"), "content": content})
    return normalized


def extract_reply_text(data: Any) -> str:
    if isinstance(data, list) and data:
        data = data[0]
    if isinstance(data, dict):
        for field in ("output", "reply", "text", "message"):
            val = data.get(field)
            if val is not None and val != "":
                return val if isinstance(val, str) else json.dumps(val, ensure_ascii=False)
        return json.dumps(data, ensure_ascii=False)
    if isinstance(data, str):
        return data
    return json.dumps(data, ensure_ascii=False)


def call_webhook(
    endpoint: Endpoint,
    message: str,
    session_id: str,
    extra_params: Dict[str, Any],
    history: List[Dict[str, Any]],
) -> str:
    payload = {
        **extra_params,
        endpoint.message_key: message,
        endpoint.session_key: session_id,
        "history": history,
    }
    headers = {
        "Authorization": f"Bearer {endpoint.token}",
        "Content-Type": "application/json",
    }
    try:
        resp = requests.post(endpoint.url, json=payload, headers=headers, timeout=WEBHOOK_TIMEOUT)
        resp.raise_for_status()
        if not resp.text.strip():
            return "⚠️ Webhook вернул пустой ответ"
        try:
            data = resp.json()
        except ValueError:
            return resp.text
        return extract_reply_text(data)
    except requests.exceptions.Timeout:
        return (
            f"⚠️ Превышено время ожидания ответа ({WEBHOOK_TIMEOUT} с). Если запуск в n8n завершился, "
            "агент запомнил это сообщение; его ответ — в Executions n8n."
        )
    except requests.exceptions.RequestException as e:
        return f"⚠️ Ошибка запроса: {e}"


def collect_extra_params(
    rows: List[Tuple[Optional[str], Optional[str]]],
    endpoint: Endpoint,
) -> Tuple[Dict[str, str], List[str]]:
    """Возвращает параметры строк «Доп. параметров» и причины, по которым строка не отправлена.

    Строка уходит в запрос, только если заполнены и ключ, и значение. Ключ не может
    совпадать с полями, которые приложение формирует само.
    """
    params: Dict[str, str] = {}
    skipped: List[str] = []
    reserved = RESERVED_KEYS | {endpoint.message_key, endpoint.session_key}
    for key_raw, value_raw in rows:
        key, value = (key_raw or "").strip(), (value_raw or "").strip()
        if not key and not value:
            continue
        if not key or not value:
            skipped.append(f"«{key or value}» — {'не заполнен ключ' if not key else 'не заполнено значение'}")
        elif key in reserved:
            skipped.append(f"«{key}» — системное поле")
        else:
            if key in params:
                skipped.append(f"«{key}» — ключ повторяется, отправлено последнее значение")
            params[key] = value
    return params, skipped


# ==================== Основное приложение ====================
with gr.Blocks(title="n8n Chat") as demo:
    current_user = gr.State("anonymous")
    current_chat_id = gr.State("")
    # Вебхук агента, с которым ведётся текущий диалог
    current_agent = gr.State(DEFAULT_ENDPOINT.url)

    gr.Markdown("## 💬 Чат с AI-агентами n8n")

    with gr.Row():
        with gr.Column(scale=1):
            gr.Markdown("### 📂 История диалогов")
            chat_dropdown = gr.Dropdown(
                label="Выбрать диалог",
                choices=[],
                interactive=True,
                value=None,
            )
            with gr.Row():
                btn_load = gr.Button("📥 Загрузить", size="sm")
                btn_delete = gr.Button("🗑️ Удалить", size="sm", variant="stop")
            btn_new = gr.Button("➕ Новый диалог", variant="primary")
            status_box = gr.Textbox(label="Статус", interactive=False, value="Готово")

        with gr.Column(scale=3):
            agent_dropdown = gr.Dropdown(
                label="🤖 AI-агент",
                info="У каждого агента — своя память диалога в n8n. Другой агент начинает новый диалог.",
                choices=[(endpoint.name, endpoint.url) for endpoint in ENDPOINTS],
                value=DEFAULT_ENDPOINT.url,
                interactive=True,
            )
            # В Gradio 6 остался только формат «messages», а тема задаётся в launch()
            chatbot = gr.Chatbot(
                label="Диалог",
                height=480,
                buttons=["copy"],
                feedback_options=None,
            )

            with gr.Accordion("⚙️ Доп. параметры Webhook", open=False):
                gr.Markdown("Параметры уходят в JSON запроса, если заполнены и ключ, и значение.")
                PARAM_COMPONENTS: List[gr.components.Component] = []
                for pos in range(1, EXTRA_PARAM_ROWS + 1):
                    with gr.Row():
                        PARAM_COMPONENTS.append(
                            gr.Textbox(label=f"Ключ {pos}", placeholder="например: city", scale=3)
                        )
                        PARAM_COMPONENTS.append(
                            gr.Textbox(label=f"Значение {pos}", placeholder="например: 29", scale=3)
                        )

            msg_input = gr.Textbox(
                label="Сообщение",
                placeholder="Введите сообщение и нажмите Enter...",
                lines=2,
            )
            with gr.Row():
                btn_send = gr.Button("📤 Отправить", variant="primary")
                btn_clear = gr.Button("🧹 Очистить отображение")

    # Выходы обработчиков, которые делают текущим другой диалог: всё, что зависит от диалога
    OPEN_OUTPUTS = [current_chat_id, current_agent, chatbot, chat_dropdown, agent_dropdown, *PARAM_COMPONENTS, status_box]

    # ==================== Обработчики событий ====================
    def nothing_changed(current_cid: str, status: str):
        """Оставить всё как есть, кроме статуса."""
        return (current_cid, *([gr.update()] * (len(OPEN_OUTPUTS) - 2)), status)

    def open_dialog(cid: str, histories: Dict[str, Dict[str, Any]], status: str):
        """Выход для обработчиков, которые делают текущим диалог cid: его агент и «Доп. параметры»."""
        chat = histories.get(cid, {})
        endpoint = chat_endpoint(chat)
        return (
            cid,
            endpoint.url,
            chat.get("messages", []),
            gr.update(choices=chat_choices(histories), value=cid),
            gr.update(value=endpoint.url),
            *fill_param_rows(chat_params(chat, endpoint)),
            status,
        )

    def on_load(request: gr.Request):
        username = safe_username(getattr(request, "username", None))
        with HISTORY_LOCK:
            histories = load_all_histories(username)
            if not histories:
                cid = new_chat_id()
                histories[cid] = create_empty_chat(cid, DEFAULT_ENDPOINT)
                save_all_histories(username, histories)
        current_cid = next(iter(histories))
        endpoint = chat_endpoint(histories[current_cid])
        session_id = build_session_id(endpoint, username, current_cid)
        return (
            username,
            *open_dialog(current_cid, histories, f"Готово · агент: {endpoint.name} · user={username} · session_id: {session_id}"),
        )

    def on_new_chat(username: str, agent_url: Optional[str]):
        endpoint = find_endpoint(agent_url) or DEFAULT_ENDPOINT
        user = safe_username(username)
        cid = new_chat_id()
        with HISTORY_LOCK:
            histories = load_all_histories(user)
            histories[cid] = create_empty_chat(cid, endpoint)
            save_all_histories(user, histories)
        return open_dialog(cid, histories, f"Создан новый диалог с агентом «{endpoint.name}»: {cid}")

    def on_agent_change(agent_url: Optional[str], username: str, current_cid: Optional[str], current_agent: str):
        """Выбор агента: пустой текущий диалог переходит к нему, иначе начинается новый диалог."""
        endpoint = find_endpoint(agent_url)
        if endpoint is None:
            # Список очищен: показываем в нём агента текущего диалога
            return (
                current_cid,
                gr.update(),
                gr.update(),
                gr.update(),
                gr.update(value=current_agent or DEFAULT_ENDPOINT.url),
                *([gr.update()] * len(PARAM_COMPONENTS)),
                "Агент не выбран",
            )
        user = safe_username(username)
        with HISTORY_LOCK:
            histories = load_all_histories(user)
            chat = histories.get(current_cid or "")
            if chat is None:
                # Текущего диалога нет (например, его удалили из другой вкладки)
                cid = new_chat_id()
                histories[cid] = create_empty_chat(cid, endpoint)
                status = f"Создан новый диалог с агентом «{endpoint.name}»: {cid}"
            elif not chat.get("messages"):
                # Пустой диалог не плодим копиями: он просто переходит к выбранному агенту
                cid = current_cid
                chat["agent"] = endpoint.url
                chat.pop("params", None)
                status = f"Диалог {cid} теперь с агентом «{endpoint.name}»"
            else:
                cid = new_chat_id()
                histories[cid] = create_empty_chat(cid, endpoint)
                status = f"Создан новый диалог с агентом «{endpoint.name}»: {cid}"
            save_all_histories(user, histories)
        return open_dialog(cid, histories, status)

    def on_load_chat(username: str, selected_cid: Optional[str], current_cid: Optional[str]):
        if not selected_cid:
            return nothing_changed(current_cid, "Диалог не выбран")
        histories = load_all_histories(safe_username(username))
        if selected_cid not in histories:
            return nothing_changed(current_cid, "Диалог не найден")
        msgs = histories[selected_cid].get("messages", [])
        return open_dialog(selected_cid, histories, f"Загружен: {selected_cid} · {len(msgs)} сообщений")

    def on_delete_chat(username: str, selected_cid: Optional[str], current_cid: Optional[str]):
        if not selected_cid:
            return (*([gr.update()] * (len(OPEN_OUTPUTS) - 1)), "Нечего удалять")
        user = safe_username(username)
        with HISTORY_LOCK:
            histories = load_all_histories(user)
            if selected_cid not in histories:
                return nothing_changed(current_cid, "Диалог не найден")
            del histories[selected_cid]
            remaining = list(histories.keys())
            new_cid = remaining[0] if remaining else new_chat_id()
            histories.setdefault(new_cid, create_empty_chat(new_cid, DEFAULT_ENDPOINT))
            save_all_histories(user, histories)
        return open_dialog(new_cid, histories, f"Удалён {selected_cid}. Текущий диалог: {new_cid}")

    def on_send(
        message: str,
        history: Optional[List[Dict[str, Any]]],
        username: Optional[str],
        chat_id: Optional[str],
        agent_url: Optional[str],
        *param_values: Optional[str],
    ):
        text = (message or "").strip()
        if not text:
            return "", history or [], gr.update(), gr.update(), "Введите сообщение"

        user = safe_username(username)
        cid = chat_id or new_chat_id()
        endpoint = find_endpoint(agent_url) or DEFAULT_ENDPOINT

        extra_params, skipped = collect_extra_params(
            list(zip(param_values[0::2], param_values[1::2])), endpoint
        )
        webhook_history = normalize_history(history)
        session_id = build_session_id(endpoint, user, cid)

        reply = call_webhook(endpoint, text, session_id, extra_params, webhook_history)

        new_pair = [
            {"role": "user", "content": text},
            {"role": "assistant", "content": reply},
        ]
        with HISTORY_LOCK:
            histories = load_all_histories(user)
            if cid not in histories:
                histories[cid] = create_empty_chat(cid, endpoint)
            # Дописываем к сохранённой истории, а не заменяем её тем, что было на экране:
            # после «Очистить отображение» или отправки из другой вкладки старые сообщения не теряются
            stored = histories[cid].get("messages", [])
            histories[cid]["messages"] = (stored if isinstance(stored, list) else []) + new_pair
            # Агент и параметры запоминаются: при открытии диалога выбираются они же,
            # и агент получает тот же ключ сессии и тот же контекст
            histories[cid]["agent"] = endpoint.url
            histories[cid]["params"] = extra_params
            save_all_histories(user, histories)

        status = f"Отправлено · агент: {endpoint.name} · session_id: {session_id}"
        if skipped:
            status += " (не отправлены: " + "; ".join(skipped) + ")"

        return (
            "",
            webhook_history + new_pair,
            gr.update(choices=chat_choices(histories), value=cid),
            gr.update(value=endpoint.url),
            status,
        )

    def on_clear():
        return [], "Отображение очищено (история остаётся в списке слева, память агента в n8n — тоже)"

    # ==================== Привязка событий ====================
    demo.load(
        on_load,
        inputs=[],
        outputs=[current_user, *OPEN_OUTPUTS],
    )
    btn_new.click(
        on_new_chat,
        inputs=[current_user, current_agent],
        outputs=OPEN_OUTPUTS,
    )
    # Обновление списка агента из обработчиков событие не вызывает — только выбор пользователем
    agent_dropdown.change(
        on_agent_change,
        inputs=[agent_dropdown, current_user, current_chat_id, current_agent],
        outputs=OPEN_OUTPUTS,
    )
    btn_load.click(
        on_load_chat,
        inputs=[current_user, chat_dropdown, current_chat_id],
        outputs=OPEN_OUTPUTS,
    )
    btn_delete.click(
        on_delete_chat,
        inputs=[current_user, chat_dropdown, current_chat_id],
        outputs=OPEN_OUTPUTS,
    )
    # Разные пользователи не ждут друг друга: события отправки делят общий лимит
    send_kwargs = {"concurrency_id": "webhook", "concurrency_limit": WEBHOOK_CONCURRENCY}
    send_inputs = [msg_input, chatbot, current_user, current_chat_id, current_agent, *PARAM_COMPONENTS]
    send_outputs = [msg_input, chatbot, chat_dropdown, agent_dropdown, status_box]
    btn_send.click(
        on_send,
        inputs=send_inputs,
        outputs=send_outputs,
        **send_kwargs,
    )
    msg_input.submit(
        on_send,
        inputs=send_inputs,
        outputs=send_outputs,
        **send_kwargs,
    )
    btn_clear.click(on_clear, outputs=[chatbot, status_box])


if __name__ == "__main__":
    print("Пользователи:", ", ".join(f"{login} ({info['role']})" for login, info in USERS.items()))
    print("Агенты:", "; ".join(f"{e.name} → {e.url} [{e.message_key}/{e.session_key}]" for e in ENDPOINTS))
    demo.launch(
        auth=[(login, info["password"]) for login, info in USERS.items()],
        auth_message="Войдите, чтобы использовать чат с n8n",
        theme=gr.themes.Soft(),
        share=False,
    )
