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
from typing import Any, Dict, List, Optional, Tuple

import gradio as gr
import requests
from dotenv import load_dotenv

load_dotenv()

# ==================== Конфигурация ====================
HISTORY_DIR = "chat_histories"

RESERVED_KEYS = {"message", "session_id", "history"}
# Роль хранится вместе с паролем, но сейчас ни на что не влияет: все вошедшие
# пользователи имеют одинаковые возможности. Оставлена, чтобы не менять формат GRADIO_USERS
ROLES = {"admin", "user"}

# Значения из .env.example: с ними приложение не стартует
PLACEHOLDER_WEBHOOK_HOSTS = {"example.com", "your-n8n.example.com"}
PLACEHOLDER_BEARER_TOKEN = "your-bearer-token-here"
MIN_BEARER_TOKEN_LENGTH = 32

# Сколько обращений к webhook выполняется одновременно. По умолчанию Gradio обрабатывает
# каждое событие по одному на всех пользователей: при таймауте 120 секунд второй
# пользователь ждёт ответа первого.
WEBHOOK_CONCURRENCY = 10

# Чтение и запись файлов истории сериализуются между потоками, пока обработчики
# отправки работают параллельно
HISTORY_LOCK = threading.Lock()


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


def load_webhook_config() -> Tuple[str, str]:
    """Возвращает адрес и токен webhook, не давая запуститься со значениями-заглушками."""
    url = (os.getenv("N8N_WEBHOOK_URL") or "").strip()
    token = (os.getenv("N8N_BEARER_TOKEN") or "").strip()

    try:
        parsed = urllib.parse.urlsplit(url)
        host = parsed.hostname or ""
    except ValueError:  # например, незакрытые квадратные скобки в адресе
        parsed, host = None, ""

    problems: List[str] = []
    if not url or host in PLACEHOLDER_WEBHOOK_HOSTS:
        problems.append("N8N_WEBHOOK_URL не задан или оставлен значением из .env.example")
    elif parsed is None or parsed.scheme not in ("http", "https"):
        problems.append("N8N_WEBHOOK_URL должен начинаться с http:// или https://")
    elif not host:
        problems.append("в N8N_WEBHOOK_URL не указан хост")
    if not token or token == PLACEHOLDER_BEARER_TOKEN:
        problems.append("N8N_BEARER_TOKEN не задан или оставлен значением из .env.example")
    if problems:
        raise SystemExit(
            "Ошибка в конфигурации webhook: " + "; ".join(problems) + ". "
            "Укажите адрес (production URL, метод POST) и токен Header Auth webhook-ноды n8n "
            "в .env рядом с app.py или в переменных окружения."
        )
    if len(token) < MIN_BEARER_TOKEN_LENGTH:
        print(
            f"Предупреждение: N8N_BEARER_TOKEN короче {MIN_BEARER_TOKEN_LENGTH} символов — "
            "используйте длинный случайный токен.",
            file=sys.stderr,
        )
    return url, token


ensure_writable_dir(HISTORY_DIR)
USERS = load_users()
WEBHOOK_URL, BEARER_TOKEN = load_webhook_config()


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


def create_empty_chat(cid: str) -> Dict[str, Any]:
    return {
        "title": f"Диалог {cid}",
        "messages": [],
        "created": datetime.now().isoformat(),
    }


# ==================== Вызов webhook ====================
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
    message: str,
    session_id: str,
    extra_params: Dict[str, Any],
    history: List[Dict[str, Any]],
) -> str:
    payload = {
        **extra_params,
        "message": message,
        "session_id": session_id,
        "history": history,
    }
    headers = {
        "Authorization": f"Bearer {BEARER_TOKEN}",
        "Content-Type": "application/json",
    }
    try:
        resp = requests.post(WEBHOOK_URL, json=payload, headers=headers, timeout=120)
        resp.raise_for_status()
        if not resp.text.strip():
            return "⚠️ Webhook вернул пустой ответ"
        try:
            data = resp.json()
        except ValueError:
            return resp.text
        return extract_reply_text(data)
    except requests.exceptions.RequestException as e:
        return f"⚠️ Ошибка запроса: {e}"


# ==================== Динамические параметры ====================
def update_param_state(
    state: Optional[Dict[str, Dict[str, str]]],
    row_id: int,
    key_val: Optional[str],
    val_val: Optional[str],
) -> Dict[str, Dict[str, str]]:
    new_state = dict(state) if state else {}
    new_state[str(row_id)] = {
        "key": (key_val or "").strip(),
        "value": (val_val or "").strip(),
    }
    return new_state


def remove_param_row(
    row_ids: Optional[List[int]],
    state: Optional[Dict[str, Dict[str, str]]],
    row_id: int,
) -> Tuple[List[int], Dict[str, Dict[str, str]]]:
    updated_ids = [rid for rid in (row_ids or []) if rid != row_id]
    updated_state = dict(state) if state else {}
    updated_state.pop(str(row_id), None)
    return updated_ids, updated_state


