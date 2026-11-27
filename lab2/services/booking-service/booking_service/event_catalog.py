"""Адаптер к event-service (синхронный REST). Единственное место booking-service, которое знает, как устроен API соседа.

Сервис бронирования зависит от этого класса, а не от HTTP-библиотеки: в тестах его заменяют заглушкой через DI.
"""
from __future__ import annotations

import logging
from typing import Any

from microkit.bootstrap import upstream_error
from microkit.errors import ApiError, BadGateway, Conflict, NotFound
from microkit.http import ServiceClient

log = logging.getLogger("bookings")


class EventCatalog:
    def __init__(self, client: ServiceClient):
        self.client = client

    def get_event(self, event_id: str) -> dict[str, Any]:
        r = self.client.get(f"/api/events/{event_id}")
        if r.status_code == 404:
            raise NotFound("Мероприятие не найдено", code="event_not_found")
        if r.status_code != 200:
            raise BadGateway("event-service вернул неожиданный ответ")
        return r.json()

    def reserve(self, event_id: str, booking_id: str, quantity: int) -> None:
        r = self.client.post(f"/internal/events/{event_id}/reservations", json={"booking_id": booking_id, "quantity": quantity})
        if r.status_code in (200, 201):
            return
        code, msg = upstream_error(r)
        if r.status_code == 409:
            raise Conflict(msg or "Недостаточно мест", code=code)
        if r.status_code == 404:
            raise NotFound("Мероприятие не найдено", code="event_not_found")
        raise BadGateway("Не удалось зарезервировать места")

    def release(self, booking_id: str) -> None:
        """Компенсация: вернуть места. Сбой не пробрасывается — места в любом случае вернёт отмена брони по таймауту."""
        try:
            self.client.request("DELETE", f"/internal/reservations/{booking_id}")
        except ApiError as e:
            log.error("не удалось освободить места после сбоя; места вернёт отмена по таймауту", extra={"booking_id": booking_id, "error": e.message})
