# EventHub — микросервисная система продажи билетов

Лабораторная работа №2. Система бронирования билетов на мероприятия: **веб-интерфейс (UI)** + API Gateway + 6 независимых
бизнес-микросервисов, база данных на каждый сервис, асинхронное взаимодействие через Redis Streams, JWT-авторизация,
OpenAPI/Swagger, структурированные логи со сквозным `request_id`, health/ready-проверки, тесты.
Внутри каждого сервиса и в UI применены **MVC, Repository, Services и DI** — где именно, описано в [`docs/patterns.md`](docs/patterns.md).

* **Стек**: Python 3.12, Flask 3, pydantic v2, PostgreSQL 16 (по одной БД на сервис), Redis 7 (Streams), Docker Compose.
* **Веб-интерфейс**: `http://localhost:3000` (клиент + админ-панель) · **API Gateway**: `http://localhost:8000` · **Swagger UI**: `http://localhost:8000/docs`

---

## 1. Архитектура

```mermaid
flowchart LR
    C([Браузер]) --> UI[UI :3000<br/>MVC на JS]
    UI -->|REST + JWT| GW[API Gateway :8000<br/>routing · auth · rate limit · aggregation · Swagger]
    GW --> AUTH[auth-service]
    GW --> USER[user-service]
    GW --> EVENT[event-service]
    GW --> BOOK[booking-service]
    GW --> PAY[payment-service]
    GW --> NOTIF[notification-service]
    AUTH --- D1[(auth-db)]
    USER --- D2[(user-db)]
    EVENT --- D3[(event-db)]
    BOOK --- D4[(booking-db)]
    PAY --- D5[(payment-db)]
    NOTIF --- D6[(notification-db)]
    BOOK -. "REST (резерв мест)" .-> EVENT
    BUS{{Redis Streams}}
    AUTH & BOOK & PAY -- события --> BUS
    BUS --> USER & EVENT & BOOK & PAY & NOTIF
```

### Микросервисы

| Сервис | Ответственность | Своя БД | Публикует | Слушает |
|---|---|---|---|---|
| `auth-service` | регистрация, вход, выпуск JWT, роли | `auth_users` | `user.registered` | — |
| `user-service` | профили пользователей | `profiles` | `user.profile_updated` | `user.registered` |
| `event-service` | каталог мероприятий, остаток мест, резервы | `events`, `reservations` | — | `booking.cancelled` |
| `booking-service` | бронирования, сага, таймаут неоплаченных броней | `bookings` | `booking.created/confirmed/cancelled` | `payment.*` |
| `payment-service` | платежи и возвраты (имитация провайдера) | `payments` | `payment.succeeded/failed/refunded` | `booking.created/cancelled` |
| `notification-service` | уведомления (email-имитация + лента в API) | `notifications`, `known_users` | — | `user.*`, `booking.*`, `payment.*` |
| `gateway` | маршрутизация, JWT, rate limit, агрегация, единый Swagger | — | — | — |

Каждый сервис: собственная ответственность и API, своя бизнес-логика, **своя БД** (чужие таблицы не читает), своя конфигурация
из переменных окружения, единый формат ошибок, JSON-логи, `/health`, `/ready`, `/docs`, независимый `Dockerfile`; запускается отдельно.
Подробности — [`docs/architecture.md`](docs/architecture.md), события — [`docs/events.md`](docs/events.md).

### Взаимодействие сервисов

* **Асинхронно (основной способ)** — события через **Redis Streams** (consumer group на каждый сервис). Пример цепочки:
  `POST /api/bookings` → `booking.created` → payment-service списывает оплату → `payment.succeeded` → booking-service подтверждает бронь →
  `booking.confirmed` → notification-service отправляет уведомление. Если оплата отклонена — `payment.failed` → бронь отменяется → `booking.cancelled` →
  event-service **возвращает места** (компенсация). Это сага на хореографии.
