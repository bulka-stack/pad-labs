// AppController: каркас приложения — шапка, уведомления-тосты, маршрутизация и защита страниц (кто может что открывать).
import { navView, toastView } from '../views/layout.js';

export class AppController {
  constructor(c) {
    this.c = c;
    this.session = c.get('session');
    this.notifications = c.get('notifications');
    this.toast = c.get('toast');
    this.router = c.get('router');
    this.notificationService = c.get('notificationService');
    this.sessionService = c.get('sessionService');
    this.current = null;
    this.path = '/';
  }

  start() {
    const top = document.getElementById('topbar');
    const toasts = document.getElementById('toasts');
    const renderNav = () => { top.innerHTML = navView({ user: this.session.state.user, unread: this.notifications.state.unread, path: this.path }); };
    top.onclick = (e) => { if (e.target.closest('[data-action=logout]')) { this.sessionService.logout(); this.router.navigate('/'); } };
    this.renderNav = renderNav;

    this.session.subscribe(() => {
      renderNav();
      if (this.session.state.token) this.notificationService.start(); else { this.notificationService.stop(); this.notifications.setState({ unread: 0 }); }
      this.#guardCurrent();
    });
    this.notifications.subscribe(renderNav);
    this.toast.subscribe((s) => { toasts.innerHTML = toastView(s); });

    if (this.session.state.token) this.notificationService.start();
    renderNav();
    this.router.start((path) => this.navigate(path));
  }

  allowed(meta) {
    const user = this.session.state.user;
    if (meta.auth && !this.session.state.token) return false;
    if (meta.role && user?.role !== meta.role) return false;
    return true;
  }

  #guardCurrent() {
    const m = this.router.match(this.path);
    if (m && !this.allowed(m.meta)) this.router.navigate('/login');
  }

  async navigate(path) {
    const m = this.router.match(path);
    this.current?.leave();
    this.current = null;
    this.path = path;
    this.renderNav();
    const view = document.getElementById('view');
    if (!m) { view.innerHTML = '<section class="card narrow"><h1>Страница не найдена</h1><p><a href="#/">На главную</a></p></section>'; return; }
    if (!this.allowed(m.meta)) {
      if (!this.session.state.token) sessionStorage.setItem('returnTo', path);
      view.innerHTML = '';
      return this.router.navigate(this.session.state.token ? '/' : '/login');
    }
    this.current = this.c.get(m.controller);
    window.scrollTo(0, 0);
    await this.current.enter(view, m.params);
  }
}
