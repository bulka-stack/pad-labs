# Справочник API (через gateway, `http://localhost:8000`)

Интерактивно: **Swagger UI `/docs`**, спецификация `/openapi.json` (объединённая). Для каждого сервиса также есть собственные `/docs` и
`/openapi.json` (при прямом обращении к порту сервиса). Выгруженные файлы: [`docs/openapi/`](openapi/).

Авторизация: `Authorization: Bearer <access_token>`. Роли: `user` (по умолчанию), `admin`.

## Auth
| Метод | Путь | Доступ | Описание |
|---|---|---|---|
| POST | `/api/auth/register` | public (лимит) | Регистрация `{email, password ≥ 8, full_name}` → `201` |
| POST | `/api/auth/login` | public (лимит) | Вход `{email, password}` → `{access_token, token_type, expires_in}` |
| GET | `/api/auth/me` | user | Учётная запись по токену |

## Пользователи
| Метод | Путь | Доступ | Описание |
|---|---|---|---|
| GET | `/api/users/me` | user | Мой профиль |
| PATCH | `/api/users/me` | user | Изменить `full_name` / `phone` |
| GET | `/api/users/{id}` | user (свой) / admin | Профиль |
| GET | `/api/users` | admin | Список с пагинацией |

## Мероприятия
| Метод | Путь | Доступ | Описание |
|---|---|---|---|
| GET | `/api/events?q=&only_available=&status=&limit=&offset=` | public | Каталог, поиск по названию/площадке |
| GET | `/api/events/{id}` | public | Мероприятие и остаток мест |
| POST | `/api/events` | admin | Создать |
| PUT | `/api/events/{id}` | admin | Изменить (вместимость нельзя сделать меньше занятых мест) |
| DELETE | `/api/events/{id}` | admin | Отменить (если нет активных броней) |

## Бронирования
| Метод | Путь | Доступ | Описание |
|---|---|---|---|
| POST | `/api/bookings` | user | Создать бронь `{event_id, quantity 1..10, payment_token}`; заголовок `Idempotency-Key` |
| GET | `/api/bookings?status=&limit=&offset=` | user (свои) / admin (все) | Список |
| GET | `/api/bookings/{id}` | владелец / admin | Бронь |
| POST | `/api/bookings/{id}/cancel` | владелец / admin | Отмена (идемпотентна) |
| GET | `/api/bookings/{id}/details` | владелец / admin | **Агрегация**: бронь + мероприятие + платёж; при недоступности части сервисов — `degraded: [...]` |

## Платежи / уведомления
| Метод | Путь | Доступ | Описание |
|---|---|---|---|
| GET | `/api/payments`, `/api/payments/{id}`, `/api/payments/by-booking/{booking_id}` | user (свои) / admin | Платежи |
| GET | `/api/notifications?unread=true` | user (свои) / admin | Лента уведомлений |
| POST | `/api/notifications/{id}/read` | владелец | Отметить прочитанным |

## Агрегация и служебные
| Метод | Путь | Доступ | Описание |
|---|---|---|---|
| GET | `/api/me/overview` | user | Профиль + последние брони + число непрочитанных (из 3 сервисов) |
| GET | `/api/status` | public | Состояние всех сервисов (опрос их `/ready`) |
| GET | `/health` | public | Liveness: процесс жив (есть у gateway и каждого сервиса) |
| GET | `/ready` | public | Readiness: БД и брокер доступны (`200`/`503`) |

## Формат ошибки (единый для всех сервисов)

```json
{"error": {"code": "not_enough_seats", "message": "Недостаточно свободных мест", "request_id": "9f8f…", "details": [ … ]}}
```
`details` есть у ошибок валидации (`422`): `[{"field": "email", "message": "…", "type": "value_error"}]`.

| HTTP | `code` (примеры) | Когда |
|---|---|---|
| 400 | `bad_request`, `invalid_json`, `invalid_path`, `starts_in_past` | Нечитаемое тело, нарушено правило |
| 401 | `unauthorized`, `invalid_token`, `token_expired`, `invalid_credentials` | Нет/плохой токен, неверный пароль |
| 403 | `forbidden` | Недостаточно прав |
| 404 | `not_found`, `event_not_found`, `route_not_found` | Нет ресурса (в т. ч. чужого) |
| 409 | `email_taken`, `not_enough_seats`, `capacity_below_reserved`, `event_not_available` | Конфликт состояния |
| 422 | `validation_error` | Неверные входные данные |
| 429 | `rate_limited` | Превышен лимит; заголовок `Retry-After` |
| 502/503/504 | `bad_gateway`, `service_unavailable`, `circuit_open`, `upstream_timeout` | Сбой, недоступность или таймаут зависимости/БД |
| 500 | `internal_error` | Непредвиденная ошибка (без стек-трейса; подробности в логе по `request_id`) |

## Тестовые платёжные токены

| `payment_token` | Результат |
|---|---|
| `tok_visa` (любой `tok_*`) | успех |
| `tok_declined…` | `payment.failed`, `card_declined` |
| `tok_insufficient…` | `payment.failed`, `insufficient_funds` |
| `tok_error…` | сбой провайдера: повторы → DLQ → бронь отменится по таймауту |
| без префикса `tok_` | `invalid_payment_token` |
| сумма > `PAYMENT_MAX_AMOUNT_CENTS` | `amount_limit_exceeded` |
