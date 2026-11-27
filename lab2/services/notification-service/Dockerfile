# notification-service — оптимизированный образ.
# Контекст сборки — корень lab2 (в образ нужна общая библиотека libs/microkit):
#   docker build -f services/notification-service/Dockerfile -t eventhub/notification-service:1.0.0 .
# Рядом лежит services/notification-service/Dockerfile.dockerignore — BuildKit использует его вместо общего .dockerignore (только нужные файлы в контексте).

# ---------- стадия 1: сборка зависимостей (pip, кэш, компиляторы остаются здесь и не попадают в итоговый образ)
FROM python:3.12-slim AS deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
# сначала только requirements.txt: слой с зависимостями кэшируется и не пересобирается при правке кода
COPY services/notification-service/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt

# ---------- стадия 2: итоговый образ — только интерпретатор, venv и код
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH=/opt/venv/bin:$PATH PORT=8000
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=deps /opt/venv /opt/venv
COPY --chown=root:root libs/microkit/microkit /app/microkit
COPY --chown=root:root services/notification-service/notification_service /app/notification_service
COPY --chown=root:root libs/microkit/gunicorn.conf.py /app/gunicorn.conf.py
# код принадлежит root и только читается; процесс работает от непривилегированного пользователя
USER 10001:10001
EXPOSE 8000
# секретов в образе нет: JWT_SECRET, пароли БД и Redis передаются переменными окружения (Kubernetes Secret / .env)
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=5 \
  CMD ["python", "-c", "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT','8000'),timeout=2)"]
# exec-форма: gunicorn — PID 1, сразу получает SIGTERM от Docker/Kubernetes и корректно завершает запросы
CMD ["gunicorn", "--config", "/app/gunicorn.conf.py", "notification_service.wsgi:app"]
