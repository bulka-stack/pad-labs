import { html } from './html.js';

export const loginView = ({ mode, error, loading }) => html`
  <section class="card narrow">
    <div class="tabs" role="tablist">
      <button class="tab ${mode === 'login' ? 'active' : ''}" data-action="mode-login" role="tab">Вход</button>
      <button class="tab ${mode === 'register' ? 'active' : ''}" data-action="mode-register" role="tab">Регистрация</button>
    </div>
    ${error ? html`<p class="alert alert-error" role="alert" data-testid="form-error">${error}</p>` : ''}
    <form data-submit="${mode}" class="form" novalidate>
      ${mode === 'register' ? html`<label>Имя и фамилия<input name="full_name" autocomplete="name" required></label>` : ''}
      <label>E-mail<input name="email" type="email" autocomplete="email" required></label>
      <label>Пароль<input name="password" type="password" autocomplete="${mode === 'login' ? 'current-password' : 'new-password'}" required>
        ${mode === 'register' ? html`<small>Не короче 8 символов</small>` : ''}</label>
      <button class="btn btn-primary" ${loading ? 'disabled' : ''}>${loading ? 'Подождите…' : mode === 'login' ? 'Войти' : 'Создать аккаунт'}</button>
    </form>
    ${mode === 'login' ? html`<p class="muted small">Демо-администратор: <code>admin@eventhub.local</code> / <code>Admin123!</code></p>` : ''}
  </section>`;
