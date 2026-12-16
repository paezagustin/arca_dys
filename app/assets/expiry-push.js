(() => {
  'use strict';
  const card = document.querySelector('#push');
  const status = card.querySelector('#push-status');
  const activate = card.querySelector('#activate');
  const enabled = card.querySelector('#enabled');
  const days = card.querySelector('#push-days');
  const devices = [...card.querySelectorAll('.push-device')];
  const url = '/vencimientos/notificaciones/dispositivos';
  const blocked = 'Habilitá las notificaciones de este sitio en los ajustes del navegador.';
  const ua = navigator.userAgent;
  const ios = /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1);
  let registration, subscription, current;

  function label() {
    const browser = /Edg/.test(ua) ? 'Edge' : /Firefox|FxiOS/.test(ua) ? 'Firefox' :
      /Chrome|CriOS/.test(ua) ? 'Chrome' : /Safari/.test(ua) ? 'Safari' : 'Navegador';
    const os = ios ? 'iOS' : /Android|Windows|Mac|Linux/.exec(ua)?.[0] || 'este dispositivo';
    return browser + ' en ' + os;
  }

  class DeviceError extends Error {}

  async function post(path, values = {}) {
    const response = await fetch(url + path, {
      method: 'POST', headers: {'X-CSRF-Token': card.dataset.csrf},
      body: new URLSearchParams(values), redirect: 'error'
    });
    const data = await response.json();
    if (!response.ok) throw new DeviceError(data.detail);
    return data;
  }

  async function run(operation) {
    const controls = card.querySelectorAll('button, select');
    controls.forEach(control => control.disabled = true);
    try {
      await operation();
    } catch (error) {
      if (window.Notification?.permission === 'denied') {
        activate.hidden = true;
        status.textContent = blocked;
      } else {
        status.textContent = error instanceof DeviceError
          ? error.message : 'No pudimos completar la operación. Volvé a intentar.';
      }
      if (current) days.value = current.days;
    } finally {
      controls.forEach(control => control.disabled = false);
    }
  }

  function render(device) {
    current = device;
    enabled.hidden = !current;
    activate.hidden = !!current;
    devices.forEach(row => row.hidden = row.dataset.id === String(current?.id));
    if (current) days.value = current.days;
    status.textContent = current ? 'Avisos activados en este dispositivo.' : '';
  }

  devices.forEach(row => {
    row.querySelector('form').onsubmit = event => {
      event.preventDefault();
      run(async () => {
        await post('/' + row.dataset.id + '/quitar');
        row.remove();
      });
    };
  });

  activate.onclick = () => run(async () => {
    const permission = await Notification.requestPermission();
    if (permission !== 'granted') {
      activate.hidden = permission === 'denied';
      status.textContent = activate.hidden ? blocked : 'Para activar los avisos, aceptá el permiso.';
      return;
    }
    const raw = atob(card.dataset.key.replace(/-/g, '+').replace(/_/g, '/') + '=');
    const key = Uint8Array.from(raw, char => char.charCodeAt(0));
    const previous = subscription?.options.applicationServerKey;
    if (previous && new Uint8Array(previous).some((byte, i) => byte !== key[i])) {
      await subscription.unsubscribe();
    }
    subscription = await registration.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: key});
    const {endpoint, keys} = subscription.toJSON();
    render(await post('', {endpoint, ...keys, label: label()}));
  });

  days.onchange = () => run(async () => {
    await post('/' + current.id + '/dias', {days: days.value});
    current.days = days.value;
    status.textContent = 'Plazo guardado.';
  });
  card.querySelector('#try-push').onclick = () => run(async () => {
    await post('/' + current.id + '/probar');
    status.textContent = 'Prueba enviada.';
  });
  card.querySelector('#deactivate').onclick = () => run(async () => {
    await post('/' + current.id + '/quitar');
    devices.find(row => row.dataset.id === String(current.id))?.remove();
    render(null);
    await subscription.unsubscribe();
    status.textContent = 'Avisos desactivados en este dispositivo.';
  });

  run(async () => {
    if (ios && !navigator.standalone && !matchMedia('(display-mode: standalone)').matches) {
      status.textContent = 'En iPhone: tocá Compartir → Agregar a inicio, abrí ARCA DYS desde ese icono y activá los avisos.';
    } else if (!window.isSecureContext || !navigator.serviceWorker || !window.PushManager || !window.Notification) {
      status.textContent = 'Este navegador no admite avisos al celular. Usá un navegador compatible con HTTPS.';
    } else if (Notification.permission === 'denied') {
      status.textContent = blocked;
    } else {
      await navigator.serviceWorker.register('/sw.js', {scope: '/'});
      registration = await navigator.serviceWorker.ready;
      subscription = await registration.pushManager.getSubscription();
      if (!subscription) return render(null);
      const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(subscription.endpoint));
      const hash = [...new Uint8Array(digest)].map(byte => byte.toString(16).padStart(2, '0')).join('');
      render(devices.find(row => row.dataset.hash === hash)?.dataset);
    }
  });
})();