* **Синхронно (REST)** — один вызов: booking-service резервирует места в event-service (`/internal/…`, только токен с ролью `service`),
  потому что пользователь должен сразу узнать, что мест нет.
* **Надёжность**: transactional outbox (событие пишется в БД в одной транзакции с изменением данных), идемпотентный inbox (дубликаты игнорируются),
  повторы с последующим переносом в `evt-dlq`, таймаут неоплаченной брони. Подробные таблицы сбоев — в `docs/architecture.md`.
* **Устойчивость HTTP-вызовов**: таймауты, ретраи идемпотентных запросов, circuit breaker, понятные `503/504`.

### Gateway

Маршрутизация `/api/*` по сервисам · проверка JWT и ролей на входе · rate limit (общий и отдельный для входа/регистрации, счётчики в Redis) ·
**агрегация** (`/api/bookings/{id}/details`, `/api/me/overview`, `/api/status`) с деградацией при недоступности части сервисов ·
объединённая OpenAPI (`/docs`) · `X-Request-ID` · внутренние `/internal/*` не публикуются.

### Паттерны: MVC, Repository, Services, DI

Каждый сервис разделён на слои **Controller → Service → Repository** и собирается через **DI-контейнер**:

```
services/booking-service/booking_service/
├── app.py            # Controller: маршруты и обработчики событий + build_container() (DI, composition root)
├── service.py        # Service: бизнес-правила (сага, статусы, идемпотентность) — без HTTP и SQL
├── repository.py     # Repository: весь SQL таблицы bookings
├── event_catalog.py  # адаптер к event-service (REST), внедряется через DI и подменяется в тестах
├── schemas.py        # модели данных (DTO) — то, что видит клиент
└── config.py         # конфигурация из переменных окружения
```

Веб-интерфейс (`frontend/public/js`) построен по **MVC**: `models/` (состояние + Observer), `views/` (чистые функции «состояние → HTML»),
`controllers/` (действия пользователя), плюс `repositories/` (вызовы API), `services/` и DI-контейнер `core/di.js` (сборка в `main.js`).
Подробности, схемы и сравнение «монолит / распределённый монолит / микросервисы» — [`docs/patterns.md`](docs/patterns.md).

---

## 2. Выбор технологий

Полная таблица «выбрано / почему / что отвергнуто» — [`docs/decisions.md`](docs/decisions.md). Коротко:

| Что | Выбор | Причина |
|---|---|---|
| UI | HTML + CSS + JavaScript (ES-модули) без фреймворка и сборки, nginx | MVC, Repository, DI видны в коде явно, а не скрыты во фреймворке; нечего устанавливать |
| Язык/фреймворк | Python + Flask + pydantic | простота, строгая валидация; OpenAPI генерируется из тех же pydantic-моделей, что валидируют запросы |
| API | REST/JSON + события | прозрачно, документируется в Swagger; gRPC для единственного внутреннего вызова избыточен |
| БД | PostgreSQL, **по экземпляру на сервис** | изоляция данных и независимое развитие; транзакции для outbox и атомарного списания мест |
| Брокер | Redis Streams | consumer groups, повторная доставка, лёгкая эксплуатация; тот же Redis считает rate limit |
| Согласованность | сага + outbox/inbox | распределённых транзакций нет, поэтому — компенсации и идемпотентность |
| Auth | JWT (HS256), проверка в gateway **и** в каждом сервисе | нет единой точки отказа; компромисс HS256 (общий секрет) описан, в production — RS256 |

> **Почему не FastAPI.** Выбран Flask + собственный слой над ним (`libs/microkit`): валидация (pydantic), ошибки, логи, JWT, OpenAPI,
> outbox, шина событий. Это даёт те же возможности (автоматическая OpenAPI-документация по моделям) и делает сквозные механизмы
> видимыми в коде, а не скрытыми во фреймворке.

---

## 3. Структура репозитория

