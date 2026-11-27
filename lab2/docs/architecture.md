# Архитектура EventHub

## Контекст

EventHub — система продажи билетов на мероприятия. Веб-интерфейс (`frontend/`, порт 3000) и любые другие клиенты (Swagger UI, мобильное приложение) общаются только с **API Gateway**. Слои внутри сервисов и UI (MVC, Repository, Services, DI) — в [patterns.md](patterns.md).
За ним — шесть бизнес-микросервисов, у каждого своя БД. Сервисы обмениваются **событиями** через Redis Streams, а один синхронный вызов
(резервирование мест) выполняется по REST.

```mermaid
flowchart LR
    C([Браузер]) --> UI[UI :3000<br/>nginx + JS MVC]
    UI -->|HTTPS + JWT| GW

    subgraph Edge
        GW[API Gateway<br/>routing · auth · rate limit<br/>aggregation · Swagger]
    end

    GW --> AUTH[auth-service]
    GW --> USER[user-service]
    GW --> EVENT[event-service]
    GW --> BOOK[booking-service]
    GW --> PAY[payment-service]
    GW --> NOTIF[notification-service]

    AUTH --- DB1[(auth-db)]
    USER --- DB2[(user-db)]
    EVENT --- DB3[(event-db)]
    BOOK --- DB4[(booking-db)]
    PAY --- DB5[(payment-db)]
    NOTIF --- DB6[(notification-db)]

    BOOK -. "REST: резерв мест<br/>/internal/..." .-> EVENT

    BUS{{Redis Streams<br/>evt:*  ·  evt-dlq}}
    AUTH -- user.registered --> BUS
    BOOK -- booking.* --> BUS
    PAY -- payment.* --> BUS
    BUS --> USER
    BUS --> EVENT
    BUS --> BOOK
    BUS --> PAY
    BUS --> NOTIF
    GW -. rate limit .-> BUS
```

## Сервисы и зоны ответственности

| Сервис | Отвечает за | Владеет данными (своя БД) | Публикует события | Подписан на |
|---|---|---|---|---|
| **auth-service** | регистрация, вход, выпуск JWT, роли | `auth_users` (email, хэш пароля, роль) | `user.registered` | — |
| **user-service** | профиль пользователя (имя, телефон) | `profiles` | `user.profile_updated` | `user.registered` |
| **event-service** | каталог мероприятий, остаток мест, резервы | `events`, `reservations` | — | `booking.cancelled` |
| **booking-service** | бронирование, оркестрация саги, таймаут неоплаченных броней | `bookings` | `booking.created`, `booking.confirmed`, `booking.cancelled` | `payment.succeeded`, `payment.failed`, `payment.refunded` |
| **payment-service** | платежи, возвраты (имитация платёжного провайдера) | `payments` | `payment.succeeded`, `payment.failed`, `payment.refunded` | `booking.created`, `booking.cancelled` |
| **notification-service** | уведомления (email-имитация + лента в API) | `notifications`, `known_users` | — | `user.registered`, `user.profile_updated`, `booking.created`, `booking.confirmed`, `payment.failed`, `booking.cancelled`, `payment.refunded` |
| **gateway** (не бизнес-сервис) | маршрутизация, проверка JWT, rate limit, агрегация, единый Swagger | — (счётчики лимитов в Redis) | — | — |

Никто не читает чужие таблицы. Данные соседей сервис либо получает в **событии** (в payload лежит всё, что нужно потребителю:
название мероприятия, сумма, e-mail), либо запрашивает через API. Поэтому, например, `notification-service` хранит копию
`known_users` — email и имя из события `user.registered`, а не ходит за ними в auth-service.

## Основной сценарий: бронирование (сага хореографией)

```mermaid
sequenceDiagram
    autonumber
    actor U as Клиент
    participant GW as gateway
    participant B as booking-service
    participant E as event-service
    participant X as Redis Streams
    participant P as payment-service
    participant N as notification-service

    U->>GW: POST /api/bookings (JWT, Idempotency-Key)
    GW->>B: проксирование + X-Request-ID
    B->>E: POST /internal/events/{id}/reservations (service-JWT)
    E-->>B: 201 места зарезервированы (UPDATE ... WHERE available >= n)
    B->>B: транзакция: INSERT booking(pending) + INSERT outbox(booking.created)
    B-->>U: 201 {status: pending}
    B-)X: relay: booking.created
    X-)P: booking.created
    X-)N: booking.created → «бронь принята»
    alt оплата прошла
        P->>P: транзакция: payment(succeeded) + outbox(payment.succeeded)
        P-)X: payment.succeeded
        X-)B: payment.succeeded → booking confirmed + outbox(booking.confirmed)
        B-)X: booking.confirmed
        X-)N: «бронь подтверждена»
    else оплата отклонена
        P-)X: payment.failed
        X-)B: payment.failed → booking cancelled + outbox(booking.cancelled)
        B-)X: booking.cancelled
        X-)E: освободить места (компенсация)
        X-)N: «оплата не прошла»
    end
```

