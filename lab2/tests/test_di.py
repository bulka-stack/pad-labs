"""DI-контейнер: авто-внедрение, singleton/transient, подмена в тестах, диагностика ошибок."""
from __future__ import annotations

import unittest

from tests.harness import SECRET  # noqa: F401  (harness настраивает sys.path)
from microkit.di import Container, DIError  # noqa: E402


class Repo:
    pass


class Clock:
    def now(self) -> int:
        return 1


class Svc:
    def __init__(self, repo: Repo, clock: Clock):
        self.repo, self.clock = repo, clock


class A:
    def __init__(self, b: "B"):
        pass


class B:
    def __init__(self, a: A):
        pass


class Opt:
    def __init__(self, repo: Repo, retries: int = 3):
        self.retries = retries


class ContainerTests(unittest.TestCase):
    def test_autowiring_by_constructor_annotations(self):
        c = Container().singleton(Repo).singleton(Clock).singleton(Svc)
        s = c.resolve(Svc)
        self.assertIs(s.repo, c.resolve(Repo))
        self.assertIs(c.resolve(Svc), s)                      # singleton

    def test_transient_creates_new_object_each_time(self):
        c = Container().singleton(Repo).transient(Opt)
        self.assertIsNot(c.resolve(Opt), c.resolve(Opt))
        self.assertEqual(c.resolve(Opt).retries, 3)           # параметр со значением по умолчанию не требует регистрации

    def test_factory_and_instance(self):
        c = Container().instance(Clock, Clock()).factory(Repo, Repo)
        self.assertIs(c.resolve(Clock), c.resolve(Clock))
        self.assertIsNot(c.resolve(Repo), c.resolve(Repo))

    def test_overrides_replace_real_implementations(self):
        class FakeRepo(Repo):
            pass
        fake = FakeRepo()
        c = Container(overrides={Repo: fake})
        c.singleton(Repo).singleton(Clock).singleton(Svc)     # «боевая» регистрация не перетирает подмену
        self.assertIs(c.resolve(Svc).repo, fake)

    def test_errors_are_explicit(self):
        with self.assertRaisesRegex(DIError, "не зарегистрирована"):
            Container().resolve(Repo)
        c = Container().singleton(A).singleton(B)
        with self.assertRaisesRegex(DIError, "циклическая"):
            c.resolve(A)

        class NoHint:
            def __init__(self, x):
                pass
        with self.assertRaisesRegex(DIError, "нет аннотации"):
            Container().singleton(NoHint).resolve(NoHint)


if __name__ == "__main__":
    unittest.main()
