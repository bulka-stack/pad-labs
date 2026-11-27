import { html } from './html.js';
import { dateTime } from '../services/format.js';

export const profileView = ({ profile, loading, error, saving, saved }) => html`
  <section class="card narrow">
    <h1>Профиль</h1>
    ${error ? html`<p class="alert alert-error" role="alert" data-testid="form-error">${error}</p>` : ''}
    ${saved ? html`<p class="alert alert-ok" role="status">Сохранено</p>` : ''}
    ${loading ? html`<p class="muted">Загрузка…</p>` : ''}
    ${profile ? html`
      <form class="form" data-submit="save">
        <label>E-mail<input value="${profile.email}" disabled></label>
        <label>Имя и фамилия<input name="full_name" value="${profile.full_name}" required></label>
        <label>Телефон<input name="phone" value="${profile.phone || ''}" placeholder="+37369123456"></label>
        <p class="muted small">Профиль создан ${dateTime(profile.created_at)} · роль: ${profile.role}</p>
        <button class="btn btn-primary" ${saving ? 'disabled' : ''}>${saving ? 'Сохраняем…' : 'Сохранить'}</button>
      </form>` : ''}
  </section>`;
