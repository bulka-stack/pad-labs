// DI-контейнер фронтенда: фабрики регистрируются по имени, зависимости получают контейнер и берут нужное через c.get('имя').
// Объекты создаются лениво и один раз (singleton). Вся сборка приложения — в main.js («composition root»).
export class Container {
  #factories = new Map();
  #instances = new Map();
  #resolving = new Set();

  register(name, factory) {
    this.#factories.set(name, factory);
    return this;
  }

  get(name) {
    if (this.#instances.has(name)) return this.#instances.get(name);
    const factory = this.#factories.get(name);
    if (!factory) throw new Error(`DI: зависимость «${name}» не зарегистрирована`);
    if (this.#resolving.has(name)) throw new Error(`DI: циклическая зависимость на «${name}»`);
    this.#resolving.add(name);
    try {
      const value = factory(this);
      this.#instances.set(name, value);
      return value;
    } finally {
      this.#resolving.delete(name);
    }
  }
}
