// Composition root: единственное место, где создаются объекты и связываются слои (DI).
//   View ← Controller → Service → Repository → HttpClient → API gateway
//                 ↘ Model (Observable) ↗
import { Container } from './core/di.js';
import { HttpClient } from './core/http.js';
import { Router } from './core/router.js';
import { createModels } from './models/models.js';
import { AuthRepository, BookingRepository, EventRepository, NotificationRepository, ProfileRepository, SystemRepository } from './repositories/repositories.js';
import { BookingService, NotificationService, SessionService, ToastService } from './services/services.js';
import { AdminController, AuthController, BookingsController, CatalogController, EventController, NotificationsController, ProfileController } from './controllers/controllers.js';
import { AppController } from './controllers/app.js';

const c = new Container();
const models = createModels();
for (const [name, m] of Object.entries(models)) c.register(name, () => m);

c.register('config', () => window.APP_CONFIG || { API_URL: 'http://localhost:8000' });
c.register('router', () => new Router()
  .add('/', 'catalogController')
  .add('/event/:id', 'eventController')
  .add('/login', 'authController')
  .add('/bookings', 'bookingsController', { auth: true })
  .add('/notifications', 'notificationsController', { auth: true })
  .add('/profile', 'profileController', { auth: true })
  .add('/admin', 'adminController', { auth: true, role: 'admin' }));

// инфраструктура
c.register('http', (x) => new HttpClient({
  baseUrl: x.get('config').API_URL,
  getToken: () => x.get('session').state.token,
  onUnauthorized: () => { x.get('sessionService').logout(); x.get('toastService').error('Сессия истекла — войдите снова'); },
}));

// репозитории
c.register('authRepo', (x) => new AuthRepository(x.get('http')));
c.register('profileRepo', (x) => new ProfileRepository(x.get('http')));
c.register('eventRepo', (x) => new EventRepository(x.get('http')));
c.register('bookingRepo', (x) => new BookingRepository(x.get('http')));
c.register('notificationRepo', (x) => new NotificationRepository(x.get('http')));
c.register('systemRepo', (x) => new SystemRepository(x.get('http')));

// сервисы
c.register('sessionService', (x) => new SessionService(x.get('authRepo'), x.get('session')));
c.register('bookingService', (x) => new BookingService(x.get('bookingRepo')));
c.register('notificationService', (x) => new NotificationService(x.get('notificationRepo'), x.get('notifications'), x.get('session')));
c.register('toastService', (x) => new ToastService(x.get('toast')));

// контроллеры (View подключены внутри них)
const deps = (x) => new Proxy({}, { get: (_, k) => x.get(k) });      // удобный доступ: ({ catalog, eventRepo }) = deps(x)
c.register('authController', (x) => new AuthController(deps(x)));
c.register('catalogController', (x) => new CatalogController(deps(x)));
c.register('eventController', (x) => new EventController(deps(x)));
c.register('bookingsController', (x) => new BookingsController(deps(x)));
c.register('notificationsController', (x) => new NotificationsController(deps(x)));
c.register('profileController', (x) => new ProfileController(deps(x)));
c.register('adminController', (x) => new AdminController(deps(x)));

new AppController(c).start();
window.__app = c;                    // для отладки в консоли браузера
