"""Минимальный DI-контейнер (Dependency Injection).

Зачем: слои приложения не создают зависимости сами (`PaymentService` не делает `Database(...)` и не импортирует провайдера),
а получают их через конструктор. Благодаря этому:
  * в `create_app()` вся сборка сервиса видна в одном месте («composition root»);
  * в тестах любую зависимость подменяют (`overrides={PaymentRepository: FakeRepo()}`) — бизнес-логику проверяют без БД и сети;
  * контроллеры зависят от абстракций (Protocol/базовый класс), а не от конкретных реализаций.

Использование::

    c = Container()
    c.instance(Settings, settings)                 # готовый объект
    c.singleton(PaymentRepository)                 # класс; аргументы конструктора подставятся по аннотациям типов
    c.singleton(PaymentService)                    # PaymentService(repo: PaymentRepository, settings: Settings)
    c.factory(Clock, lambda: SystemClock())        # своя фабрика (вызывается при каждом resolve)
    service = c.resolve(PaymentService)
"""
from __future__ import annotations

import inspect
import threading
import typing
from typing import Any, Callable, TypeVar

T = TypeVar("T")


class DIError(RuntimeError):
    """Зависимость не зарегистрирована, не хватает аннотации типа или найден цикл."""


class Container:
    def __init__(self, overrides: dict[type, Any] | None = None):
        self._providers: dict[type, tuple[Callable[[], Any], bool]] = {}   # тип -> (фабрика, singleton?)
        self._cache: dict[type, Any] = {}
        self._resolving: list[type] = []
        self._lock = threading.RLock()
        for t, v in (overrides or {}).items():
            self.instance(t, v)
        self._pinned = set(overrides or {})            # переопределения из тестов не перетираются обычной регистрацией

    # -------------------------------------------------------------- регистрация
    def instance(self, key: type[T], value: T) -> "Container":
        if key in getattr(self, "_pinned", ()):
            return self
        self._providers[key] = (lambda: value, True)
        self._cache[key] = value
        return self

    def factory(self, key: type[T], fn: Callable[[], T]) -> "Container":
        if key not in getattr(self, "_pinned", ()):
            self._providers[key] = (fn, False)
        return self

    def singleton(self, key: type[T], impl: type | Callable[..., Any] | None = None) -> "Container":
        """Регистрирует класс (или фабрику) с созданием один раз; параметры конструктора резолвятся автоматически."""
        if key in getattr(self, "_pinned", ()):
            return self
        target = impl or key
        self._providers[key] = (lambda: self.build(target), True)
        self._cache.pop(key, None)
        return self

    def transient(self, key: type[T], impl: type | Callable[..., Any] | None = None) -> "Container":
        if key not in getattr(self, "_pinned", ()):
            target = impl or key
            self._providers[key] = (lambda: self.build(target), False)
        return self

    # -------------------------------------------------------------- получение
    def resolve(self, key: type[T]) -> T:
        with self._lock:
            if key in self._cache:
                return self._cache[key]
            if key not in self._providers:
                raise DIError(f"зависимость {getattr(key, '__name__', key)} не зарегистрирована")
            if key in self._resolving:
                chain = " -> ".join(getattr(k, "__name__", str(k)) for k in [*self._resolving, key])
                raise DIError(f"циклическая зависимость: {chain}")
            self._resolving.append(key)
            try:
                make, single = self._providers[key]
                value = make()
            finally:
                self._resolving.pop()
            if single:
                self._cache[key] = value
            return value

    def build(self, target: Callable[..., T]) -> T:
        """Создаёт объект, подставляя параметры конструктора из контейнера по аннотациям типов."""
        try:
            hints = typing.get_type_hints(target.__init__ if inspect.isclass(target) else target)
        except Exception as e:  # noqa: BLE001
            raise DIError(f"не удалось прочитать аннотации {target}: {e}") from e
        sig = inspect.signature(target)
        kwargs: dict[str, Any] = {}
        for name, p in sig.parameters.items():
            if name == "self" or p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
                continue
            hint = hints.get(name)
            if hint is None:
                if p.default is not p.empty:
                    continue
                raise DIError(f"у параметра {name} нет аннотации типа ({target})")
            if p.default is not p.empty and hint not in self._providers:
                continue                               # необязательная зависимость, которой нет в контейнере
            kwargs[name] = self.resolve(hint)
        return target(**kwargs)

    def has(self, key: type) -> bool:
        return key in self._providers

    def __contains__(self, key: type) -> bool:
        return self.has(key)
