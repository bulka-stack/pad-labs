// Model (клиентская): состояние экрана + уведомление подписчиков. Данные приходят из репозиториев, логика — в сервисах.
import { Observable } from '../core/observable.js';

const model = (initial) => { const m = new Observable(); m.state = initial; return m; };

export const createModels = () => ({
  session: model({ token: null, user: null }),
  toast: model({ items: [] }),
  authForm: model({ mode: 'login', error: null, loading: false }),
  catalog: model({ items: [], total: 0, q: '', onlyAvailable: false, loading: false, error: null }),
  eventPage: model({ event: null, loading: true, error: null, booking: null, bookingError: null, submitting: false }),
  bookings: model({ items: [], total: 0, loading: true, error: null, details: {}, openId: null, confirmId: null }),
  notifications: model({ items: [], total: 0, unread: 0, loading: true, error: null }),
  profile: model({ profile: null, loading: true, error: null, saving: false, saved: false }),
  admin: model({ tab: 'events', events: [], bookings: [], users: [], status: null, editing: null, confirmId: null, loading: false, error: null }),
});