def collect_extra_params(
    row_ids: Optional[List[int]],
    state: Optional[Dict[str, Dict[str, str]]],
) -> Tuple[Dict[str, str], List[str]]:
    params: Dict[str, str] = {}
    ignored: List[str] = []
    state_map = state or {}
    for rid in (row_ids or []):
        row = state_map.get(str(rid))
        if not row:
            continue
        key = row.get("key", "").strip()
        if not key:
            continue
        if key in RESERVED_KEYS:
            ignored.append(key)
            continue
        params[key] = row.get("value", "")
    return params, ignored


# ==================== Основное приложение ====================
with gr.Blocks(title="n8n Chat") as demo:
    current_user = gr.State("anonymous")
    current_session_id = gr.State("")
    current_chat_id = gr.State("")
    param_row_ids_state = gr.State([])
    next_param_id_state = gr.State(0)
    extra_params_state = gr.State({})

    gr.Markdown("## 💬 Чат с n8n Webhook")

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
            # В Gradio 6 остался только формат «messages», а тема задаётся в launch()
            chatbot = gr.Chatbot(
                label="Диалог",
                height=480,
                buttons=["copy"],
                feedback_options=None,
            )

            with gr.Accordion("⚙️ Доп. параметры Webhook (динамически)", open=False):
                btn_add_param = gr.Button("➕ Добавить параметр", size="sm")

                # Значения строк берутся из состояния сессии, переданного параметром:
                # у самого State внутри render доступно только начальное значение
                @gr.render(inputs=[param_row_ids_state, extra_params_state])
                def _render_params(row_ids: List[int], params_state: Dict[str, Dict[str, str]]):
                    for pos, rid in enumerate(row_ids or [], start=1):
                        saved = (params_state or {}).get(str(rid), {})
                        with gr.Row(key=f"param_row_{rid}"):
                            k = gr.Textbox(
                                label=f"Ключ {pos}",
                                placeholder="например: language",
                                value=saved.get("key", ""),
                                key=f"param_key_{rid}",
                                scale=3,
                            )
                            v = gr.Textbox(
                                label=f"Значение {pos}",
                                placeholder="например: ru",
                                value=saved.get("value", ""),
                                key=f"param_val_{rid}",
                                scale=3,
                            )
                            btn_rm = gr.Button(
                                "✖",
                                size="sm",
                                variant="stop",
                                key=f"param_del_{rid}",
                                scale=1,
                            )

                            def _make_change_handler(target_id: int):
                                def _handler(state, k_val, v_val):
                                    return update_param_state(state, target_id, k_val, v_val)

                                return _handler

                            def _make_delete_handler(target_id: int):
                                def _handler(ids, state):
                                    return remove_param_row(ids, state, target_id)

                                return _handler

                            change_handler = _make_change_handler(rid)
                            k.change(
                                change_handler,
                                inputs=[extra_params_state, k, v],
                                outputs=[extra_params_state],
                            )
                            v.change(
                                change_handler,
                                inputs=[extra_params_state, k, v],
                                outputs=[extra_params_state],
                            )
                            btn_rm.click(
                                _make_delete_handler(rid),
                                inputs=[param_row_ids_state, extra_params_state],
                                outputs=[param_row_ids_state, extra_params_state],
                            )

            msg_input = gr.Textbox(
                label="Сообщение",
                placeholder="Введите сообщение и нажмите Enter...",
                lines=2,
            )
            with gr.Row():
                btn_send = gr.Button("📤 Отправить", variant="primary")
                btn_clear = gr.Button("🧹 Очистить отображение")

    # ==================== Обработчики событий ====================
    def on_load(request: gr.Request):
        username = safe_username(getattr(request, "username", None))
        session_id = str(uuid.uuid4())
        with HISTORY_LOCK:
            histories = load_all_histories(username)
            chat_list = list(histories.keys())
            if not chat_list:
                cid = new_chat_id()
                histories[cid] = create_empty_chat(cid)
                save_all_histories(username, histories)
                chat_list = [cid]
        current_cid = chat_list[0]
        initial_msgs = histories.get(current_cid, {}).get("messages", [])
        return (
            username,
            session_id,
            current_cid,
            initial_msgs,
            gr.Dropdown(choices=chat_list, value=current_cid),
            f"Сессия инициализирована · user={username} · session_id={session_id[:8]}...",
        )

    def on_new_chat(username: str):
        user = safe_username(username)
        cid = new_chat_id()
        with HISTORY_LOCK:
            histories = load_all_histories(user)
            histories[cid] = create_empty_chat(cid)
            save_all_histories(user, histories)
        return (
            cid,
            [],
            gr.Dropdown(choices=list(histories.keys()), value=cid),
            f"Создан новый диалог: {cid}",
        )

    def on_load_chat(username: str, selected_cid: Optional[str], current_cid: Optional[str]):
        if not selected_cid:
            return current_cid, gr.update(), "Диалог не выбран"
        histories = load_all_histories(username)
        if selected_cid not in histories:
            return current_cid, gr.update(), "Диалог не найден"
        msgs = histories[selected_cid].get("messages", [])
        return selected_cid, msgs, f"Загружен: {selected_cid} · {len(msgs)} сообщений"

    def on_delete_chat(username: str, selected_cid: Optional[str], current_cid: Optional[str]):
        if not selected_cid:
            return gr.update(), gr.update(), current_cid, "Нечего удалять"
        user = safe_username(username)
        with HISTORY_LOCK:
            histories = load_all_histories(user)
            if selected_cid not in histories:
                return gr.update(), gr.update(), current_cid, "Диалог не найден"
            del histories[selected_cid]
            remaining = list(histories.keys())
            if remaining:
                new_cid = remaining[0]
            else:
                new_cid = new_chat_id()
                histories[new_cid] = create_empty_chat(new_cid)
                remaining = [new_cid]
            save_all_histories(user, histories)
        new_msgs = histories.get(new_cid, {}).get("messages", [])
        return (
            gr.Dropdown(choices=remaining, value=new_cid),
            new_msgs,
            new_cid,
            f"Удалён {selected_cid}. Текущий диалог: {new_cid}",
        )

    def on_add_param(
        row_ids: Optional[List[int]],
        next_id: Optional[int],
    ) -> Tuple[List[int], int]:
        rid = next_id or 0
        updated_ids = list(row_ids or []) + [rid]
        return updated_ids, rid + 1

    def on_send(
        message: str,
        history: Optional[List[Dict[str, Any]]],
        username: Optional[str],
        session_id: Optional[str],
        chat_id: Optional[str],
        row_ids: Optional[List[int]],
        extra_params_state_val: Optional[Dict[str, Dict[str, str]]],
    ):
        text = (message or "").strip()
        if not text:
            return "", history or [], gr.update(), "Введите сообщение"

        user = safe_username(username)
        sid = session_id or str(uuid.uuid4())
        cid = chat_id or new_chat_id()

        extra_params, ignored_keys = collect_extra_params(row_ids, extra_params_state_val)
        webhook_history = normalize_history(history)

        reply = call_webhook(text, sid, extra_params, webhook_history)

        new_pair = [
            {"role": "user", "content": text},
            {"role": "assistant", "content": reply},
        ]
        with HISTORY_LOCK:
            histories = load_all_histories(user)
            if cid not in histories:
                histories[cid] = create_empty_chat(cid)
            # Дописываем к сохранённой истории, а не заменяем её тем, что было на экране:
            # после «Очистить отображение» или отправки из другой вкладки старые сообщения не теряются
            stored = histories[cid].get("messages", [])
            histories[cid]["messages"] = (stored if isinstance(stored, list) else []) + new_pair
            save_all_histories(user, histories)

        status = "Отправлено"
        if ignored_keys:
            status += f" (пропущены системные ключи: {', '.join(ignored_keys)})"

        return (
            "",
            webhook_history + new_pair,
            gr.update(choices=list(histories.keys()), value=cid),
            status,
        )

    def on_clear():
        return [], "Отображение очищено (история остаётся в списке слева)"

    # ==================== Привязка событий ====================
    demo.load(
        on_load,
        inputs=[],
        outputs=[current_user, current_session_id, current_chat_id, chatbot, chat_dropdown, status_box],
    )
    btn_new.click(
        on_new_chat,
        inputs=[current_user],
        outputs=[current_chat_id, chatbot, chat_dropdown, status_box],
    )
    btn_load.click(
        on_load_chat,
        inputs=[current_user, chat_dropdown, current_chat_id],
        outputs=[current_chat_id, chatbot, status_box],
    )
    btn_delete.click(
        on_delete_chat,
        inputs=[current_user, chat_dropdown, current_chat_id],
        outputs=[chat_dropdown, chatbot, current_chat_id, status_box],
    )
    btn_add_param.click(
        on_add_param,
        inputs=[param_row_ids_state, next_param_id_state],
        outputs=[param_row_ids_state, next_param_id_state],
    )
    # Разные пользователи не ждут друг друга: события отправки делят общий лимит
    send_kwargs = {"concurrency_id": "webhook", "concurrency_limit": WEBHOOK_CONCURRENCY}
    btn_send.click(
        on_send,
        inputs=[
            msg_input,
            chatbot,
            current_user,
            current_session_id,
            current_chat_id,
            param_row_ids_state,
            extra_params_state,
        ],
        outputs=[msg_input, chatbot, chat_dropdown, status_box],
        **send_kwargs,
    )
    msg_input.submit(
        on_send,
        inputs=[
            msg_input,
            chatbot,
            current_user,
            current_session_id,
            current_chat_id,
            param_row_ids_state,
            extra_params_state,
        ],
        outputs=[msg_input, chatbot, chat_dropdown, status_box],
        **send_kwargs,
    )
    btn_clear.click(on_clear, outputs=[chatbot, status_box])


if __name__ == "__main__":
    print("Пользователи:", ", ".join(f"{login} ({info['role']})" for login, info in USERS.items()))
    demo.launch(
        auth=[(login, info["password"]) for login, info in USERS.items()],
        auth_message="Войдите, чтобы использовать чат с n8n",
        theme=gr.themes.Soft(),
        share=False,
    )