```
lab2/
├── README.md
├── docker-compose.yml          # UI + gateway + 6 сервисов + 6 PostgreSQL + Redis
├── .env.example                # переменные окружения (секреты, лимиты)
├── requirements-dev.txt        # зависимости для запуска без Docker и тестов
├── services/
│   ├── auth-service/           # Dockerfile, requirements.txt, <пакет>/{app,service,repository,schemas,config,wsgi}.py
│   ├── user-service/
│   ├── event-service/
│   ├── booking-service/
│   ├── payment-service/
│   └── notification-service/
├── frontend/                   # веб-интерфейс: public/{index.html, css/, js/{models,views,controllers,repositories,services,core}}, nginx
├── gateway/                    # API Gateway (Dockerfile + gateway_app/)
├── libs/microkit/              # общая инфраструктурная библиотека (ошибки, логи, JWT, БД+outbox, шина, OpenAPI, DI-контейнер)
├── infrastructure/             # заметки и конфиги Redis/PostgreSQL
├── scripts/                    # run_local.py (без Docker), demo.py (сквозной сценарий), export_openapi.py
├── tests/                      # unit + интеграционные + сквозные + отказоустойчивость + Redis
└── docs/                       # patterns.md, architecture.md, events.md, api.md, decisions.md, openapi/*.json
```

---

## 4. Запуск

### Вариант A — Docker Compose (основной)

```bash
cd lab2
copy .env.example .env      # Windows (Linux/macOS: cp .env.example .env) — по желанию, есть значения по умолчанию
docker compose up --build
```

Когда все контейнеры станут `healthy`:

* **Веб-интерфейс: <http://localhost:3000>** — каталог, бронирование, «Мои брони», уведомления, профиль; под администратором — «Админ-панель»
* Swagger UI (все эндпоинты): <http://localhost:8000/docs>
* Состояние сервисов: <http://localhost:8000/api/status>
* Администратор по умолчанию: `admin@eventhub.local` / `Admin123!` (меняется в `.env`)
* Демо-мероприятия создаются автоматически (`SEED_DEMO_DATA=true`)

Проверка работоспособности целиком (stdlib Python, ничего ставить не нужно):

```bash
python scripts/demo.py
```

Остановка: `docker compose down` (с удалением данных — `docker compose down -v`).

### Вариант B — без Docker (один процесс, SQLite, брокер в памяти)

```bat
cd lab2
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
python scripts\run_local.py
```

Откройте <http://localhost:3000> (UI) или в другом окне выполните `python scripts\demo.py`. Если запущен Redis: `python scripts\run_local.py --redis redis://127.0.0.1:6379/0`.
Сервисы в этом режиме — отдельные HTTP-серверы на портах 8001–8006, gateway — 8000; общаются они по HTTP, как и в Docker.

### Сценарий руками (curl)

```bash
# 1. регистрация и вход
curl -X POST localhost:8000/api/auth/register -H "Content-Type: application/json" \
     -d '{"email":"anna@example.com","password":"secret123","full_name":"Анна"}'
TOKEN=$(curl -s -X POST localhost:8000/api/auth/login -H "Content-Type: application/json" \
     -d '{"email":"anna@example.com","password":"secret123"}' | python -c "import sys,json;print(json.load(sys.stdin)['access_token'])")

# 2. каталог и бронирование (payment_token: tok_visa — успех, tok_declined — отказ)
curl localhost:8000/api/events
curl -X POST localhost:8000/api/bookings -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
     -d '{"event_id":"<id>","quantity":2,"payment_token":"tok_visa"}'

# 3. через секунду бронь подтверждена, пришли уведомления
curl -H "Authorization: Bearer $TOKEN" localhost:8000/api/bookings/<booking_id>/details
curl -H "Authorization: Bearer $TOKEN" localhost:8000/api/notifications
```

---

## 5. Основные эндпоинты (через gateway)

