# Архитектурные паттерны: MVC, Repository, Services, DI

Документ отвечает на вопросы защиты: **какой паттерн применён, где именно он в коде и зачем он нужен.**

---

## 1. От монолита к микросервисам

| Вариант | Как устроен | Плюсы | Минусы |
|---|---|---|---|
| **Монолит** | `UI ⇄ Backend ⇄ Database`: один процесс, одна БД | просто разрабатывать и развёртывать, транзакции «бесплатно» | всё масштабируется и падает целиком, одна команда — один релиз |
| **Распределённый монолит** | backend разрезан на сервисы, но все они ходят в **одну общую БД** и связаны только через UI | можно развёртывать части отдельно | сервисы связаны схемой БД: изменение таблицы ломает соседей; БД — единая точка отказа |
| **Микросервисы** (выбрано) | у каждого сервиса **своя БД**, сервисы общаются между собой через API и события | независимые релизы, масштабирование и отказы; каждая команда владеет своими данными | нет общих транзакций и JOIN → нужны сага, outbox, идемпотентность, eventual consistency |

EventHub — полноценный микросервисный вариант: 6 бизнес-сервисов, у каждого своя PostgreSQL, связь — REST + Redis Streams.
Распределённый монолит был бы проще, но не показал бы главного: как сервисы договариваются без общей БД.

```mermaid
flowchart LR
    UI[UI<br/>frontend :3000] --> GW[API Gateway :8000]
    GW --> A[auth] & U[user] & E[event] & B[booking] & P[payment] & N[notification]
    A --- DA[(auth-db)]
    U --- DU[(user-db)]
    E --- DE[(event-db)]
    B --- DB[(booking-db)]
    P --- DP[(payment-db)]
    N --- DN[(notification-db)]
    B -. REST .-> E
    A & B & P -- события --> X{{Redis Streams}} --> U & E & B & P & N
```

### Подсистемы с доски → сервисы EventHub

| Подсистема (лекция) | Где в EventHub |
|---|---|
| Авторизация (Auth) | `auth-service` — регистрация, вход, JWT, роли |
| Оплата (Payment) | `payment-service` — списание, отказ, возврат |
| Уведомления (Notification) | `notification-service` — реагирует на события всех сервисов |
| Admin / User Panel | **UI**: раздел «Админ-панель» (мероприятия, брони, пользователи, состояние сервисов) и личный кабинет; данные профиля — `user-service` |
| Core (основная предметная логика) | `event-service` (каталог, места) + `booking-service` (бронирование, сага) |
| История операций (History) | «Мои брони» и платежи: `booking-service`, `payment-service` (у каждой брони и платежа — статусы и причины) |
| Отображение (UI) | `frontend/` — веб-интерфейс |
| Рейтинг, статистика, рекомендации, чат, саппорт, маркетинг, лайки, спам | не входят в объём лабораторной. Добавляются **без изменения существующих сервисов**: новый сервис со своей БД подписывается на уже публикуемые события (например, `statistics-service` слушает `booking.confirmed` и `payment.refunded`, `recommendation-service` — историю бронирований) |

---

## 2. MVC

### Почему MVC
| Паттерн | Суть | Где уместен |
|---|---|---|
| **MVC** (выбран) | Controller принимает действие → меняет Model → View отображает Model | веб: и HTTP-API (запрос → контроллер → ответ), и динамический веб-интерфейс |
| MVVM | View привязана к ViewModel двусторонним связыванием | мобильные/десктоп-приложения с data-binding (Android, WPF, SwiftUI) — фреймворк делает связывание |
| MVP | Presenter полностью управляет пассивной View через интерфейс | Android/WinForms, когда View нужно мокать в тестах |
| MVI | однонаправленный поток: Intent → Model (state) → View | Redux-подобные UI, сложное состояние |

MVC естественно ложится на HTTP-сервер и на веб-интерфейс без фреймворка, поэтому выбран он; элементы MVI/Observer есть
во фронтенде (состояние меняется только через `setState`, View перерисовывается по уведомлению).

### MVC на backend (каждый микросервис)

