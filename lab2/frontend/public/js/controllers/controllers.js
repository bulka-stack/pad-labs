// Controller: связывает View и Model. Получает действия пользователя, вызывает сервисы/репозитории, меняет Model.
import { Controller } from '../core/controller.js';
import { ApiError } from '../core/http.js';
import { loginView } from '../views/auth.js';
import { catalogView, eventView } from '../views/catalog.js';
import { bookingsView } from '../views/bookings.js';
import { notificationsView } from '../views/notifications.js';
import { profileView } from '../views/profile.js';
import { adminView } from '../views/admin.js';
import { fromLocalInput, toCents } from '../services/format.js';

const msg = (e) => (e instanceof ApiError ? e.friendly : String(e?.message || e));

// ---------------------------------------------------------------------------------------------- вход и регистрация
export class AuthController extends Controller {
  constructor({ authForm, session, sessionService, router }) {
    super(loginView);
    Object.assign(this, { authForm, session, sessionService, router });
    this.actions = {
      'mode-login': () => this.authForm.setState({ mode: 'login', error: null }),
      'mode-register': () => this.authForm.setState({ mode: 'register', error: null }),
      login: (form) => this.#submit(form, (d) => this.sessionService.login(d.email, d.password)),
      register: (form) => this.#submit(form, (d) => this.sessionService.register(d.email, d.password, d.full_name)),
    };
  }

  models() { return [this.authForm]; }
  onEnter() { this.authForm.setState({ mode: 'login', error: null, loading: false }); }

  async #submit(form, fn) {
    this.authForm.setState({ loading: true, error: null });
    try {
      await fn(Controller.formData(form));
      this.authForm.setState({ loading: false });
      this.router.navigate(sessionStorage.getItem('returnTo') || '/');
      sessionStorage.removeItem('returnTo');
    } catch (e) {
      this.authForm.setState({ loading: false, error: msg(e) });
    }
  }
}