Полный справочник — [`docs/api.md`](docs/api.md); интерактивно — Swagger UI `/docs`; файлы спецификаций — `docs/openapi/`.

| Метод | Путь | Доступ | Назначение |
|---|---|---|---|
| POST | `/api/auth/register` | public | регистрация |
| POST | `/api/auth/login` | public | вход, выдача JWT |
| GET | `/api/auth/me` | user | кто я |
| GET / PATCH | `/api/users/me` | user | мой профиль |
| GET | `/api/users/{id}` · `/api/users` | владелец, admin | профиль / список |
| GET | `/api/events` · `/api/events/{id}` | public | каталог, поиск, остаток мест |
| POST / PUT / DELETE | `/api/events` · `/api/events/{id}` | admin | управление мероприятиями |
| POST | `/api/bookings` | user | создать бронь (`Idempotency-Key`) |
| GET | `/api/bookings` · `/api/bookings/{id}` | владелец, admin | брони |
| POST | `/api/bookings/{id}/cancel` | владелец, admin | отмена (возврат платежа) |
| GET | `/api/bookings/{id}/details` | владелец, admin | **агрегация**: бронь + мероприятие + платёж |
| GET | `/api/payments` · `/api/payments/{id}` · `/api/payments/by-booking/{id}` | владелец, admin | платежи |
| GET | `/api/notifications` · POST `/api/notifications/{id}/read` | владелец | уведомления |
| GET | `/api/me/overview` | user | **агрегация**: профиль + последние брони + непрочитанные |
| GET | `/api/status` | public | состояние всех сервисов |
| GET | `/health` · `/ready` | public | liveness / readiness (у gateway и у каждого сервиса) |

---

## 6. Обработка ошибок

Единый формат во всех сервисах, **без стек-трейсов** (они только в логе, найти по `request_id`):

```json
{"error": {"code": "not_enough_seats", "message": "Недостаточно свободных мест", "request_id": "9f8fff424ab4…"}}
```

Обрабатываются: неверные входные данные (`422` + список полей), отсутствие ресурса (`404`), ошибки авторизации (`401/403`), конфликты (`409`),
лимиты (`429` + `Retry-After`), недоступность/ошибки зависимостей (`502/503`), таймауты (`504`), ошибки БД (`503`), непредвиденные ошибки (`500`).
Таблица кодов — в [`docs/api.md`](docs/api.md).

## 7. Логирование

JSON в stdout, одна строка — одно событие; обязательные поля: `timestamp`, `service`, `level`, `request_id`, `message`.
`request_id` создаётся в gateway, пробрасывается по HTTP (`X-Request-ID`) и внутри событий брокера — по нему в логах видна вся цепочка.

```json
{"timestamp": "2026-11-12T16:19:52.325Z", "service": "event-service", "level": "INFO", "request_id": "trace-flow-1", "message": "места зарезервированы", "logger": "events", "booking_id": "5c6f…", "quantity": 1}
{"timestamp": "2026-11-12T16:19:52.454Z", "service": "payment-service", "level": "INFO", "request_id": "trace-flow-1", "message": "платёж принят", "logger": "payments", "payment_id": "eda6…"}
```

Посмотреть цепочку одного запроса: `docker compose logs | findstr trace-flow-1` (Linux: `| grep trace-flow-1`).

## 8. Аутентификация и авторизация

JWT (`sub`, `role`, `iss`, `exp`), роли `user` / `admin` / `service`. Gateway проверяет токен на входе, **каждый сервис проверяет его повторно** и
роль на уровне маршрута. Пользователь видит только свои данные (чужие — `404`). Пароли — PBKDF2-HMAC-SHA256 с солью. Межсервисные вызовы —
короткоживущие токены роли `service`; `/internal/*` наружу не публикуется. В `ENV=production` сервисы не стартуют с дефолтным `JWT_SECRET`.

## 9. Конфигурация

