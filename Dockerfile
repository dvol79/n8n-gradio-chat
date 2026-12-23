FROM python:3.12-slim

# UID/GID непривилегированного пользователя образа. По умолчанию 1000 — как у первого
# пользователя в Ubuntu; при другом UID на хосте значения подставляет docker-compose.yml,
# чтобы контейнер мог писать в примонтированный chat_histories.
ARG APP_UID=1000
ARG APP_GID=1000

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    GRADIO_ANALYTICS_ENABLED=False \
    GRADIO_SERVER_NAME=0.0.0.0 \
    GRADIO_SERVER_PORT=7860

WORKDIR /app

# Зависимости отдельным слоем: пересобирается только при изменении requirements.txt
COPY requirements.txt ./
RUN pip install -r requirements.txt

RUN groupadd --gid "${APP_GID}" appuser \
    && useradd --uid "${APP_UID}" --gid appuser --create-home --shell /usr/sbin/nologin appuser

COPY app.py ./

# Каталог истории монтируется из docker-compose.yml и должен принадлежать appuser
RUN mkdir -p /app/chat_histories && chown appuser:appuser /app/chat_histories

USER appuser

EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; port = os.getenv('GRADIO_SERVER_PORT', '7860'); urllib.request.urlopen(f'http://127.0.0.1:{port}/', timeout=3)"]

CMD ["python", "app.py"]
