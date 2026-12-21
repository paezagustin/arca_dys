document.querySelectorAll('.site-menu').forEach(menu => {
  const current = menu.querySelector('[aria-current="page"]');
  if (current) menu.querySelector('[data-menu-label]').textContent = current.textContent.trim();
  const mobile = window.matchMedia('(max-width: 900px)');
  const toggle = document.querySelector('[data-sidebar-toggle]');
  const content = toggle && document.getElementById(toggle.getAttribute('aria-controls'));
  const preference = 'arca-dys.sidebar-collapsed';
  let collapsed = false;

  function updateSidebar() {
    const hide = collapsed && !mobile.matches;
    const label = hide ? 'Expandir menú lateral' : 'Contraer menú lateral';
    document.body.classList.toggle('sidebar-collapsed', hide);
    content.hidden = hide;
    toggle.setAttribute('aria-expanded', String(!hide));
    toggle.setAttribute('aria-label', label);
    toggle.title = label;
  }

  function restoreSidebar() {
    try { collapsed = localStorage.getItem(preference) === 'true'; } catch {}
    updateSidebar();
  }

  if (toggle) {
    restoreSidebar();
    toggle.hidden = false;
    toggle.addEventListener('click', () => {
      collapsed = !collapsed;
      try { localStorage.setItem(preference, String(collapsed)); } catch {}
      updateSidebar();
    });
    window.addEventListener('pageshow', event => {
      if (event.persisted) restoreSidebar();
    });
  }

  function adapt() {
    menu.open = !mobile.matches;
    if (toggle) updateSidebar();
  }
  mobile.addEventListener('change', adapt);
  adapt();
});

document.querySelectorAll('form[method="get"][data-auto-filter]').forEach(form => {
  const dates = [...form.querySelectorAll('input[type="date"]')];
  const [from, to] = dates;
  const calendar = [...form.querySelectorAll('[data-calendar-period]')];
  const allowOpenRange = form.dataset.autoFilter === 'open-range';
  const feedback = document.createElement('span');
  feedback.className = 'muted sr-only';
  feedback.setAttribute('role', 'status');
  form.querySelector('.actions').append(feedback);
  let timer, typingDate = false;

  function showRangeError(error) {
    feedback.classList.toggle('sr-only', !error);
    feedback.textContent = error;
  }

  function rangeError(requirePair) {
    if (!from || !to) return '';
    if (dates.some(field => field.validity.badInput || (field.value && field.value.length !== 10))) {
      return 'Revisá las fechas ingresadas.';
    }
    if (requirePair && Boolean(from.value) !== Boolean(to.value)) {
      return calendar.length ? 'Completá las dos fechas para aplicar el rango.'
        : 'Completá las dos fechas o pulsá Buscar para filtrar con una sola.';
    }
    return from.value && to.value && from.valueAsNumber > to.valueAsNumber
      ? 'La fecha desde no puede ser posterior a la fecha hasta.' : '';
  }

  function datesChanged() {
    return dates.some(field => field.value !== field.defaultValue);
  }

  function schedule(control) {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (calendar.includes(control) && calendar.every(field => field.validity.valid)) {
        dates.forEach(field => { field.value = ''; });
      }
      const requirePair = calendar.length > 0 || (!allowOpenRange && datesChanged());
      const error = rangeError(requirePair);
      showRangeError(error);
      if (!error && form.checkValidity()) form.requestSubmit();
    }, dates.includes(control) ? 300 : 0);
  }

  // Al escribir una fecha, esperar hasta que termine de editar el rango.
  form.addEventListener('input', event => {
    if (dates.includes(event.target)) clearTimeout(timer);
  });
  form.addEventListener('keydown', event => {
    if (dates.includes(event.target) && !event.altKey &&
        (event.key.length === 1 || ['Backspace', 'Delete', 'ArrowUp', 'ArrowDown'].includes(event.key))) {
      clearTimeout(timer);
      typingDate = true;
    }
  });
  form.addEventListener('focusout', event => {
    if (typingDate && dates.includes(event.target) && !dates.includes(event.relatedTarget)) {
      typingDate = false;
      if (datesChanged()) schedule(event.target);
    }
  });
  form.addEventListener('change', event => {
    const control = event.target;
    if (dates.includes(control) ? !typingDate : control.matches('select, [data-calendar-period]')) {
      schedule(control);
    }
  });
  form.addEventListener('submit', event => {
    clearTimeout(timer);
    const error = rangeError(calendar.length > 0);
    if (error) {
      event.preventDefault();
      showRangeError(error);
    }
  });
});