// ---------------------------------------------------------------------------------------------- каталог
export class CatalogController extends Controller {
  constructor({ catalog, eventRepo }) {
    super(catalogView);
    Object.assign(this, { catalog, eventRepo, timer: null });
    const search = (el) => { clearTimeout(this.timer); this.timer = setTimeout(() => this.#load(this.el.querySelector('[name=q]').value), el.tagName === 'FORM' ? 0 : 250); };
    this.actions = {
      search,
      'toggle-available': (el) => { this.catalog.setState({ onlyAvailable: el.checked }); return this.#load(this.catalog.state.q); },
    };
  }

  models() { return [this.catalog]; }
  onEnter() { return this.#load(this.catalog.state.q); }
  onLeave() { clearTimeout(this.timer); }

  async #load(q) {
    this.catalog.setState({ q, loading: true, error: null });
    try {
      const r = await this.eventRepo.list({ q, only_available: this.catalog.state.onlyAvailable || undefined, limit: 50 });
      if (q === this.catalog.state.q) this.catalog.setState({ items: r.items, total: r.total, loading: false });
    } catch (e) {
      this.catalog.setState({ loading: false, error: msg(e) });
    }
  }
}

// ---------------------------------------------------------------------------------------------- страница мероприятия + бронирование
export class EventController extends Controller {
  constructor({ eventPage, eventRepo, bookingService, session, router, notificationService }) {
    super(eventView);
    Object.assign(this, { eventPage, eventRepo, bookingService, session, router, notificationService, stopWatch: null });
    this.actions = { book: (form) => this.#book(form) };
  }

  models() { return [this.eventPage]; }
  isLoggedIn() { return !!this.session.state.token; }

  async onEnter({ id }) {
    this.eventPage.setState({ event: null, loading: true, error: null, booking: null, bookingError: null, submitting: false });
    await this.#reload(id);
  }

  onLeave() { this.stopWatch?.(); }

  async #reload(id) {
    try {
      this.eventPage.setState({ event: await this.eventRepo.get(id), loading: false });
    } catch (e) {
      this.eventPage.setState({ loading: false, error: e.status === 404 ? 'Мероприятие не найдено' : msg(e) });
    }
  }

  async #book(form) {
    if (!this.isLoggedIn()) {
      sessionStorage.setItem('returnTo', `/event/${this.params.id}`);
      return this.router.navigate('/login');
    }
    const d = Controller.formData(form);
    this.eventPage.setState({ submitting: true, bookingError: null, booking: null });
    try {
      const b = await this.bookingService.book({ eventId: this.params.id, quantity: d.quantity, paymentToken: d.paymentToken });
      this.eventPage.setState({ booking: b, submitting: false });
      this.stopWatch?.();
      this.stopWatch = this.bookingService.watch(b.id, (nb) => {
        this.eventPage.setState({ booking: nb });
        if (nb.status !== 'pending') { this.#reload(this.params.id); this.notificationService.refreshUnread(); }
      });
      await this.#reload(this.params.id);
    } catch (e) {
      this.eventPage.setState({ submitting: false, bookingError: msg(e) });
    }
  }
}

// ---------------------------------------------------------------------------------------------- мои брони
export class BookingsController extends Controller {
  constructor({ bookings, bookingRepo, toastService, notificationService }) {
    super(bookingsView);
    Object.assign(this, { bookings, bookingRepo, toastService, notificationService, poll: null });
    this.actions = {
      'toggle-details': (el) => this.#toggle(el.dataset.id),
      cancel: (el) => this.#cancel(el.dataset.id),
    };
  }

  models() { return [this.bookings]; }

  async onEnter() {
    this.bookings.setState({ loading: true, error: null, openId: null, confirmId: null });
    await this.#load();
    let tick = 0;
    this.poll = setInterval(() => {
      tick += 1;
      if (this.bookings.state.items.some((b) => b.status === 'pending')) this.#load();         // ждём результат оплаты
      const open = this.bookings.state.openId;
      if (open && tick % 2 === 0) this.#loadDetails(open);                                      // платёж/возврат обновляются асинхронно
    }, 1000);
  }

  onLeave() { clearInterval(this.poll); }

  async #load() {
    try {
      const r = await this.bookingRepo.list({ limit: 50 });
      this.bookings.setState({ items: r.items, total: r.total, loading: false });
    } catch (e) {
      this.bookings.setState({ loading: false, error: msg(e) });
    }
  }

  async #toggle(id) {
    if (this.bookings.state.openId === id) return this.bookings.setState({ openId: null });
    this.bookings.setState({ openId: id });
    await this.#loadDetails(id);
  }

  async #loadDetails(id) {
    try {
      const d = await this.bookingRepo.details(id);
      this.bookings.setState({ details: { ...this.bookings.state.details, [id]: d } });
    } catch (e) { if (e.status !== 401) this.toastService.error(msg(e)); }
  }

  async #cancel(id) {
    if (this.bookings.state.confirmId !== id) return this.bookings.setState({ confirmId: id });   // первый клик — просим подтвердить
    this.bookings.setState({ confirmId: null });
    try {
      await this.bookingRepo.cancel(id);
      this.toastService.ok('Бронь отменена, возврат оформляется');
      await this.#load();
      if (this.bookings.state.openId === id) this.#loadDetails(id);
      this.notificationService.refreshUnread();
    } catch (e) { this.toastService.error(msg(e)); }
  }
}

// ---------------------------------------------------------------------------------------------- уведомления
export class NotificationsController extends Controller {
  constructor({ notifications, notificationRepo, notificationService, toastService }) {
    super(notificationsView);
    Object.assign(this, { notifications, notificationRepo, notificationService, toastService, poll: null });
    this.actions = { read: (el) => this.#read(el.dataset.id) };
  }

  models() { return [this.notifications]; }

  async onEnter() {
    this.notifications.setState({ loading: true, error: null });
    await this.#load();
    this.poll = setInterval(() => this.#load(), 5000);
  }

  onLeave() { clearInterval(this.poll); }

  async #load() {
    try {
      const r = await this.notificationRepo.list({ limit: 50 });
      this.notifications.setState({ items: r.items, total: r.total, loading: false });
      this.notificationService.refreshUnread();
    } catch (e) {
      this.notifications.setState({ loading: false, error: msg(e) });
    }
  }

  async #read(id) {
    try {
      const n = await this.notificationRepo.markRead(id);
      this.notifications.setState({ items: this.notifications.state.items.map((x) => (x.id === id ? n : x)) });
      this.notificationService.refreshUnread();
    } catch (e) { this.toastService.error(msg(e)); }
  }
}

