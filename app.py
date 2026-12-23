import gradio as gr
import requests
import json
import uuid
import os
from datetime import datetime
from typing import List, Dict, Any, Optional

# ==================== Конфигурация ====================
WEBHOOK_URL = os.getenv("N8N_WEBHOOK_URL", "https://your-n8n.example.com/webhook/chat")
BEARER_TOKEN = os.getenv("N8N_BEARER_TOKEN", "your-bearer-token-here")
HISTORY_DIR = "chat_histories"
os.makedirs(HISTORY_DIR, exist_ok=True)

# База пользователей (в продакшене замените на реальную БД/внешнюю аутентификацию)
USERS = {
    "dmitri.volkov": {"password": "pass123", "role": "admin"},
    "test": {"password": "pass456", "role": "user"},
}


# ==================== Управление историей ====================
def history_path(username: str) -> str:
    return os.path.join(HISTORY_DIR, f"{username}_histories.json")


def load_all_histories(username: str) -> Dict[str, Dict]:
    path = history_path(username)
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_all_histories(username: str, histories: Dict[str, Dict]):
    with open(history_path(username), "w", encoding="utf-8") as f:
        json.dump(histories, f, ensure_ascii=False, indent=2)


def new_chat_id() -> str:
    return str(uuid.uuid4())[:8]


# ==================== Вызов webhook ====================
def call_webhook(
    message: str,
    session_id: str,
    extra_params: Dict[str, Any],
    history: List[Dict],
) -> str:
    payload = {
        "message": message,
        "session_id": session_id,
        "history": history,
        **extra_params,  # динамические доп. параметры кладём на верхний уровень
    }
    headers = {
        "Authorization": f"Bearer {BEARER_TOKEN}",
        "Content-Type": "application/json",
    }
    try:
        resp = requests.post(WEBHOOK_URL, json=payload, headers=headers, timeout=120)
        resp.raise_for_status()
        data = resp.json()
        # Поддержка распространённых полей ответа n8n
        return (
            data.get("output")
            or data.get("reply")
            or data.get("text")
            or data.get("message")
            or json.dumps(data, ensure_ascii=False)
        )
    except requests.exceptions.RequestException as e:
        return f"⚠️ Ошибка запроса: {e}"
    except ValueError as e:
        return f"⚠️ Ошибка разбора ответа: {e}"


# ==================== Динамические параметры ====================
def collect_extra_params(param_count: int, *values) -> Dict[str, Any]:
    """Собирает непустые пары key/value из динамических полей"""
    params = {}
    for i in range(param_count):
        key = values[i * 2]
        val = values[i * 2 + 1]
        if key and key.strip():
            params[key.strip()] = val.strip() if val else ""
    return params