function updatePaymentSelection(control) {
  const form = control.closest('form');
  const choices = Array.from(form.querySelectorAll('input[name="payment_ids"]:not(:disabled)'));
  const counter = form.querySelector('[data-selected-count]');
  const count = choices.filter(input => input.checked).length;
  if (counter) counter.textContent = `${count} seleccionados`;
  control.checked = count > 0 && count === choices.length;
  control.indeterminate = count > 0 && count < choices.length;
}
document.querySelectorAll('[data-select-all]').forEach(updatePaymentSelection);
document.addEventListener('change', event => {
  const input = event.target;
  if (!input.matches('[data-select-all], input[name="payment_ids"]')) return;
  const form = input.form;
  const control = form?.querySelector('[data-select-all]');
  if (!control) return;
  if (input === control) {
    form.querySelectorAll('input[name="payment_ids"]:not(:disabled)').forEach(choice => {
      choice.checked = control.checked;
    });
  }
  updatePaymentSelection(control);
});

document.querySelectorAll('form[data-busy-label]').forEach(form => {
  form.addEventListener('submit', event => {
    form.setAttribute('aria-busy', 'true');
    const button = event.submitter;
    if (button) {
      button.textContent = form.dataset.busyLabel;
      setTimeout(() => { button.disabled = true; }, 0);
    }
  });
});

const helpDialog = document.querySelector('#help-dialog');
document.addEventListener('click', event => {
  const button = event.target.closest('[data-help], [data-help-next], [data-help-target]');
  if (!button) return;
  const content = helpDialog.querySelector('[data-help-content]');
  content.replaceChildren();
  const template = button.nextElementSibling?.tagName === 'TEMPLATE' ? button.nextElementSibling
    : document.getElementById(button.dataset.helpTarget);
  if (template) content.append(template.content.cloneNode(true));
  else content.textContent = button.dataset.help;
  helpDialog.showModal();
});
document.querySelector('[data-close-help]')?.addEventListener('click', () => helpDialog.close());

const confirmDialog = document.querySelector('#confirm-dialog');
let pendingDelete;
document.addEventListener('click', event => {
  event.target.closest('[data-confirm-trigger]')?.form?.requestSubmit();
});
document.addEventListener('submit', event => {
  const form = event.target;
  if (!form.matches('form[data-confirm]') || form.dataset.confirmed === 'yes') return;
  event.preventDefault();
  pendingDelete = form;
  confirmDialog.querySelector('[data-confirm-content]').textContent = form.dataset.confirm;
  confirmDialog.showModal();
});
document.querySelector('[data-confirm-cancel]')?.addEventListener('click', () => confirmDialog.close());
document.querySelector('[data-confirm-accept]')?.addEventListener('click', () => {
  const form = pendingDelete;
  confirmDialog.close();
  if (!form?.isConnected) return;
  form.dataset.confirmed = 'yes';
  form.requestSubmit();
  delete form.dataset.confirmed;
});

