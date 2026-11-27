"""microkit — общий каркас микросервисов EventHub.

Не содержит бизнес-логики. Даёт каждому сервису одинаковые «инженерные» возможности:
конфигурация из окружения, JSON-логи с request_id, единый формат ошибок, JWT, доступ к БД
(SQLite для разработки / PostgreSQL в docker-compose), надёжная публикация событий
(transactional outbox + idempotent inbox) через Redis Streams, health/ready, OpenAPI + Swagger UI.
"""
__version__ = "1.0.0"
