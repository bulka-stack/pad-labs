import { html } from './html.js';
import { dateTime, money, toLocalInput, BOOKING_STATUS } from '../services/format.js';

const eventForm = (e) => html`
  <form class="form card" data-submit="save-event" data-testid="event-form">
    <h3>${e.id ? 'Изменить мероприятие' : 'Новое мероприятие'}</h3>
    ${e.error ? html`<p class="alert alert-error" role="alert" data-testid="form-error">${e.error}</p>` : ''}
    <input type="hidden" name="id" value="${e.id || ''}">
    <label>Название<input name="title" value="${e.title || ''}" required></label>
    <label>Описание<textarea name="description" rows="3">${e.description || ''}</textarea></label>
    <label>Место<input name="venue" value="${e.venue || ''}" required></label>
    <div class="row">
      <label>Начало<input type="datetime-local" name="starts_at" value="${e.starts_at ? toLocalInput(e.starts_at) : ''}" required></label>
      <label>Цена<input name="price" inputmode="decimal" value="${e.price_cents !== undefined ? (e.price_cents / 100).toFixed(2) : ''}" required></label>
      <label>Валюта<input name="currency" value="${e.currency || 'USD'}" maxlength="3" required></label>
      <label>Мест<input type="number" name="capacity" min="1" value="${e.capacity || ''}" required></label>
    </div>
    <div class="actions"><button class="btn btn-primary">${e.id ? 'Сохранить' : 'Создать'}</button>
      <button type="button" class="btn btn-ghost" data-action="cancel-edit">Отмена</button></div>
  </form>`;

const eventsTab = ({ events, editing, confirmId }) => html`
  <div class="page-head"><h2>Мероприятия</h2><button class="btn btn-primary" data-action="new-event">+ Создать</button></div>
  ${editing ? eventForm(editing) : ''}
  <div class="table-wrap"><table class="table" data-testid="admin-events"><thead><tr><th>Название</th><th>Дата</th><th>Цена</th><th>Мест</th><th>Статус</th><th></th></tr></thead><tbody>
    ${events.map((e) => html`<tr><td>${e.title}</td><td>${dateTime(e.starts_at)}</td><td>${money(e.price_cents, e.currency)}</td>
      <td>${e.available}/${e.capacity}</td><td><span class="status status-${e.status === 'published' ? 'confirmed' : 'cancelled'}">${e.status === 'published' ? 'Опубликовано' : 'Отменено'}</span></td>
      <td class="actions"><button class="btn btn-ghost" data-action="edit-event" data-id="${e.id}">Изменить</button>
        ${e.status === 'published' ? html`<button class="btn btn-danger" data-action="cancel-event" data-id="${e.id}">${confirmId === e.id ? 'Точно отменить?' : 'Отменить'}</button>` : ''}</td></tr>`)}
  </tbody></table></div>`;

const bookingsTab = ({ bookings }) => html`
  <h2>Все брони</h2>
  <div class="table-wrap"><table class="table"><thead><tr><th>Мероприятие</th><th>Пользователь</th><th>Билетов</th><th>Сумма</th><th>Статус</th><th>Создана</th></tr></thead><tbody>
    ${bookings.map((b) => html`<tr><td>${b.event_title}</td><td><code>${b.user_id.slice(0, 8)}</code></td><td>${b.quantity}</td><td>${money(b.amount_cents, b.currency)}</td>
      <td><span class="status status-${b.status}">${BOOKING_STATUS[b.status]}</span></td><td>${dateTime(b.created_at)}</td></tr>`)}
  </tbody></table></div>`;

const usersTab = ({ users }) => html`
  <h2>Пользователи</h2>
  <div class="table-wrap"><table class="table"><thead><tr><th>Имя</th><th>E-mail</th><th>Телефон</th><th>Роль</th><th>Регистрация</th></tr></thead><tbody>
    ${users.map((u) => html`<tr><td>${u.full_name}</td><td>${u.email}</td><td>${u.phone || '—'}</td><td>${u.role}</td><td>${dateTime(u.created_at)}</td></tr>`)}
  </tbody></table></div>`;

const statusTab = ({ status }) => html`
  <div class="page-head"><h2>Состояние сервисов</h2><button class="btn btn-ghost" data-action="refresh-status">Обновить</button></div>
  ${status ? html`
    <p>Система: <span class="status status-${status.status === 'ok' ? 'confirmed' : 'cancelled'}" data-testid="system-status">${status.status === 'ok' ? 'всё работает' : 'деградация'}</span></p>
    <div class="grid">${Object.entries(status.services).map(([name, s]) => html`
      <div class="card svc"><strong>${name}</strong><span class="status status-${s.status === 'ok' ? 'confirmed' : 'cancelled'}">${s.status}</span>
        <span class="muted small">${s.latency_ms ?? '—'} мс</span></div>`)}</div>` : html`<p class="muted">Загрузка…</p>`}`;

export const adminView = (state) => {
  const tabs = [['events', 'Мероприятия'], ['bookings', 'Брони'], ['users', 'Пользователи'], ['status', 'Сервисы']];
  return html`
    <section>
      <h1>Админ-панель</h1>
      <div class="tabs" role="tablist">${tabs.map(([k, l]) => html`<button class="tab ${state.tab === k ? 'active' : ''}" data-action="tab" data-tab="${k}" role="tab">${l}</button>`)}</div>
      ${state.error ? html`<p class="alert alert-error" role="alert">${state.error}</p>` : ''}
      ${state.tab === 'events' ? eventsTab(state) : state.tab === 'bookings' ? bookingsTab(state) : state.tab === 'users' ? usersTab(state) : statusTab(state)}
    </section>`;
};