document.querySelectorAll('[data-supplier-picker]').forEach(picker => {
  const input = picker.querySelector('[role=combobox]');
  const id = picker.querySelector('[name=supplier_id]');
  const options = picker.querySelector('[role=listbox]');
  const status = picker.querySelector('[data-supplier-status]');
  let timer, controller, active = -1, version = 0;
  function close() {
    ++version; clearTimeout(timer); controller?.abort();
    options.hidden = true; input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant'); active = -1;
  }
  function choose(item) {
    input.value = item.name;
    id.value = item.id;
    id.dispatchEvent(new Event('change'));
    input.setCustomValidity('');
    close();
    input.focus();
  }
  function highlight(index) {
    const items = [...options.children].filter(item => item.getAttribute('role') === 'option');
    active = Math.max(0, Math.min(index, items.length - 1));
    items.forEach((item, n) => item.setAttribute('aria-selected', String(n === active)));
    if (items[active]) { input.setAttribute('aria-activedescendant', items[active].id); items[active].scrollIntoView({block: 'nearest'}); }
  }
  async function search() {
    const current = ++version;
    controller?.abort(); controller = new AbortController();
    try {
      const response = await fetch('/business/suppliers/search?q=' + encodeURIComponent(input.value), {signal: controller.signal});
      if (!response.ok) throw new Error('search');
      const rows = await response.json();
      if (current !== version) return;
      options.replaceChildren(); active = -1;
      if (!input.required) {
        const empty = document.createElement('li'); empty.textContent = 'Sin proveedor'; empty.role = 'option'; empty.id = 'supplier-empty';
        empty.addEventListener('mousedown', event => event.preventDefault());
        empty.addEventListener('click', () => choose({id: '', name: ''})); options.append(empty);
      }
      rows.forEach(row => {
        const item = document.createElement('li'); item.textContent = row.name; item.role = 'option'; item.id = 'supplier-' + row.id;
        item.addEventListener('mousedown', event => event.preventDefault()); item.addEventListener('click', () => choose(row)); options.append(item);
      });
      if (input.required && !rows.length) {
        const message = document.createElement('li'); message.textContent = 'No se encontraron proveedores'; options.append(message);
      }
      status.textContent = rows.length === 1 ? '1 proveedor encontrado' : rows.length ? `${rows.length} proveedores encontrados` : 'No se encontraron proveedores';
      options.hidden = false; input.setAttribute('aria-expanded', 'true');
    } catch (error) { if (error.name !== 'AbortError') { status.textContent = 'No se pudo buscar. Intentá otra vez.'; close(); } }
  }
  input.addEventListener('input', () => {
    close(); id.value = '';
    const message = input.required ? 'Elegí un proveedor de la lista.' : 'Elegí un proveedor de la lista o dejá el campo vacío.';
    input.setCustomValidity(input.value.trim() ? message : '');
    timer = setTimeout(search, 180);
  });
  input.addEventListener('focus', search);
  input.addEventListener('keydown', event => {
    if (event.key === 'Escape') close();
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') { event.preventDefault(); if (options.hidden) search(); else highlight(active + (event.key === 'ArrowDown' ? 1 : -1)); }
    if (event.key === 'Enter' && !options.hidden) { event.preventDefault(); if (active >= 0) options.children[active]?.click(); }
  });
  input.addEventListener('blur', close);
});

