// A fake `navigator.serviceWorker`: just enough of the registration lifecycle to drive the updater.
export class Worker extends EventTarget {
  constructor(info, container) { super(); this.info = info; this.container = container; this.state = 'installing'; this.received = []; }
  postMessage(msg, ports = []) {
    this.received.push(msg.type);
    if (msg.type === 'about' && ports[0] && !this.mute) ports[0].postMessage(this.info);
    if (msg.type === 'skip-waiting') queueMicrotask(() => this.container.take(this));
  }
  become(state) { this.state = state; this.dispatchEvent(new Event('statechange')); }
}

export class Container extends EventTarget {
  constructor({ controller = null } = {}) { super(); this.controller = controller; this.reg = null; this.offline = false; this.next = null; }
  async register() {
    const c = this;
    this.reg = Object.assign(new EventTarget(), {
      waiting: null, installing: null, active: this.controller,
      async update() {
        if (c.offline) throw new TypeError('Failed to fetch');
        if (c.next) { const w = c.next; c.next = null; this.installing = w; this.dispatchEvent(new Event('updatefound')); queueMicrotask(() => { w.become('installed'); this.installing = null; this.waiting = w; }); }
      },
    });
    return this.reg;
  }
  take(worker) { this.controller = worker; this.reg.waiting = null; this.dispatchEvent(new Event('controllerchange')); }
}
