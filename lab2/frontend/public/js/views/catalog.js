import { html } from './html.js';
import { dateTime, money, PAYMENT_METHODS, BOOKING_STATUS, CANCEL_REASON } from '../services/format.js';

export const catalogView = ({ items, total, q, onlyAvailable, loading, error }) => html`
  <section>
    <div class="page-head">
      <h1>Мероприятия</h1>
      <form class="toolbar" data-submit="search" role="search">
        <input type="search" name="q" value="${q}" placeholder="Поиск по названию или месту" data-input="search" data-keep="q" aria-label="Поиск">
        <label class="check"><input type="checkbox" name="onlyAvailable" data-change="toggle-available" ${onlyAvailable ? 'checked' : ''}> только со свободными местами</label>
      </form>
    </div>
    ${error ? html`<p class="alert alert-error" role="alert">${error}</p>` : ''}
    ${loading && !items.length ? html`<p class="muted">Загрузка…</p>` : ''}
    ${!loading && !items.length && !error ? html`<p class="empty">Ничего не найдено. Попробуйте изменить запрос.</p>` : ''}
    <div class="grid" data-testid="event-list">
      ${items.map((e) => html`
        <article class="card event">
          <h3><a href="#/event/${e.id}">${e.title}</a></h3>
          <p class="muted">${dateTime(e.starts_at)} · ${e.venue}</p>
          <p class="clamp">${e.description}</p>
          <div class="event-foot">
            <strong>${money(e.price_cents, e.currency)}</strong>
            ${e.available > 0 ? html`<span class="chip ok">${e.available} мест</span>` : html`<span class="chip bad">Мест нет</span>`}
          </div>
        </article>`)}
    </div>
    ${total > items.length ? html`<p class="muted">Показано ${items.length} из ${total}</p>` : ''}
  </section>`;

const bookingResult = (b) => b && html`
  <div class="alert ${b.status === 'confirmed' ? 'alert-ok' : b.status === 'cancelled' ? 'alert-error' : 'alert-info'}" role="status" data-testid="booking-result" data-status="${b.status}">
    <strong>${BOOKING_STATUS[b.status]}</strong>
    ${b.status === 'pending' ? html` — оплата обрабатывается (сервисы общаются через брокер сообщений)…` : ''}
    ${b.status === 'confirmed' ? html` — оплата получена, билетов: ${b.quantity}. <a href="#/bookings">Мои брони</a>` : ''}
    ${b.status === 'cancelled' ? html` — ${CANCEL_REASON[b.cancel_reason] || b.cancel_reason}. Места возвращены.` : ''}
  </div>`;

export const eventView = ({ event, loading, error, booking, bookingError, submitting }, ctx) => {
  if (loading) return html`<p class="muted">Загрузка…</p>`;
  if (error) return html`<p class="alert alert-error" role="alert">${error}</p><p><a href="#/">← К списку</a></p>`;
  const canBook = event.status === 'published' && event.available > 0;
  return html`
    <p><a href="#/">← К списку</a></p>
    <section class="card detail">
      <h1>${event.title}</h1>
      <p class="muted">${dateTime(event.starts_at)} · ${event.venue}</p>
      <p>${event.description}</p>
      <p><strong class="price">${money(event.price_cents, event.currency)}</strong> за билет · свободно ${event.available} из ${event.capacity}</p>
      ${event.status === 'cancelled' ? html`<p class="alert alert-error">Мероприятие отменено</p>` : ''}
      ${bookingResult(booking)}
      ${canBook ? html`
        <form class="form inline-form" data-submit="book">
          ${bookingError ? html`<p class="alert alert-error" role="alert" data-testid="form-error">${bookingError}</p>` : ''}
          <label>Количество
            <input type="number" name="quantity" min="1" max="${Math.min(10, event.available)}" value="1" required></label>
          <label>Способ оплаты
            <select name="paymentToken">${PAYMENT_METHODS.map(([v, l]) => html`<option value="${v}">${l}</option>`)}</select></label>
          <button class="btn btn-primary" ${submitting ? 'disabled' : ''}>${ctx.isLoggedIn() ? (submitting ? 'Оформляем…' : 'Забронировать') : 'Войдите, чтобы забронировать'}</button>
        </form>` : html`<p class="muted">Бронирование недоступно.</p>`}
    </section>`;
};
