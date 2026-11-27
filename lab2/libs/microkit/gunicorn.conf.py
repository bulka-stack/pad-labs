"""Общая конфигурация gunicorn для всех сервисов (порт и число потоков — из переменных окружения)."""
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"
# 1 процесс на контейнер: внутри работают фоновые потоки (outbox relay, подписчик на события, периодические задачи).
# Масштабирование — числом реплик (pod'ов), а не процессов внутри контейнера.
workers = 1
threads = int(os.environ.get("GUNICORN_THREADS", "8"))
timeout = int(os.environ.get("GUNICORN_TIMEOUT", "60"))
graceful_timeout = 20            # после SIGTERM дождаться текущих запросов (Kubernetes даёт 30 с)
keepalive = 5
accesslog = None                 # access-лог пишет само приложение (JSON со request_id)
errorlog = "-"
worker_tmp_dir = "/tmp"          # в k8s /tmp — emptyDir, корневая ФС только для чтения