```
HTTP-запрос ─► Controller (app.py) ─► Service (service.py) ─► Repository (repository.py) ─► БД
                    │                         │
                    ◄──── View: DTO (schemas.py) → JSON + OpenAPI ◄──┘
```

| Роль | Файлы | Что делает |
|---|---|---|
| **Controller** | `services/*/<pkg>/app.py` | маршруты `@app.route(...)` и обработчики событий `@app.on_event(...)`: разобрать запрос (валидация — pydantic), вызвать сервис, вернуть результат. **Никакого SQL и бизнес-правил** |
| **Model** | `service.py` + `repository.py` + `schemas.py` | бизнес-правила (Service), доступ к данным (Repository), структуры данных (pydantic-модели) |
| **View** | `schemas.py` (`*Out`) → JSON; OpenAPI/Swagger; веб-интерфейс | представление данных клиенту. Для REST-API «вью» — это сериализованный DTO; для человека — UI |

Пример (payment-service): контроллер в одну строку —
```python
@app.route("GET", "/api/payments/by-booking/{booking_id}", ..., auth="user")
def by_booking(ctx: Ctx, booking_id: str):
    return svc.get_for_booking(ctx.user, booking_id)          # Controller → Service
```

### MVC в веб-интерфейсе (`frontend/public/js`)

```
действие пользователя ─► Controller ─► Service / Repository ─► HttpClient ─► API gateway
                              │
                              └─► Model.setState() ─(Observer)─► Controller.render() ─► View(state) ─► DOM
```

| Роль | Папка | Пример |
|---|---|---|
| **Model** | `js/models/models.js` | `catalog`, `bookings`, `session`… — объекты `Observable` с состоянием экрана |
| **View** | `js/views/*.js` | `bookingsView(state)` — **чистая функция** «состояние → HTML»; не ходит в сеть, не меняет состояние; все данные экранируются (защита от XSS) |
| **Controller** | `js/controllers/*.js` | `BookingsController`: обрабатывает клики (`data-action="cancel"`), вызывает репозиторий, обновляет модель |
| (каркас) | `js/core/controller.js`, `js/controllers/app.js` | базовый класс контроллера, роутер и защита страниц по ролям |

---

## 3. Repository

**Что это:** объект, который прячет доступ к данным за методами предметной области (`find_by_booking`, `take_seats`), чтобы остальной
код не знал про SQL/HTTP.

| Где | Классы |
|---|---|
| backend | `UserRepository` (auth-service, `auth_users`), `ProfileRepository`, `EventRepository` (events + reservations), `BookingRepository`, `PaymentRepository`, `NotificationRepository` — файлы `services/*/<pkg>/repository.py` |
| frontend | `AuthRepository`, `EventRepository`, `BookingRepository`, `NotificationRepository`, `ProfileRepository`, `SystemRepository` — `frontend/public/js/repositories/repositories.js` (обёртки над REST API gateway) |

Особенности реализации:
* методы принимают необязательный `ex` — **транзакцию** (`Tx`): тогда изменения идут в одной транзакции с записью события в outbox;
* атомарные операции выражены в репозитории: `EventRepository.take_seats()` — `UPDATE … SET available = available - ? WHERE available >= ?` (защита от перепродажи), `BookingRepository.cancel()` — условный переход статуса;
* SQL одинаково работает в SQLite и PostgreSQL — смена СУБД затрагивает только `microkit/db.py`.

## 4. Services (слой бизнес-логики)

**Что это:** классы с правилами предметной области; не знают про HTTP (Flask) и SQL.

| Сервис | Правила |
|---|---|
| `AuthService` | уникальность email, хэширование, защита от перебора (одинаковое время ответа), выпуск JWT, создание администратора |
| `ProfileService` | создание профиля по событию, доступ «только свой профиль, кроме admin» |
| `EventService` | дата в будущем, нельзя уменьшить вместимость ниже занятых мест, нельзя отменить мероприятие с активными бронями, идемпотентный резерв |
| `BookingService` | сага: `pending → confirmed / cancelled`, компенсации, Idempotency-Key, таймаут неоплаченной брони, возврат при «оплате после отмены» |
| `PaymentService` | списание, отказ, возврат ровно один раз, аннулирование при гонке событий |
| `NotificationService` | какое уведомление и с каким текстом создать на каждое событие, без дублей |
| frontend: `SessionService`, `BookingService`, `NotificationService`, `ToastService` | вход/выход и хранение токена, создание брони + ожидание результата оплаты, счётчик непрочитанных |

