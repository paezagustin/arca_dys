(() => {
  const lines = [...document.querySelectorAll('[data-line]')];
  const input = document.querySelector('#expiry-search');
  if (!input) return;
  const normalize = text => text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
  function filter() {
    const terms = normalize(input.value).trim().split(/\s+/);
    let done = 0;
    for (const line of lines) {
      line.hidden = !terms.every(term => normalize(line.dataset.search).includes(term));
      if (line.hasAttribute('data-done')) done++;
    }
    const shown = lines.filter(line => !line.hidden);
    if (shown.length === 1 && input.value) shown[0].open = true;
    document.querySelector('#progress').textContent = shown.length
      ? done + ' de ' + lines.length + ' revisados' : 'No encontramos ese producto en el pedido.';
  }
  input.oninput = filter;
  filter();
  for (const line of lines) {
    const form = line.querySelector('form'), fields = form.querySelector('fieldset');
    const dates = line.querySelector('[data-dates]'), error = form.querySelector('[role=alert]');
    const save = form.querySelector('[value=date]');
    let confirm = '';
    function reset() {
      error.textContent = confirm = '';
      save.textContent = dates.childElementCount ? 'Agregar otra fecha' : 'Guardar fecha';
    }
    form.oninput = reset;
    form.onsubmit = async event => {
      event.preventDefault();
      if (fields.disabled) return;
      const data = new FormData(form);
      data.set('action', event.submitter?.value || 'date');
      if (confirm) data.set('confirm', confirm);
      fields.disabled = true;
      try {
        const response = await fetch(form.action, {method: 'POST', body: data, headers: {Accept: 'application/json'}});
        const result = await response.json();
        if (!response.ok) {
          error.textContent = result.detail;
          if (result.duplicates) {
            confirm = result.confirm;
            save.textContent = 'Guardar igual';
            error.textContent += ' ' + result.duplicates.map(d =>
              [d.expires_on.split('-').reverse().join('/'), d.lot].filter(Boolean).join(' · ')).join(', ');
          }
          return;
        }
        const row = result.item;
        if (!row.skip) {
          const entry = document.createElement('p');
          entry.textContent = [row.expires_on.split('-').reverse().join('/'), row.lot && 'Lote ' + row.lot,
            row.quantity && row.quantity.replace('.', ',') + ' ' + row.unit].filter(Boolean).join(' · ');
          dates.append(entry);
          line.querySelector('[data-skip]').hidden = true;
          document.dispatchEvent(new Event('expiries-changed'));
        }
        line.setAttribute('data-done', '');
        line.querySelector('.line-state').textContent = row.skip || 'Fechas: ' + dates.childElementCount;
        form.reset();
        form.elements.request_key.value = result.request_key;
        reset();
        filter();
        window.AppNotifications?.show(row.skip || 'Fecha guardada.');
      } catch {
        error.textContent = 'No pudimos confirmar el cambio. Volvé a intentar.';
      } finally {
        fields.disabled = false;
      }
    };
  }
})();
