const notices = '/vencimientos/notificaciones';

self.addEventListener('push', event => {
  const {title, body} = event.data.json();
  event.waitUntil(self.registration.showNotification(title, {
    body, tag: 'vencimientos', icon: '/assets/pwa/arca-dys-192.png',
    badge: '/assets/pwa/arca-dys-180.png'
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  event.waitUntil(self.clients.matchAll({type: 'window', includeUncontrolled: true}).then(windows => {
    const current = windows.find(client => new URL(client.url).pathname === notices);
    return current ? current.focus().then(() => current.navigate(notices)) : self.clients.openWindow(notices);
  }));
});