Внешние зависимости сервисов спрятаны за **адаптерами**: `booking_service/event_catalog.py` (`EventCatalog` — REST-клиент event-service),
`notification_service/sender.py` (`Sender` — канал доставки, сейчас `LogEmailSender`).

## 5. DI (Dependency Injection)

**Что это:** объект не создаёт свои зависимости сам, а получает их через конструктор; кто что получает — решает один «composition root».

| Где | Как |
|---|---|
| `libs/microkit/microkit/di.py` | `Container`: `singleton()`, `factory()`, `instance()`, **автоматическое внедрение по аннотациям типов** конструктора, обнаружение циклов, `overrides` для тестов |
| `services/*/<pkg>/app.py` → `build_container()` | composition root каждого сервиса: `PaymentService(repo: PaymentRepository, settings: Settings)` — контейнер сам подставит `PaymentRepository(db: Database)` |
| `frontend/public/js/core/di.js` + `js/main.js` | контейнер фронтенда; в `main.js` собрано всё приложение: HttpClient → репозитории → сервисы → контроллеры |
| `tests/test_services.py` | **польза DI**: `build_container(..., overrides={EventCatalog: FakeEvents()})` — бизнес-логика бронирования тестируется без сети; `overrides={Sender: RecordingSender()}` — уведомления без «почты» |

```python
def build_container(settings, db, app, overrides=None) -> Container:          # booking-service
    c = Container(overrides)
    c.instance(Settings, settings).instance(Database, db)
    c.factory(EventCatalog, lambda: EventCatalog(app.client("event-service")))  # реальный HTTP-адаптер
    c.singleton(BookingRepository).singleton(BookingService)                    # зависимости — по аннотациям
    return c
```

---

## 6. Остальные паттерны в проекте

| Паттерн | Где |
|---|---|
| API Gateway, Aggregator | `gateway/` — маршрутизация, JWT, rate limit; `/api/bookings/{id}/details`, `/api/me/overview` собирают данные из 3 сервисов |
| Database per Service | 6 отдельных PostgreSQL в `docker-compose.yml` |
| Saga (хореография) | `booking-service` + события `booking.* / payment.*`, компенсация — возврат мест и денег |
| Transactional Outbox / Idempotent Consumer (Inbox) | `microkit/db.py` (`tx.emit`), `microkit/bus.py` (`OutboxRelay`, `idempotent`) |
| Circuit Breaker, Retry, Timeout | `microkit/http.py` (`ServiceClient`, `CircuitBreaker`) |
| Dead Letter Queue | поток `evt-dlq` в Redis |
| Adapter / Strategy | `EventCatalog`, `Sender` (`LogEmailSender` можно заменить на SMTP-реализацию) |
| Observer | `frontend/public/js/core/observable.js` — модели уведомляют контроллеры |

## 7. Короткие ответы для защиты

* **Где MVC?** Backend: контроллеры — `app.py`, модель — `service.py` + `repository.py` + `schemas.py`, представление — JSON-DTO/Swagger. Frontend: `models/`, `views/`, `controllers/`.
* **Где Repository?** `repository.py` в каждом сервисе и `js/repositories/` в UI — весь SQL и все HTTP-вызовы к API только там.
* **Где Services?** `service.py` в каждом сервисе и `js/services/` в UI — бизнес-правила.
* **Где DI?** `microkit/di.py` + `build_container()` в каждом `app.py`; `js/core/di.js` + `js/main.js`; подмена зависимостей в `tests/test_services.py`.
* **Монолит или микросервисы?** Микросервисы: своя БД у каждого сервиса, общение через REST и события. Распределённый монолит (общая БД) был бы проще, но связывал бы сервисы схемой.
