from __future__ import annotations

from pydantic import BaseModel, Field

from microkit.schemas import PageQuery


class NotificationOut(BaseModel):
    id: str
    user_id: str
    recipient: str | None = None
    kind: str
    subject: str
    body: str
    channel: str
    is_read: bool
    created_at: str


class NotificationsQuery(PageQuery):
    unread: bool = Field(False, description="Только непрочитанные")
    user_id: str | None = Field(None, max_length=64, description="Только для admin")
