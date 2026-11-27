import { html } from './html.js';
import { dateTime, money, BOOKING_STATUS, CANCEL_REASON, PAYMENT_STATUS, FAILURE_REASON } from '../services/format.js';

const detailsBlock = (d) => {
  if (!d) return html`<p class="muted">Загрузка деталей…</p>`;
  const p = d.payment;
  return html`
    <div class="details" data-testid="booking-details">
      <div><h4>Мероприятие</h4>${d.event ? html`<p>${d.event.title}<br><span class="muted">${dateTime(d.event.starts_at)} · ${d.event.venue}</span></p>` : html`<p class="muted">сервис недоступен</p>`}</div>
      <div><h4>Платёж</h4>${p ? html`<p>${PAYMENT_STATUS[p.status] || p.status} · ${money(p.amount_cents, p.currency)}${p.failure_reason ? html`<br><span class="muted">${FAILURE_REASON[p.failure_reason] || p.failure_reason}</span>` : ''}</p>` : html`<p class="muted">${d.degraded.includes('payment-service') ? 'сервис недоступен' : 'ещё не создан'}</p>`}</div>
      <div><h4>Номер брони</h4><p><code>${d.booking.id}</code></p></div>
    </div>
    ${d.degraded.length ? html`<p class="alert alert-info">Часть данных временно недоступна: ${d.degraded.join(', ')}</p>` : ''}`;
};

export const bookingsView = ({ items, total, loading, error, details, openId, confirmId }) => html`
  <section>
    <div class="page-head"><h1>Мои брони</h1><p class="muted">История операций</p></div>
    ${error ? html`<p class="alert alert-error" role="alert">${error}</p>` : ''}
    ${loading && !items.length ? html`<p class="muted">Загрузка…</p>` : ''}
    ${!loading && !items.length && !error ? html`<p class="empty">Броней пока нет. <a href="#/">Выбрать мероприятие</a></p>` : ''}
    <div class="table-wrap"><table class="table" data-testid="bookings-table">
      ${items.length ? html`<thead><tr><th>Мероприятие</th><th>Билетов</th><th>Сумма</th><th>Статус</th><th>Создана</th><th></th></tr></thead>` : ''}
      <tbody>
      ${items.map((b) => html`
        <tr data-booking="${b.id}">
          <td>${b.event_title}</td><td>${b.quantity}</td><td>${money(b.amount_cents, b.currency)}</td>
          <td><span class="status status-${b.status}">${BOOKING_STATUS[b.status]}</span>${b.cancel_reason ? html`<br><small class="muted">${CANCEL_REASON[b.cancel_reason] || b.cancel_reason}</small>` : ''}</td>
          <td>${dateTime(b.created_at)}</td>
          <td class="actions">
            <button class="btn btn-ghost" data-action="toggle-details" data-id="${b.id}">${openId === b.id ? 'Скрыть' : 'Подробнее'}</button>
            ${b.status !== 'cancelled' ? html`<button class="btn btn-danger" data-action="cancel" data-id="${b.id}">${confirmId === b.id ? 'Точно отменить?' : 'Отменить'}</button>` : ''}
          </td>
        </tr>
        ${openId === b.id ? html`<tr class="details-row"><td colspan="6">${detailsBlock(details[b.id])}</td></tr>` : ''}`)}
      </tbody>
    </table></div>
    ${total > items.length ? html`<p class="muted">Показано ${items.length} из ${total}</p>` : ''}
  </section>`;
