# Docker-образы EventHub

Исходный код и Dockerfile'ы лежат рядом с кодом сервисов в `lab2/` (образ собирается из того кода, который он запускает).
Здесь — описание того, как они устроены и почему.

| Образ | Dockerfile | Контекст сборки | `.dockerignore` |
|---|---|---|---|
| `eventhub/auth-service:1.0.0` | `lab2/services/auth-service/Dockerfile` | `lab2/` | `lab2/services/auth-service/Dockerfile.dockerignore` |
| `eventhub/user-service:1.0.0` | `lab2/services/user-service/Dockerfile` | `lab2/` | рядом с Dockerfile |
| `eventhub/event-service:1.0.0` | `lab2/services/event-service/Dockerfile` | `lab2/` | рядом с Dockerfile |
| `eventhub/booking-service:1.0.0` | `lab2/services/booking-service/Dockerfile` | `lab2/` | рядом с Dockerfile |
| `eventhub/payment-service:1.0.0` | `lab2/services/payment-service/Dockerfile` | `lab2/` | рядом с Dockerfile |
| `eventhub/notification-service:1.0.0` | `lab2/services/notification-service/Dockerfile` | `lab2/` | рядом с Dockerfile |
| `eventhub/gateway:1.0.0` | `lab2/gateway/Dockerfile` | `lab2/` | рядом с Dockerfile |
| `eventhub/frontend:1.0.0` | `lab2/frontend/Dockerfile` | `lab2/frontend/` | `lab2/frontend/.dockerignore` |

Контекст сборки Python-сервисов — корень `lab2`, потому что в каждый образ копируется общая библиотека `libs/microkit`.
Чтобы при этом в контекст не уходил весь проект, у каждого Dockerfile есть **свой** `.dockerignore`
(BuildKit берёт файл `<имя Dockerfile>.dockerignore` вместо общего): исключено всё (`*`), кроме кода этого сервиса,
`libs/microkit` и `requirements.txt`.

## Что сделано для каждого требования

| Требование | Как выполнено |
|---|---|
| Небольшой размер | `python:3.12-slim` (а не полный `python:3.12` ~1 ГБ); **multi-stage**: pip, его кэш и временные файлы остаются в стадии `deps`, в итоговый образ копируется только готовый venv; `PIP_NO_CACHE_DIR`; `PYTHONDONTWRITEBYTECODE`. Фронтенд — `nginx-unprivileged:alpine` + статические файлы |
| `.dockerignore` | у каждого образа свой (см. таблицу) + общий `lab2/.dockerignore` на случай сборки без BuildKit |
| Кэш слоёв | сначала `COPY requirements.txt` + `pip install`, и только потом код: правка кода не пересобирает слой с зависимостями (сборка за секунды) |
| Нет секретов в образе | ни одного `ENV`/`ARG` с паролем или токеном; `JWT_SECRET`, пароли БД и Redis приходят переменными окружения (Kubernetes Secret или `.env` для compose); при `ENV=production` сервис **не стартует** с паролем по умолчанию |
| Не root | `USER 10001` (системный пользователь без shell и home); код принадлежит root и только читается; nginx — непривилегированный образ (`USER 101`, порт 8080) |
| Корректный CMD | exec-форма `CMD ["gunicorn", "--config", "/app/gunicorn.conf.py", "<pkg>.wsgi:app"]`: gunicorn — PID 1 и сам получает SIGTERM при остановке pod'а, дожидается текущих запросов (`graceful_timeout`) |
| Проверка здоровья | `HEALTHCHECK` (для Docker/compose); в Kubernetes вместо него — `livenessProbe`/`readinessProbe`/`startupProbe` |

Конфигурация gunicorn (`lab2/libs/microkit/gunicorn.conf.py`): 1 процесс × 8 потоков на контейнер — внутри процесса работают фоновые
потоки (outbox relay, подписчик на события). Масштабирование — числом pod'ов, а не процессов внутри контейнера.

## Сборка

```bash
# все образы + загрузка в minikube
./scripts/build-images.sh                 # Linux/macOS
.\scripts\build-images.ps1                # Windows PowerShell

# один образ вручную
cd ../lab2
docker build -f services/booking-service/Dockerfile -t eventhub/booking-service:1.0.0 .
```

Проверка через Docker Compose перед Kubernetes (те же образы и теги `1.0.0`):

```bash
cd ../lab2
docker compose up --build        # UI http://localhost:3000, API http://localhost:8000
python scripts/demo.py
```

Размер образов после сборки: `docker images | findstr eventhub` (Windows) или `docker images | grep eventhub`.
