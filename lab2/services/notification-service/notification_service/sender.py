"""Канал доставки уведомлений (внедряется через DI).

`LogEmailSender` в лабораторной «отправляет» письмо в лог. Для реальной почты пишется другой класс с тем же методом `send()`
(SMTP, SendGrid…), регистрируется в `build_container()` — остальной код не меняется. В тестах подставляется заглушка.
"""
from __future__ import annotations

import logging
from typing import Any, Protocol

log = logging.getLogger("notifications")


class Sender(Protocol):
    channel: str

    def send(self, n: dict[str, Any]) -> None: ...


class LogEmailSender:
    channel = "email"

    def send(self, n: dict[str, Any]) -> None:
        log.info("уведомление отправлено", extra={"channel": self.channel, "to": n["recipient"], "user_id": n["user_id"], "kind": n["kind"], "subject": n["subject"]})
