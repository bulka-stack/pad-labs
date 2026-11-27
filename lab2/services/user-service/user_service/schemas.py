from __future__ import annotations

from pydantic import BaseModel, Field, model_validator

from microkit.schemas import PageQuery


class ProfileOut(BaseModel):
    user_id: str
    email: str
    full_name: str
    phone: str | None = None
    role: str
    created_at: str
    updated_at: str


class ProfilePatch(BaseModel):
    full_name: str | None = Field(None, min_length=1, max_length=100)
    phone: str | None = Field(None, pattern=r"^\+?[0-9 \-()]{6,20}$", description="Телефон, например +37369123456")

    @model_validator(mode="after")
    def _not_empty(self):
        if self.full_name is None and self.phone is None:
            raise ValueError("Укажите хотя бы одно поле: full_name или phone")
        return self


class UsersQuery(PageQuery):
    q: str | None = Field(None, max_length=100, description="Поиск по email / имени (подстрока)")