Отмена подтверждённой брони: `POST /api/bookings/{id}/cancel` → `booking.cancelled` → event-service возвращает места,
payment-service делает возврат и публикует `payment.refunded`, notification-service сообщает пользователю.

### Гонки и отказы, которые обработаны

| Ситуация | Что происходит |
|---|---|
| Сервис-получатель выключен | Событие ждёт в Redis Stream (у каждого сервиса своя consumer group); после старта сервис дочитывает пропущенное. |
| Обработчик упал | Событие не подтверждается (`XACK`), через `retry_idle_ms` переотдаётся (`XAUTOCLAIM`). После `max_attempts` попыток уходит в `evt-dlq`. |
| Одно событие доставлено дважды | Таблица `inbox (event_id, consumer)` в той же транзакции, что и бизнес-эффект: повтор пропускается. |
| Сервис записал в БД, но упал до публикации | Событие уже лежит в таблице `outbox` (запись в той же транзакции); relay отправит его после старта. |
| Брокер недоступен | HTTP-API продолжает работать, события копятся в outbox; `/ready` возвращает 503, после восстановления события уходят. |
| Платёжный провайдер недоступен (`tok_error`) | Платёж не создаётся, событие уходит на повторы → в DLQ; бронь остаётся `pending`, и через `BOOKING_PENDING_TTL_S` отменяется с причиной `payment_timeout`, места возвращаются. |
| `booking.cancelled` пришло раньше `booking.created` | payment-service запоминает отмену (платёж `voided`) и не списывает деньги. |
| Оплата прошла уже после отмены брони | booking-service публикует `booking.cancelled(payment_after_cancel)` → payment-service делает возврат. |
| Клиент повторил POST /api/bookings (таймаут сети) | `Idempotency-Key`: вернётся та же бронь (`200` + `Idempotent-Replay: true`), места не списываются второй раз. |
| Два клиента борются за последние места | Резерв — атомарный условный `UPDATE events SET available = available - n WHERE id = ? AND available >= n`; перепродажи нет. |
| event-service недоступен | booking-service ретраит GET-запросы, ставит circuit breaker, клиенту отвечает `503 service_unavailable` в едином формате; брони не создаются «наполовину». |

## Безопасность

* **Аутентификация**: auth-service выдаёт JWT (HS256, `sub`, `role`, `iss`, `exp`). Пароли — PBKDF2-HMAC-SHA256 (310 000 итераций, соль на пользователя).
* **Авторизация**: gateway проверяет токен «на входе» и маршрут целиком (какие пути публичные, какие требуют входа); **каждый сервис проверяет JWT сам** (defense in depth) и роль (`user`, `admin`, `service`) на уровне маршрута. Пользователь видит только свои брони, платежи и уведомления (чужие — `404`, чтобы не раскрывать существование).
* **Внутренний API** (`/internal/*`) принимает только токены с ролью `service`, gateway эти пути не публикует.
* **Gateway**: rate limit (общий на пользователя/IP, отдельный жёсткий — на `/api/auth/*`), `Retry-After`, `X-RateLimit-*`, защита от path traversal, CORS.
* **Секреты** только из окружения; в `ENV=production` сервис не стартует с дефолтным/коротким `JWT_SECRET`; секреты маскируются в логах.

## Логирование и трассировка

Каждая строка лога — JSON: `timestamp`, `service`, `level`, `request_id`, `message` + контекст (`method`, `path`, `status`, `duration_ms`, `booking_id`…).
`X-Request-ID` создаётся на gateway (или берётся из заголовка клиента), передаётся во все HTTP-вызовы и записывается в **конверт события**,
поэтому по одному `request_id` в логах видна вся цепочка: gateway → booking → event → (брокер) → payment → booking → notification.
Стек-трейсы пишутся только в лог, клиенту не отдаются.

## Конфигурация

Все параметры — переменные окружения (12-factor), см. `.env.example`. Один и тот же образ работает в разных окружениях; адреса соседей
(`EVENT_SERVICE_URL` …), БД (`DATABASE_URL`), брокер (`REDIS_URL`) и секреты не зашиты в код.
