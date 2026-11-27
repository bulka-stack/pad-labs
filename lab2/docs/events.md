# Каталог событий

Транспорт — Redis Streams: поток `evt:<тип события>`, у каждого сервиса-подписчика своя consumer group (имя = имя сервиса),
поэтому событие получают все заинтересованные сервисы независимо. Мёртвые сообщения — поток `evt-dlq`.

## Конверт (одинаков для всех событий)

```json
{
  "id": "6c1b…",                       // уникален; ключ идемпотентности для потребителей (таблица inbox)
  "type": "booking.created",
  "occurred_at": "2026-11-12T16:20:01.123456Z",
  "producer": "booking-service",
  "request_id": "9f8fff424ab444789e6685b6e3e64f83",   // сквозной идентификатор запроса из логов
  "payload": { … }
}
```

## События

| Событие | Производитель | Потребители | Payload (основные поля) | Реакция потребителя |
|---|---|---|---|---|
| `user.registered` | auth-service | user-service, notification-service | `user_id, email, full_name, role` | создать профиль; запомнить e-mail; отправить приветствие |
| `user.profile_updated` | user-service | notification-service | `user_id, email, full_name` | обновить имя в `known_users` |
| `booking.created` | booking-service | payment-service, notification-service | `booking_id, user_id, event_id, event_title, quantity, amount_cents, currency, payment_token` | списать оплату; «бронь принята» |
| `payment.succeeded` | payment-service | booking-service | `payment_id, booking_id, user_id, amount_cents, currency` | бронь → `confirmed` |
| `payment.failed` | payment-service | booking-service, notification-service | то же + `reason` | бронь → `cancelled` (`payment_failed`); «оплата не прошла» |
| `booking.confirmed` | booking-service | notification-service | поля брони + `payment_id` | «бронь подтверждена» |
| `booking.cancelled` | booking-service | event-service, payment-service, notification-service | поля брони + `reason` (`user_cancelled`, `payment_failed`, `payment_timeout`, `payment_after_cancel`) | вернуть места; вернуть деньги / аннулировать платёж; уведомить |
| `payment.refunded` | payment-service | booking-service, notification-service | `payment_id, booking_id, user_id, amount_cents, currency` | зафиксировать возврат; уведомить |

## Гарантии доставки

* **Публикация**: transactional outbox — событие пишется в таблицу `outbox` в той же транзакции, что и изменение данных; фоновый relay отправляет его в Redis и помечает `published_at`. Потеря события при падении между «записал в БД» и «отправил в брокер» исключена.
* **Доставка**: *at-least-once* — без `XACK` сообщение вернётся (`XAUTOCLAIM`), поэтому возможны дубли.
* **Обработка**: *effectively-once* — обёртка `idempotent()` в одной транзакции записывает `(event_id, consumer)` в `inbox` и применяет бизнес-эффект; дубль пропускается.
* **Ядовитые сообщения**: после `max_attempts` (по умолчанию 5) попыток событие переносится в `evt-dlq` и подтверждается, чтобы не блокировать поток.
* **Порядок**: между разными типами событий не гарантируется (поэтому обработаны гонки `cancelled` перед `created`, см. architecture.md).

Посмотреть поток вручную:
```bash
docker compose exec redis redis-cli XLEN evt:booking.created
docker compose exec redis redis-cli XRANGE evt-dlq - + COUNT 5
docker compose exec redis redis-cli XINFO GROUPS evt:booking.created
```