Только переменные окружения (см. `.env.example`): `DATABASE_URL`, `REDIS_URL`, `JWT_SECRET`, `LOG_LEVEL`, `*_SERVICE_URL`, `RATE_LIMIT_PER_MIN`,
`BOOKING_PENDING_TTL_S`, `ADMIN_EMAIL/PASSWORD`, `SEED_DEMO_DATA` и др. Секреты в логах маскируются.

## 10. Тестирование

```bash
python -m unittest discover -s tests -t .         # 111 тестов, ~70 с
```

| Файл | Что проверяет |
|---|---|
| `tests/test_microkit.py` | конфигурация, JWT и пароли, БД + outbox/inbox, ошибки и валидация, OpenAPI, JSON-логи, HTTP-клиент (ретраи, circuit breaker, таймауты), шина событий |
| `tests/test_e2e.py` | бизнес-сценарии через gateway: регистрация, каталог, бронь→оплата→подтверждение, отказ оплаты и компенсация, отмена и возврат, идемпотентность, права доступа, агрегация, документация, сквозной `request_id` в логах |
| `tests/test_resilience.py` | падение сервиса, деградация агрегации, недоступность брокера (outbox), сбой провайдера → DLQ → таймаут брони, rate limit и защита входа |
| `tests/test_services.py` | **юнит-тесты слоя Service** с подменой зависимостей через DI (фейковые репозиторий, адаптер event-service, канал уведомлений) |
| `tests/test_di.py` | DI-контейнер: автоподстановка, singleton/transient, подмена, ошибки |
| `tests/test_ui.py` | **веб-интерфейс в настоящем браузере** (Chromium, Playwright; без него пропускается): регистрация, поиск, бронь, отказ оплаты, отмена с возвратом, уведомления, профиль, админ-панель, права доступа, защита от XSS |
| `tests/test_redis_e2e.py` | то же на **настоящем Redis Streams** (нужен `redis-server`, иначе пропускается): дочитывание событий после рестарта, DLQ, гонка за места |

В тестах все сервисы и gateway поднимаются как отдельные HTTP-серверы со своими БД и общаются по сети, а не вызовом функций.

### CI/CD

Каждый push и pull request проверяется в GitHub Actions ([`../docs/ci-cd.md`](../docs/ci-cd.md)): линтеры (ruff, hadolint, shellcheck),
все тесты (включая настоящий Redis и браузерные тесты UI), затем **вся система поднимается в Docker Compose с 6 PostgreSQL**
и проходит сквозной сценарий `scripts/demo.py`. После push в `main` образы публикуются в `ghcr.io` и разворачиваются в Kubernetes.

## 11. Docker и Kubernetes (лабораторная №3)

Образы: у каждого сервиса оптимизированный `Dockerfile` (multi-stage на `python:3.12-slim`, свой `Dockerfile.dockerignore`,
запуск от пользователя 10001, без секретов, exec-форма `CMD`), фронтенд — `nginx-unprivileged`. Теги `eventhub/<сервис>:1.0.0` общие
для Docker Compose и Kubernetes. Развёртывание в Kubernetes (Minikube) — в соседней папке [`../lab3`](../lab3/README.md).

Что в коде сделано для работы нескольких реплик: адрес БД собирается из `DATABASE_HOST/PORT/NAME/USER` (ConfigMap) + `DATABASE_PASSWORD`
(Secret), Redis — из `REDIS_HOST` + `REDIS_PASSWORD`; миграции под advisory-блокировкой; outbox с `FOR UPDATE SKIP LOCKED`;
идемпотентные демо-данные; заголовок `X-Instance` с именем pod'а.

## 12. Ограничения

Платёжный провайдер и отправка email — имитации (токены `tok_*`, письма пишутся в лог и в ленту). Нет refresh-токенов и отзыва токенов, нет распределённой
трассировки (используется сквозной `request_id`). Выбор HS256 вместо RS256 и другие компромиссы — в [`docs/decisions.md`](docs/decisions.md).