document.querySelectorAll('[data-daily-sale]').forEach(form => {
  const cash = form.querySelector('[name=cash_amount]');
  const mp = form.querySelector('[name=mp_amount]');
  const credit = form.querySelector('[name=credit_amount]');
  const date = form.querySelector('[name=entry_date]');
  const total = form.querySelector('[data-sale-total]');
  const status = form.querySelector('[data-mp-status]');
  let version = 0, controller;
  const format = new Intl.NumberFormat('es-AR', {
    style: 'currency', currency: 'ARS', minimumFractionDigits: 0, maximumFractionDigits: 0
  });
  function pesos(input, digits = input.value) {
    if (!input.value) return 0n;
    return digits !== null && /^\d+$/.test(digits) ? BigInt(digits) : null;
  }
  function update() {
    if (!cash.value && !mp.value && !credit.value) { total.value = ''; return; }
    const amounts = [pesos(cash, CreditMoney.parse(cash.value)), pesos(mp), pesos(credit)];
    total.value = amounts.includes(null) ? '' : format.format(amounts.reduce((sum, amount) => sum + amount, 0n));
  }
  // Caja Mostral (MOST-37): el efectivo sugerido sigue a la fecha mientras no se escriba a mano.
  const mostral = form.parentElement.querySelector('[data-mostral-day]');
  let cashTouched = form.hasAttribute('data-editing'), creditTouched = cashTouched;
  function showMostral(day, creditLines) {
    if (!mostral) return;
    const peso = value => format.format(BigInt(value || '0'));
    const lines = [];
    if (day.closed_shifts) {
      const shifts = day.closed_shifts + (day.closed_shifts === 1 ? ' turno cerrado' : ' turnos cerrados');
      let first = 'efectivo vendido ' + peso(day.net_cash) + ' (' + shifts +
        ': ventas en efectivo ' + peso(day.cash_sales) +
        (BigInt(day.cash_refunds) ? ' menos devoluciones en efectivo ' + peso(day.cash_refunds) : '') + ').';
      if (!day.cash) first += ' Las devoluciones en efectivo superan lo vendido: cargá el efectivo a mano.';
      lines.push(['Caja Mostral:', first]);
      if (day.electronic_detail) lines.push(['Mostral registró en electrónico:', day.electronic_detail]);
      lines.push([null, 'Efectivo contado ' + peso(day.counted_cash) + ': solo como control del arqueo.']);
    } else {
      lines.push(['Caja Mostral:', 'no hay turnos cerrados con esta fecha. Cargá el efectivo a mano.']);
    }
    if (day.open_shifts) lines.push([null, day.open_shifts + (day.open_shifts === 1 ? ' turno abierto' : ' turnos abiertos') +
      ' con esta fecha: se suman al cerrarse.']);
    lines.push(...creditLines.map(text => [null, text]));
    mostral.replaceChildren(...lines.map(([label, text]) => {
      const p = document.createElement('p');
      if (label) { const strong = document.createElement('strong'); strong.textContent = label; p.append(strong, ' '); }
      p.append(text);
      return p;
    }));
  }
  // Primero se agrupan los miles; al pegar, el componente avisa con change.
  CreditMoney.attach(cash);
  ['input', 'change'].forEach(name => cash.addEventListener(name, () => { cashTouched = true; update(); }));
  credit.addEventListener('input', () => { creditTouched = true; update(); });
  mp.addEventListener('input', () => { ++version; controller?.abort(); status.textContent = ''; update(); });
  date.addEventListener('change', async () => {
    const current = ++version;
    controller?.abort(); controller = new AbortController();
    if (!date.value || !date.validity.valid) return;
    status.textContent = ''; status.classList.add('sr-only'); status.setAttribute('role', 'status');
    try {
      const response = await fetch('/business/sales/suggestion?date=' + encodeURIComponent(date.value), {signal: controller.signal});
      if (!response.ok) throw new Error('total');
      const data = await response.json();
      if (current !== version) return;
      mp.value = data.total;
      if (!cashTouched) cash.value = CreditMoney.format(data.mostral.cash);
      if (!creditTouched) credit.value = data.credit;
      showMostral(data.mostral, data.credit_lines);
      status.textContent = 'Montos de Mercado Pago y Caja Mostral actualizados para la fecha elegida.'; update();
    } catch (error) {
      if (current === version && error.name !== 'AbortError') {
        status.classList.remove('sr-only'); status.setAttribute('role', 'alert');
        status.textContent = 'No se pudo consultar Mercado Pago. Ingresá el monto manualmente.';
      }
    }
  });
  const savedTotal = total.value;
  update();
  if (!cash.value && !mp.value && !credit.value && savedTotal) total.value = savedTotal;
});
