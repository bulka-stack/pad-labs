"""Тест веб-интерфейса в настоящем браузере (Chromium через Playwright): пользователь и администратор проходят сценарии
через UI → gateway → микросервисы → брокер. Если Playwright/Chromium не установлены — тест пропускается."""
from __future__ import annotations

import unittest
import uuid
from datetime import datetime, timedelta, timezone

from tests.harness import ADMIN, Stack

try:
    from playwright.sync_api import expect, sync_playwright
    HAVE_PLAYWRIGHT = True
except Exception:  # noqa: BLE001
    HAVE_PLAYWRIGHT = False


def future(days=30) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


@unittest.skipUnless(HAVE_PLAYWRIGHT, "playwright не установлен")
class BrowserUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        try:
            cls.browser = cls.pw.chromium.launch()
        except Exception as e:  # noqa: BLE001
            cls.pw.stop()
            raise unittest.SkipTest(f"Chromium недоступен: {e}") from e
        cls.st = Stack("memory").start()
        cls.ui = cls.st.serve_ui()
        cls.admin = cls.st.admin_token()
        cls.events = {}
        for key, title, cap, price in (("jazz", "Джазовый вечер", 10, 2500), ("rock", "Рок-фестиваль", 5, 4000)):
            r = cls.st.call("POST", "/api/events", cls.admin, json={"title": title, "description": f"Описание: {title}", "venue": "Арена-Север",
                                                                    "starts_at": future(), "price_cents": price, "currency": "USD", "capacity": cap})
            assert r.status_code == 201, r.text
            cls.events[key] = r.json()
        # заголовок с HTML-разметкой: интерфейс обязан показать его как текст, а не выполнить
        r = cls.st.call("POST", "/api/events", cls.admin, json={"title": "<img src=x onerror=window.__xss=1>Хак", "description": "<script>window.__xss=2</script>",
                                                                "venue": "V", "starts_at": future(5), "price_cents": 100, "currency": "USD", "capacity": 1})
        cls.events["xss"] = r.json()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close(); cls.pw.stop(); cls.st.stop()

    def setUp(self):
        self.ctx = self.browser.new_context(locale="ru-RU")
        self.page = self.ctx.new_page()
        self.page.set_default_timeout(8000)
        self.errors: list[str] = []
        self.page.on("pageerror", lambda e: self.errors.append(f"pageerror: {e}"))
        self.page.on("console", lambda m: self.errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
        self.addCleanup(self.ctx.close)

    def register(self, name="Анна Тестова"):
        p = self.page
        email = f"ui-{uuid.uuid4().hex[:8]}@example.com"
        p.goto(self.ui + "/#/login")
        p.get_by_role("tab", name="Регистрация").click()
        p.get_by_label("Имя и фамилия").fill(name)
        p.get_by_label("E-mail").fill(email)
        p.get_by_label("Пароль").fill("secret123")
        p.get_by_role("button", name="Создать аккаунт").click()
        expect(p.get_by_role("heading", name="Мероприятия")).to_be_visible()
        return email

    def login(self, email, password):
        p = self.page
        p.goto(self.ui + "/#/login")
        p.get_by_label("E-mail").fill(email)
        p.get_by_label("Пароль").fill(password)
        p.get_by_role("button", name="Войти", exact=True).click()

    def test_anonymous_catalog_search_and_protected_pages(self):
        p = self.page
        p.goto(self.ui + "/")
        expect(p.get_by_role("link", name="Джазовый вечер")).to_be_visible()
        expect(p.get_by_role("link", name="Рок-фестиваль")).to_be_visible()
        p.get_by_placeholder("Поиск по названию").fill("джаз")           # без учёта регистра и по-русски
        expect(p.get_by_role("link", name="Рок-фестиваль")).to_have_count(0)
        expect(p.get_by_role("link", name="Джазовый вечер")).to_be_visible()
        p.goto(self.ui + "/#/bookings")                                  # без входа — на страницу входа
        expect(p.get_by_role("tab", name="Вход")).to_be_visible()
        p.goto(self.ui + "/#/admin")
        expect(p.get_by_role("tab", name="Вход")).to_be_visible()

    def test_html_in_data_is_escaped(self):
        p = self.page
        p.goto(self.ui + "/")
        expect(p.get_by_text("<img src=x onerror=window.__xss=1>Хак")).to_be_visible()
        self.assertIsNone(p.evaluate("window.__xss ?? null"))

    def test_login_validation_errors_are_shown(self):
        p = self.page
        p.goto(self.ui + "/#/login")
        p.get_by_label("E-mail").fill("nobody@example.com"); p.get_by_label("Пароль").fill("wrongpass1")
        p.get_by_role("button", name="Войти", exact=True).click()
        expect(p.get_by_test_id("form-error")).to_contain_text("Неверный email или пароль")
        p.get_by_role("tab", name="Регистрация").click()
        p.get_by_label("Имя и фамилия").fill("X"); p.get_by_label("E-mail").fill("bad"); p.get_by_label("Пароль").fill("1")
        p.get_by_role("button", name="Создать аккаунт").click()
        expect(p.get_by_test_id("form-error")).to_contain_text("email")

    def test_user_journey_register_book_pay_cancel_notifications_profile(self):
        p = self.page
        self.register()
        expect(p.locator(".who")).to_contain_text("Анна Тестова")
        expect(p.get_by_test_id("unread-badge")).to_be_visible()          # приветственное уведомление пришло через брокер

        # --- успешная бронь
        p.get_by_role("link", name="Джазовый вечер").click()
        p.get_by_label("Количество").fill("2")
        p.get_by_role("button", name="Забронировать").click()
        expect(p.get_by_test_id("booking-result")).to_have_attribute("data-status", "confirmed")
        expect(p.get_by_text("свободно 8 из 10")).to_be_visible()

        # --- банк отклонил карту: бронь отменяется, места возвращаются
        p.get_by_label("Способ оплаты").select_option("tok_declined")
        p.get_by_role("button", name="Забронировать").click()
        expect(p.get_by_test_id("booking-result")).to_have_attribute("data-status", "cancelled")
        expect(p.get_by_test_id("booking-result")).to_contain_text("оплата не прошла")
        expect(p.get_by_text("свободно 8 из 10")).to_be_visible()

        # --- превышение количества мест — ошибка из API показывается пользователю
        p.get_by_label("Количество").evaluate("el => el.removeAttribute('max')")      # обходим подсказку браузера: проверяем ответ API
        p.get_by_label("Количество").fill("10")
        p.get_by_role("button", name="Забронировать").click()
        expect(p.get_by_test_id("form-error")).to_contain_text("Недостаточно")

        # --- «Мои брони»: детали (агрегация трёх сервисов) и отмена с возвратом
        p.get_by_role("link", name="Мои брони").click()
        rows = p.get_by_test_id("bookings-table").locator("tbody tr[data-booking]")
        expect(rows).to_have_count(2)
        confirmed = p.locator("tr[data-booking]", has=p.get_by_text("Подтверждена"))
        confirmed.get_by_role("button", name="Подробнее").click()
        expect(p.get_by_test_id("booking-details")).to_contain_text("Оплачен")
        confirmed.get_by_role("button", name="Отменить").click()
        confirmed.get_by_role("button", name="Точно отменить?").click()    # двухшаговое подтверждение
        expect(p.locator("tr[data-booking]", has=p.get_by_text("отменена пользователем"))).to_have_count(1)
        expect(p.get_by_test_id("booking-details")).to_contain_text("Возвращён", timeout=12000)   # строка осталась открытой и обновилась сама

        # --- уведомления
        p.get_by_role("link", name="Уведомления").click()
        notes = p.get_by_test_id("notifications")
        expect(notes.get_by_text("Бронь подтверждена").first).to_be_visible()
        expect(notes.get_by_text("Оплата не прошла").first).to_be_visible()
        expect(notes.get_by_text("Возврат средств").first).to_be_visible(timeout=10000)
        before = int(p.get_by_test_id("unread-badge").inner_text())
        notes.get_by_role("button", name="Прочитано").first.click()
        expect(p.get_by_test_id("unread-badge")).to_have_text(str(before - 1))

        # --- профиль
        p.get_by_role("link", name="Профиль").click()
        p.get_by_label("Телефон").fill("+37369123456")
        p.get_by_role("button", name="Сохранить").click()
        expect(p.get_by_text("Сохранено")).to_be_visible()
        p.get_by_label("Телефон").fill("abc")
        p.get_by_role("button", name="Сохранить").click()
        expect(p.get_by_test_id("form-error")).to_be_visible()

        # --- выход и защита страниц; сессия переживает перезагрузку
        p.reload()
        expect(p.locator(".who")).to_contain_text("Анна Тестова")
        p.get_by_role("button", name="Выйти").click()
        expect(p.get_by_role("link", name="Войти")).to_be_visible()
        p.goto(self.ui + "/#/admin")
        expect(p.get_by_role("tab", name="Вход")).to_be_visible()
        self.assertEqual(self.errors, [])

    def test_regular_user_cannot_open_admin_panel(self):
        p = self.page
        self.register("Обычный Пользователь")
        p.goto(self.ui + "/#/admin")
        expect(p.get_by_role("heading", name="Админ-панель")).to_have_count(0)
        expect(p.get_by_role("link", name="Админ-панель")).to_have_count(0)

    def test_admin_manages_events_and_sees_everything(self):
        p = self.page
        self.login(*ADMIN)
        p.get_by_role("link", name="Админ-панель").click()
        expect(p.get_by_role("heading", name="Админ-панель")).to_be_visible()

        p.get_by_role("button", name="+ Создать").click()
        form = p.get_by_test_id("event-form")
        form.get_by_label("Название").fill("Вечер стендапа")
        form.get_by_label("Описание").fill("создано через админ-панель")
        form.get_by_label("Место").fill("Клуб Север")
        form.get_by_label("Начало").fill((datetime.now() + timedelta(days=20)).strftime("%Y-%m-%dT19:00"))
        form.get_by_label("Цена").fill("12,50")
        form.get_by_label("Мест", exact=True).fill("40")
        form.get_by_role("button", name="Создать").click()
        row = p.get_by_test_id("admin-events").locator("tr", has=p.get_by_text("Вечер стендапа"))
        expect(row).to_contain_text("12,50 USD"); expect(row).to_contain_text("40/40")

        row.get_by_role("button", name="Изменить").click()
        form = p.get_by_test_id("event-form")
        form.get_by_label("Мест", exact=True).fill("60")
        form.get_by_role("button", name="Сохранить").click()
        expect(p.get_by_test_id("admin-events").locator("tr", has=p.get_by_text("Вечер стендапа"))).to_contain_text("60/60")

        # валидация на стороне API видна в форме
        p.get_by_role("button", name="+ Создать").click()
        form = p.get_by_test_id("event-form")
        form.get_by_label("Название").fill("Прошлое"); form.get_by_label("Место").fill("V")
        form.get_by_label("Начало").fill("2020-01-01T10:00"); form.get_by_label("Цена").fill("1"); form.get_by_label("Мест", exact=True).fill("1")
        form.get_by_role("button", name="Создать").click()
        expect(p.get_by_test_id("form-error")).to_contain_text("будущем")
        p.get_by_role("button", name="Отмена").click()

        cancel = p.get_by_test_id("admin-events").locator("tr", has=p.get_by_text("Вечер стендапа")).get_by_role("button", name="Отменить")
        cancel.click()
        p.get_by_test_id("admin-events").locator("tr", has=p.get_by_text("Вечер стендапа")).get_by_role("button", name="Точно отменить?").click()
        expect(p.get_by_test_id("admin-events").locator("tr", has=p.get_by_text("Вечер стендапа"))).to_contain_text("Отменено")

        p.get_by_role("tab", name="Пользователи").click()
        expect(p.locator("table").get_by_text("Администратор")).to_be_visible()
        p.get_by_role("tab", name="Брони").click()
        p.get_by_role("tab", name="Сервисы").click()
        expect(p.get_by_test_id("system-status")).to_have_text("всё работает")
        for name in ("auth-service", "booking-service", "payment-service", "notification-service"):
            expect(p.get_by_text(name, exact=True)).to_be_visible()
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
