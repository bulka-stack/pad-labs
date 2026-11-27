// Repository: доступ к данным backend (только REST-вызовы, без бизнес-логики и без знания о View).
// Контроллеры и сервисы работают с «репозиторием событий», а не с URL-адресами.
export class AuthRepository {
  constructor(http) { this.http = http; }
  register(data) { return this.http.post('/api/auth/register', data); }
  login(data) { return this.http.post('/api/auth/login', data); }
  me() { return this.http.get('/api/auth/me'); }
}

export class ProfileRepository {
  constructor(http) { this.http = http; }
  mine() { return this.http.get('/api/users/me'); }
  update(patch) { return this.http.patch('/api/users/me', patch); }
  list(query) { return this.http.get('/api/users', { query }); }
}

export class EventRepository {
  constructor(http) { this.http = http; }
  list(query) { return this.http.get('/api/events', { query }); }
  get(id) { return this.http.get(`/api/events/${encodeURIComponent(id)}`); }
  create(body) { return this.http.post('/api/events', body); }
  update(id, body) { return this.http.put(`/api/events/${encodeURIComponent(id)}`, body); }
  cancel(id) { return this.http.delete(`/api/events/${encodeURIComponent(id)}`); }
}

export class BookingRepository {
  constructor(http) { this.http = http; }
  create(body, idempotencyKey) { return this.http.post('/api/bookings', body, { headers: { 'Idempotency-Key': idempotencyKey } }); }
  list(query) { return this.http.get('/api/bookings', { query }); }
  get(id) { return this.http.get(`/api/bookings/${encodeURIComponent(id)}`); }
  details(id) { return this.http.get(`/api/bookings/${encodeURIComponent(id)}/details`); }
  cancel(id) { return this.http.post(`/api/bookings/${encodeURIComponent(id)}/cancel`); }
}

export class NotificationRepository {
  constructor(http) { this.http = http; }
  list(query) { return this.http.get('/api/notifications', { query }); }
  markRead(id) { return this.http.post(`/api/notifications/${encodeURIComponent(id)}/read`); }
}

export class SystemRepository {
  constructor(http) { this.http = http; }
  status() { return this.http.get('/api/status'); }
  overview() { return this.http.get('/api/me/overview'); }
}
