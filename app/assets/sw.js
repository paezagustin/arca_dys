const notices = '/vencimientos/notificaciones';

self.addEventListener('push', event => {
  const {title, body, batch} = event.data.json();
  const prices = /^[a-f0-9-]{36}$/.test(batch);
  event.waitUntil(self.registration.showNotification(title, {
    body, tag: prices ? 'precios-' + batch : 'vencimientos',
    data: prices ? '/listas-de-proveedores/' + batch + '/precios?estado=cambios' : notices,
    icon: '/assets/pwa/arca-dys-192.png',
    badge: '/assets/pwa/arca-dys-180.png'
  }));
});

self.addEventListener('notificationclick', event => {
  const destination = event.notification.data || notices;
  event.notification.close();
  event.waitUntil(self.clients.matchAll({type: 'window', includeUncontrolled: true}).then(windows => {
    const current = windows.find(client => client.url === new URL(destination, self.location.origin).href);
    return current ? current.focus().then(() => current.navigate(destination)) : self.clients.openWindow(destination);
  }));
});
