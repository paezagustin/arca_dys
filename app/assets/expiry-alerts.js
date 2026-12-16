(() => {
  'use strict';
  const counter = document.querySelector('[data-expiry-count]');
  if (!counter) return;
  const bell = document.querySelector('.expiry-bell');
  const badge = bell.querySelector('span');
  let revision = 0;

  function message(items) {
    if (items.length > 1) return items.length + ' nuevos avisos de vencimiento.';
    const {name, days, expires_on} = items[0];
    const when = days < 0 ? 'venció' : days === 0 ? 'vence hoy'
      : days === 1 ? 'vence mañana' : 'vence en ' + days + ' días';
    return name + ' ' + when + ' (' + expires_on.split('-').reverse().join('/') + ')';
  }

  function display(key, items) {
    let seen = [];
    try {
      const saved = JSON.parse(localStorage.getItem(key));
      if (Array.isArray(saved)) seen = saved;
    } catch { /* El navegador puede bloquear el almacenamiento. */ }
    const previous = new Set(seen);
    const current = items.map(item => item.id + ':' + item.expires_on + ':' + item.stage);
    const fresh = items.filter((item, index) => !previous.has(current[index]));
    if (fresh.length && window.location.pathname !== '/vencimientos/notificaciones') {
      const content = document.createElement('span');
      const link = document.createElement('a');
      link.href = '/vencimientos/notificaciones';
      link.textContent = 'Ver avisos';
      content.append(message(fresh) + ' ', link);
      window.AppNotifications.show(content, {warning: true, duration: 10000});
    }
    try {
      localStorage.setItem(key, JSON.stringify(current));
    } catch { /* El contador sigue disponible. */ }
  }

  async function refresh() {
    const id = ++revision;
    if (document.hidden) return;
    try {
      const response = await fetch('/vencimientos/avisos', {cache: 'no-store', redirect: 'error'});
      if (!response.ok) throw new Error();
      const {user, items} = await response.json();
      if (id !== revision) return;
      counter.hidden = !items.length;
      counter.textContent = items.length ? ' (' + items.length + ')' : '';
      badge.hidden = !items.length;
      badge.textContent = items.length > 99 ? '99+' : String(items.length);
      badge.classList.toggle('urgent', items.some(item => item.days <= 7));
      bell.setAttribute('aria-label', 'Avisos de vencimiento, ' + items.length + ' pendientes');
      const key = 'expiry-alerts:' + user;
      const show = () => { if (id === revision && !document.hidden) display(key, items); };
      if (navigator.locks) await navigator.locks.request(key, show);
      else show();
    } catch {
      if (id === revision) counter.hidden = true;
    }
  }

  document.addEventListener('expiries-changed', refresh);
  document.addEventListener('visibilitychange', refresh);
  window.addEventListener('pageshow', refresh);
})();
