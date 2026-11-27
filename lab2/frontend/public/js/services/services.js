// Service: прикладная логика клиента, не зависящая от HTML. Получает репозитории и модели через DI.
import { ApiError } from '../core/http.js';

const STORAGE_KEY = 'eventhub.session';
const safeStorage = {
  read() { try { return JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null'); } catch { return null; } },
  write(v) { try { v ? localStorage.setItem(STORAGE_KEY, JSON.stringify(v)) : localStorage.removeItem(STORAGE_KEY); } catch { /* приватный режим */ } },
};

/** Сессия пользователя: вход/выход/регистрация, хранение токена. */
export class SessionService {
  constructor(authRepo, session) {
    this.authRepo = authRepo;
    this.session = session;
    const saved = safeStorage.read();
    if (saved?.token) this.session.setState({ token: saved.token, user: saved.user });
  }

  async login(email, password) {
    const r = await this.authRepo.login({ email, password });
    this.#save(r.access_token, r.user);
    return r.user;
  }

  async register(email, password, fullName) {
    await this.authRepo.register({ email, password, full_name: fullName });
    return this.login(email, password);
  }

  logout() {
    safeStorage.write(null);
    this.session.setState({ token: null, user: null });
  }

  #save(token, user) {
    safeStorage.write({ token, user });
    this.session.setState({ token, user });
  }
}

/** Бронирование: создание с Idempotency-Key и «ожидание» итогового статуса (оплата идёт асинхронно через брокер). */
export class BookingService {
  constructor(bookingRepo) { this.repo = bookingRepo; }

  async book({ eventId, quantity, paymentToken }) {
    const key = crypto.randomUUID ? crypto.randomUUID() : `k${Date.now()}`;
    return this.repo.create({ event_id: eventId, quantity: Number(quantity), payment_token: paymentToken }, key);
  }

  /** Опрашивает бронь, пока статус не станет конечным. Возвращает функцию остановки. */
  watch(id, onUpdate, { intervalMs = 800, timeoutMs = 60000 } = {}) {
    let stopped = false;
    const t0 = Date.now();
    const tick = async () => {
      if (stopped) return;
      try {
        const b = await this.repo.get(id);
        onUpdate(b);
        if (b.status !== 'pending' || Date.now() - t0 > timeoutMs) return;
      } catch (e) {
        if (!(e instanceof ApiError) || e.status === 401) return;
      }
      setTimeout(tick, intervalMs);
    };
    setTimeout(tick, intervalMs);
    return () => { stopped = true; };
  }
}

/** Счётчик непрочитанных уведомлений в шапке: обновляется по таймеру, пока пользователь вошёл. */
export class NotificationService {
  constructor(notificationRepo, notifications, session) {
    this.repo = notificationRepo;
    this.model = notifications;
    this.session = session;
    this.timer = null;
  }

  async refreshUnread() {
    if (!this.session.state.token) return this.model.setState({ unread: 0 });
    try {
      const r = await this.repo.list({ unread: true, limit: 1 });
      this.model.setState({ unread: r.total });
    } catch { /* не критично для интерфейса */ }
  }

  start(intervalMs = 6000) {
    this.stop();
    this.refreshUnread();
    // сразу после входа/регистрации приветствие создаётся асинхронно (через брокер) — проверяем чаще
    this.quick = [1200, 3000].map((ms) => setTimeout(() => this.refreshUnread(), ms));
    this.timer = setInterval(() => this.refreshUnread(), intervalMs);
  }

  stop() { clearInterval(this.timer); (this.quick || []).forEach(clearTimeout); this.timer = null; }
}

/** Всплывающие сообщения (toast). Сервис меняет Model — View сама перерисуется. */
export class ToastService {
  constructor(toast) { this.model = toast; this.seq = 0; }

  push(kind, text, ttlMs = 4500) {
    const id = ++this.seq;
    this.model.setState({ items: [...this.model.state.items, { id, kind, text }] });
    setTimeout(() => this.model.setState({ items: this.model.state.items.filter((t) => t.id !== id) }), ttlMs);
  }

  ok(text) { this.push('ok', text); }
  error(text) { this.push('error', text, 7000); }
}