// ---------------------------------------------------------------------------------------------- профиль
export class ProfileController extends Controller {
  constructor({ profile, profileRepo, session, toastService }) {
    super(profileView);
    Object.assign(this, { profile, profileRepo, session, toastService, retry: null });
    this.actions = { save: (form) => this.#save(form) };
  }

  models() { return [this.profile]; }

  async onEnter() {
    this.profile.setState({ loading: true, error: null, saved: false });
    await this.#load(5);
  }

  onLeave() { clearTimeout(this.retry); }

  /** Профиль создаётся асинхронно (событие user.registered), поэтому сразу после регистрации его может ещё не быть — повторяем. */
  async #load(attempts) {
    try {
      this.profile.setState({ profile: await this.profileRepo.mine(), loading: false, error: null });
    } catch (e) {
      if (e.status === 404 && attempts > 0) { this.retry = setTimeout(() => this.#load(attempts - 1), 700); return; }
      this.profile.setState({ loading: false, error: msg(e) });
    }
  }

  async #save(form) {
    const d = Controller.formData(form);
    this.profile.setState({ saving: true, error: null, saved: false });
    try {
      const patch = { full_name: d.full_name };
      if (d.phone) patch.phone = d.phone;
      const p = await this.profileRepo.update(patch);
      this.profile.setState({ profile: p, saving: false, saved: true });
      this.session.setState({ user: { ...this.session.state.user, full_name: p.full_name } });
    } catch (e) {
      this.profile.setState({ saving: false, error: msg(e) });
    }
  }
}

// ---------------------------------------------------------------------------------------------- админ-панель
export class AdminController extends Controller {
  constructor({ admin, eventRepo, bookingRepo, profileRepo, systemRepo, toastService }) {
    super(adminView);
    Object.assign(this, { admin, eventRepo, bookingRepo, profileRepo, systemRepo, toastService });
    this.actions = {
      tab: (el) => this.#tab(el.dataset.tab),
      'new-event': () => this.admin.setState({ editing: {} }),
      'edit-event': (el) => this.admin.setState({ editing: this.admin.state.events.find((e) => e.id === el.dataset.id) }),
      'cancel-edit': () => this.admin.setState({ editing: null }),
      'save-event': (form) => this.#save(form),
      'cancel-event': (el) => this.#cancelEvent(el.dataset.id),
      'refresh-status': () => this.#load('status'),
    };
  }

  models() { return [this.admin]; }
  onEnter() { this.admin.setState({ error: null, editing: null, confirmId: null }); return this.#tab(this.admin.state.tab); }

  #tab(tab) { this.admin.setState({ tab, error: null, editing: null }); return this.#load(tab); }

  async #load(tab) {
    try {
      if (tab === 'events') this.admin.setState({ events: (await this.eventRepo.list({ status: 'all', limit: 100 })).items });
      if (tab === 'bookings') this.admin.setState({ bookings: (await this.bookingRepo.list({ limit: 100 })).items });
      if (tab === 'users') this.admin.setState({ users: (await this.profileRepo.list({ limit: 100 })).items });
      if (tab === 'status') this.admin.setState({ status: await this.systemRepo.status() });
    } catch (e) { this.admin.setState({ error: msg(e) }); }
  }

  async #save(form) {
    const d = Controller.formData(form);
    const body = {
      title: d.title, description: d.description, venue: d.venue, starts_at: fromLocalInput(d.starts_at),
      price_cents: toCents(d.price), currency: d.currency.toUpperCase(), capacity: Number(d.capacity),
    };
    try {
      if (d.id) await this.eventRepo.update(d.id, body); else await this.eventRepo.create(body);
      this.toastService.ok(d.id ? 'Мероприятие обновлено' : 'Мероприятие создано');
      this.admin.setState({ editing: null });
      await this.#load('events');
    } catch (e) {
      this.admin.setState({ editing: { ...this.admin.state.editing, ...body, id: d.id || undefined, error: msg(e) } });
    }
  }

  async #cancelEvent(id) {
    if (this.admin.state.confirmId !== id) { this.toastService.push('info', 'Нажмите «Отменить» ещё раз, чтобы подтвердить'); return this.admin.setState({ confirmId: id }); }
    this.admin.setState({ confirmId: null });
    try {
      await this.eventRepo.cancel(id);
      this.toastService.ok('Мероприятие отменено');
      await this.#load('events');
    } catch (e) { this.toastService.error(msg(e)); }
  }
}