# ==================== Основное приложение ====================
with gr.Blocks(title="n8n Chat", theme=gr.themes.Soft()) as demo:

    # Состояния сессии: текущий пользователь, session_id, id диалога, счётчик параметров
    current_user = gr.State(None)          # type: ignore
    current_session_id = gr.State(None)    # type: ignore
    current_chat_id = gr.State(None)       # type: ignore
    param_count_state = gr.State(0)        # type: ignore

    gr.Markdown("## 💬 Чат с n8n Webhook")

    with gr.Row():
        # ---------- Левая колонка: история ----------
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

        # ---------- Правая колонка: чат ----------
        with gr.Column(scale=3):
            chatbot = gr.Chatbot(
                label="Диалог",
                type="messages",
                height=480,
                show_copy_button=True,
            )

            # Блок динамических доп. параметров
            with gr.Accordion("⚙️ Доп. параметры Webhook (динамически)", open=False):
                btn_add_param = gr.Button("➕ Добавить параметр", size="sm")
                param_container = gr.Column()

                @gr.render(inputs=[param_count_state])
                def _render_params(count):
                    for i in range(count):
                        with gr.Row(key=f"param_row_{i}"):
                            gr.Textbox(
                                label=f"Ключ параметра {i+1}",
                                placeholder="например: language",
                                key=f"param_key_{i}",
                                scale=3,
                            )
                            gr.Textbox(
                                label=f"Значение {i+1}",
                                placeholder="например: ru",
                                key=f"param_val_{i}",
                                scale=3,
                            )

            # Ввод сообщения
            msg_input = gr.Textbox(
                label="Сообщение",
                placeholder="Введите сообщение и нажмите Enter...",
                lines=2,
            )
            with gr.Row():
                btn_send = gr.Button("📤 Отправить", variant="primary")
                btn_clear = gr.Button("🧹 Очистить отображение")

    # ==================== Обработчики событий ====================

    def on_load(username: str):
        """При загрузке страницы: инициализация session_id и загрузка списка историй"""
        session_id = str(uuid.uuid4())
        histories = load_all_histories(username)
        chat_list = list(histories.keys())
        if not chat_list:
            cid = new_chat_id()
            histories[cid] = {
                "title": f"Диалог {cid}",
                "messages": [],
                "created": datetime.now().isoformat(),
            }
            save_all_histories(username, histories)
            chat_list = [cid]
            current_cid = cid
        else:
            current_cid = chat_list[0]
        return (
            session_id,
            current_cid,
            gr.Dropdown(choices=chat_list, value=current_cid),
            f"Сессия инициализирована · session_id={session_id[:8]}...",
        )

    def on_new_chat(username: str, session_id: str):
        """Создать новый диалог"""
        cid = new_chat_id()
        histories = load_all_histories(username)
        histories[cid] = {
            "title": f"Диалог {cid}",
            "messages": [],
            "created": datetime.now().isoformat(),
        }
        save_all_histories(username, histories)
        return (
            cid,
            [],
            gr.Dropdown(choices=list(histories.keys()), value=cid),
            f"Создан новый диалог: {cid}",
        )

    def on_load_chat(username: str, selected_cid: Optional[str]):
        """Загрузить выбранный диалог из истории"""
        if not selected_cid:
            return gr.update(), [], "Диалог не выбран"
        histories = load_all_histories(username)
        if selected_cid not in histories:
            return gr.update(), [], "Диалог не найден"
        msgs = histories[selected_cid].get("messages", [])
        return selected_cid, msgs, f"Загружен: {selected_cid} · {len(msgs)} сообщений"

    def on_delete_chat(username: str, selected_cid: Optional[str], current_cid: Optional[str]):
        """Удалить выбранный диалог"""
        if not selected_cid:
            return gr.update(), [], current_cid, "Нечего удалять"
        histories = load_all_histories(username)
        if selected_cid not in histories:
            return gr.update(), [], current_cid, "Диалог не найден"
        del histories[selected_cid]
        save_all_histories(username, histories)
        remaining = list(histories.keys())
        new_cid = remaining[0] if remaining else new_chat_id()
        if not remaining:
            histories[new_cid] = {
                "title": f"Диалог {new_cid}",
                "messages": [],
                "created": datetime.now().isoformat(),
            }
            save_all_histories(username, histories)
            remaining = [new_cid]
        new_msgs = histories.get(new_cid, {}).get("messages", [])
        return (
            gr.Dropdown(choices=remaining, value=new_cid),
            new_msgs,
            new_cid,
            f"Удалён {selected_cid}. Текущий диалог: {new_cid}",
        )

    def on_add_param(count: int):
        return count + 1

    def on_send(
        message: str,
        history: List[Dict],
        username: str,
        session_id: str,
        chat_id: str,
        param_count: int,
        *param_values,
    ):
        """Отправить сообщение в n8n webhook и сохранить историю"""
        if not message.strip():
            return "", history, gr.update(), "Введите сообщение"

        extra_params = collect_extra_params(param_count, *param_values)
        webhook_history = list(history) if history else []

        reply = call_webhook(message, session_id, extra_params, webhook_history)

        new_history = list(history) if history else []
        new_history.append({"role": "user", "content": message})
        new_history.append({"role": "assistant", "content": reply})

        histories = load_all_histories(username)
        if chat_id not in histories:
            histories[chat_id] = {
                "title": f"Диалог {chat_id}",
                "messages": [],
                "created": datetime.now().isoformat(),
            }
        histories[chat_id]["messages"] = new_history
        save_all_histories(username, histories)

        return "", new_history, gr.update(choices=list(histories.keys()), value=chat_id), "Отправлено"

    def on_clear():
        """Очистить только отображение, история остаётся на диске"""
        return [], "Отображение очищено (история остаётся в списке слева)"

    # ==================== Привязка событий ====================

    demo.load(
        on_load,
        inputs=[current_user],
        outputs=[current_session_id, current_chat_id, chat_dropdown, status_box],
    )

    btn_new.click(
        on_new_chat,
        inputs=[current_user, current_session_id],
        outputs=[current_chat_id, chatbot, chat_dropdown, status_box],
    )

    btn_load.click(
        on_load_chat,
        inputs=[current_user, chat_dropdown],
        outputs=[current_chat_id, chatbot, status_box],
    )

    btn_delete.click(
        on_delete_chat,
        inputs=[current_user, chat_dropdown, current_chat_id],
        outputs=[chat_dropdown, chatbot, current_chat_id, status_box],
    )

    btn_add_param.click(
        on_add_param,
        inputs=[param_count_state],
        outputs=[param_count_state],
    )

    # Отправка (упрощённая версия — см. пояснение про сбор динамических параметров ниже)
    btn_send.click(
        on_send,
        inputs=[
            msg_input,
            chatbot,
            current_user,
            current_session_id,
            current_chat_id,
            param_count_state,
        ],
        outputs=[msg_input, chatbot, chat_dropdown, status_box],
    )

    msg_input.submit(
        on_send,
        inputs=[
            msg_input,
            chatbot,
            current_user,
            current_session_id,
            current_chat_id,
            param_count_state,
        ],
        outputs=[msg_input, chatbot, chat_dropdown, status_box],
    )

    btn_clear.click(on_clear, outputs=[chatbot, status_box])


# ==================== Запуск с аутентификацией ====================
if __name__ == "__main__":
    demo.launch(
        auth=[(u, d["password"]) for u, d in USERS.items()],
        auth_message="Войдите, чтобы использовать чат с n8n",
        share=False,
    )