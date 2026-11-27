# infrastructure/

Что именно «инфраструктура» в EventHub и где она описана:

| Компонент | Где описан | Роль |
|---|---|---|
| 6 × PostgreSQL 16 | `docker-compose.yml` (сервисы `*-db`, тома `*-data`) | по одной БД на микросервис; пароли — переменные `*_DB_PASSWORD` |
| Redis 7 | `docker-compose.yml`, [`redis/redis.conf`](redis/redis.conf) | брокер (Redis Streams) и счётчики rate limit |
| Сборка образов | `services/*/Dockerfile`, `gateway/Dockerfile` | контекст — корень `lab2/`, т. к. в образ копируется общая библиотека `libs/microkit` |
| Конфигурация окружения | `.env.example` | секреты и параметры без правки кода |
| Запуск без Docker | `scripts/run_local.py` | все сервисы в одном процессе, SQLite + брокер в памяти (или `--redis`) |

## Redis

В compose Redis стартует с `--appendonly yes`, чтобы потоки событий пережили перезапуск контейнера. Для «боевого» запуска см. [`redis/redis.conf`](redis/redis.conf)
(AOF `everysec`, пароль, ограничение памяти без вытеснения ключей — вытеснение потоков привело бы к потере событий).

## PostgreSQL

Схема создаётся самими сервисами при старте (версионированные миграции, таблица `schema_migrations`), поэтому в `infrastructure/postgres/` нет
init-скриптов. Резервное копирование одной БД:

```bash
docker compose exec booking-db pg_dump -U booking booking > booking.sql
```

Посмотреть данные конкретного сервиса:

```bash
docker compose exec booking-db psql -U booking -d booking -c "SELECT id, status, cancel_reason FROM bookings ORDER BY created_at DESC LIMIT 5;"
docker compose exec booking-db psql -U booking -d booking -c "SELECT event_type, published_at FROM outbox ORDER BY created_at DESC LIMIT 5;"
```

## Разделение сетей (для «боевой» схемы)

В учебном compose порты сервисов 8001–8006 проброшены наружу — только для отладки (Swagger каждого сервиса). В production наружу открывают
только gateway (`8000`), а БД, Redis и сервисы остаются во внутренней сети compose/кластера.
