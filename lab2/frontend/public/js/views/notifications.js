import { html } from './html.js';
import { dateTime, NOTIFICATION_KIND } from '../services/format.js';

export const notificationsView = ({ items, total, loading, error }) => html`
  <section>
    <div class="page-head"><h1>Уведомления</h1></div>
    ${error ? html`<p class="alert alert-error" role="alert">${error}</p>` : ''}
    ${loading && !items.length ? html`<p class="muted">Загрузка…</p>` : ''}
    ${!loading && !items.length && !error ? html`<p class="empty">Уведомлений нет.</p>` : ''}
    <ul class="notes" data-testid="notifications">
      ${items.map((n) => html`
        <li class="note ${n.is_read ? 'read' : 'unread'}">
          <div class="note-head"><strong>${n.subject}</strong><span class="chip">${NOTIFICATION_KIND[n.kind] || n.kind}</span></div>
          <p>${n.body}</p>
          <div class="note-foot"><span class="muted small">${dateTime(n.created_at)} · канал: ${n.channel}${n.recipient ? ` · ${n.recipient}` : ''}</span>
            ${n.is_read ? '' : html`<button class="btn btn-ghost" data-action="read" data-id="${n.id}">Прочитано</button>`}</div>
        </li>`)}
    </ul>
    ${total > items.length ? html`<p class="muted">Показано ${items.length} из ${total}</p>` : ''}
  </section>`;
