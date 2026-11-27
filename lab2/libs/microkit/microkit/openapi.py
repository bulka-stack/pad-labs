"""Генерация OpenAPI 3.1 из описания маршрутов и pydantic-моделей — документация не расходится с кодом."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, create_model

ERROR_SCHEMA = {
    "type": "object",
    "properties": {"error": {"type": "object", "properties": {
        "code": {"type": "string", "examples": ["not_found"]},
        "message": {"type": "string"},
        "details": {},
        "request_id": {"type": "string"}}, "required": ["code", "message", "request_id"]}},
    "required": ["error"],
}

_STATUS_TEXT = {200: "Успех", 201: "Создано", 202: "Принято", 204: "Нет содержимого", 400: "Некорректный запрос",
                401: "Нет или недействителен токен", 403: "Недостаточно прав", 404: "Не найдено", 409: "Конфликт",
                422: "Ошибка валидации", 429: "Превышен лимит запросов", 500: "Внутренняя ошибка",
                502: "Ошибка внешнего сервиса", 503: "Сервис недоступен", 504: "Таймаут внешнего сервиса"}

_PAGE_CACHE: dict[str, type[BaseModel]] = {}


def page_model(item: type[BaseModel]) -> type[BaseModel]:
    """Модель страницы списка: {items, total, limit, offset}."""
    name = f"{item.__name__}Page"
    if name not in _PAGE_CACHE:
        _PAGE_CACHE[name] = create_model(name, items=(list[item], ...), total=(int, ...), limit=(int, ...), offset=(int, ...))  # type: ignore[valid-type]
    return _PAGE_CACHE[name]


@dataclass
class RouteInfo:
    method: str
    path: str                       # в виде /api/x/{id}
    summary: str
    description: str = ""
    tags: list[str] = field(default_factory=list)
    body: type[BaseModel] | None = None
    query: type[BaseModel] | None = None
    response: type[BaseModel] | None = None
    responses: dict[int, str] = field(default_factory=dict)
    auth: str = "public"
    success: int = 200
    internal: bool = False
    headers: list[dict[str, Any]] = field(default_factory=list)   # дополнительные параметры-заголовки (Idempotency-Key)


def _ref(model: type[BaseModel], components: dict[str, Any]) -> dict[str, Any]:
    schema = model.model_json_schema(ref_template="#/components/schemas/{model}")
    for name, s in schema.pop("$defs", {}).items():
        components[name] = s
    components[model.__name__] = schema
    return {"$ref": f"#/components/schemas/{model.__name__}"}


def build_spec(*, title: str, version: str, description: str, routes: list[RouteInfo], servers: list[str] | None = None) -> dict[str, Any]:
    components: dict[str, Any] = {"Error": ERROR_SCHEMA}
    paths: dict[str, Any] = {}
    for r in routes:
        params: list[dict[str, Any]] = []
        for name in _path_params(r.path):
            params.append({"name": name, "in": "path", "required": True, "schema": {"type": "string"}})
        if r.query:
            sch = r.query.model_json_schema()
            req = set(sch.get("required", []))
            for name, prop in sch.get("properties", {}).items():
                p = {"name": name, "in": "query", "required": name in req, "schema": {k: v for k, v in prop.items() if k != "title"}}
                if prop.get("description"):
                    p["description"] = prop["description"]
                params.append(p)
        params += r.headers
        op: dict[str, Any] = {"summary": r.summary, "operationId": _op_id(r), "tags": r.tags or ["default"], "parameters": params, "responses": {}}
        if r.description:
            op["description"] = r.description
        if r.body:
            op["requestBody"] = {"required": True, "content": {"application/json": {"schema": _ref(r.body, components)}}}
        ok: dict[str, Any] = {"description": _STATUS_TEXT.get(r.success, "Успех")}
        if r.response and r.success != 204:
            ok["content"] = {"application/json": {"schema": _ref(r.response, components)}}
        op["responses"][str(r.success)] = ok
        extra = dict(r.responses)
        if r.auth != "public":
            extra.setdefault(401, _STATUS_TEXT[401])
            if r.auth != "any" and r.auth != "user":
                extra.setdefault(403, _STATUS_TEXT[403])
            else:
                extra.setdefault(403, _STATUS_TEXT[403])
            op["security"] = [{"bearerAuth": []}]
        if r.body or r.query:
            extra.setdefault(422, _STATUS_TEXT[422])
        extra.setdefault(500, _STATUS_TEXT[500])
        for status, text in sorted(extra.items()):
            op["responses"][str(status)] = {"description": text, "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}}
        paths.setdefault(r.path, {})[r.method.lower()] = op
    spec = {
        "openapi": "3.1.0",
        "info": {"title": title, "version": version, "description": description},
        "paths": paths,
        "components": {"schemas": components, "securitySchemes": {"bearerAuth": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}}},
    }
    if servers:
        spec["servers"] = [{"url": s} for s in servers]
    return spec


def _path_params(path: str) -> list[str]:
    import re
    return re.findall(r"\{(\w+)\}", path)


def _op_id(r: RouteInfo) -> str:
    import re
    return r.method.lower() + "_" + re.sub(r"[^A-Za-z0-9]+", "_", r.path).strip("_")


SWAGGER_HTML = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><title>{title} — API</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="https://unpkg.com/swagger-ui-dist@5.17.14/swagger-ui.css"></head>
<body><div id="swagger"></div>
<script src="https://unpkg.com/swagger-ui-dist@5.17.14/swagger-ui-bundle.js"></script>
<script>window.ui = SwaggerUIBundle({{url: "/openapi.json", dom_id: "#swagger", persistAuthorization: true, deepLinking: true}});</script>
</body></html>"""
