import { html } from './html.js';

export const navView = ({ user, unread, path }) => {
  const link = (href, label, extra = '') => html`<a href="#${href}" class="nav-link ${path === href || (href !== '/' && path.startsWith(href)) ? 'active' : ''}">${label}${extra}</a>`;
  return html`
    <a class="brand" href="#/"><span class="brand-mark">◆</span> EventHub</a>
    <nav class="nav" aria-label="Основная навигация">
      ${link('/', 'Мероприятия')}
      ${user ? link('/bookings', 'Мои брони') : ''}
      ${user ? link('/notifications', 'Уведомления', unread ? html` <span class="badge" data-testid="unread-badge">${unread}</span>` : '') : ''}
      ${user ? link('/profile', 'Профиль') : ''}
      ${user?.role === 'admin' ? link('/admin', 'Админ-панель') : ''}
    </nav>
    <div class="account">
      ${user
        ? html`<span class="who" title="${user.email}">${user.full_name}${user.role === 'admin' ? html` <span class="tag">admin</span>` : ''}</span>
               <button class="btn btn-ghost" data-action="logout">Выйти</button>`
        : html`<a class="btn" href="#/login">Войти</a>`}
    </div>`;
};

export const toastView = ({ items }) => html`${items.map((t) => html`<div class="toast toast-${t.kind}" role="status">${t.text}</div>`)}`;
