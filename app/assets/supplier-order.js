(() => {
  const root = document.querySelector('#order');
  const upload = root.querySelector('form');
  const file = upload.elements.file;
  const number = upload.elements.number;
  file.addEventListener('change', async () => {
    const selected = file.files[0];
    number.replaceChildren();
    number.parentElement.hidden = true;
    number.required = false;
    upload.querySelector('[role=alert]').textContent = '';
    if (!selected) return;
    try {
      if (selected.size > 4194304) throw new Error();
      const orders = JSON.parse(await selected.text());
      if (file.files[0] !== selected) return;
      number.add(new Option('Elegir pedido', ''));
      for (const order of orders) {
        if (!order.numero || !Array.isArray(order.renglones)) continue;
        number.add(new Option(order.numero + ' · ' + (order.fecha || '') + ' · ' + order.renglones.length + ' filas', order.numero));
      }
      if (number.length < 2) throw new Error();
      number.parentElement.hidden = false;
      number.required = true;
    } catch {
      upload.querySelector('[role=alert]').textContent = 'Revisá el formato del JSON de pedidos y el máximo de 4 MB.';
    }
  });

  async function post(url, body) {
    const response = await fetch(url, {
      method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': upload.elements.csrf_token.value},
      body: JSON.stringify(body)
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || 'Revisá la selección.');
    return data;
  }

  async function send(id, result) {
    result.textContent = 'Enviando…';
    try {
      const data = await post(root.dataset.url + '/' + id);
      result.textContent = data.notice || ({
        created: 'Borrador creado', existing: 'Código existente', conflict: 'UUID en conflicto. Revisá el recibo.'
      })[data.state];
      if (data.product) {
        const link = document.createElement(root.dataset.admin ? 'a' : 'span');
        link.textContent = ' DYS ' + data.product;
        if (root.dataset.admin) {
          link.href = root.dataset.admin + data.product + '/change/';
          link.target = '_blank';
          link.rel = 'noopener';
        }
        result.append(link);
      }
      if (data.state !== 'pending') return;
    } catch {
      result.textContent = 'Sin confirmación. La intención está guardada.';
    }
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.dataset.retry = id;
    retry.textContent = 'Reintentar';
    result.append(retry);
  }

  root.addEventListener('click', event => {
    if (event.target.dataset.retry) send(event.target.dataset.retry, event.target.closest('[data-result]'));
  });
  const received = root.querySelector('#received');
  received?.addEventListener('submit', async event => {
    event.preventDefault();
    const button = received.querySelector('button');
    if (button.disabled) return;
    const lines = [...received.querySelectorAll('[data-code]')].map(row => {
      const line = {code: row.dataset.code};
      for (const input of row.querySelectorAll('[data-key]')) {
        line[input.dataset.key] = input.type === 'number' ? input.valueAsNumber : input.value.trim();
      }
      return line;
    });
    button.disabled = true;
    const alert = received.querySelector('[role=alert]');
    alert.textContent = '';
    try {
      const payload = {
        number: received.elements.number.value, order_date: received.elements.order_date.value, lines
      };
      let result = await post(received.action, payload);
      if (result.confirm) {
        if (!confirm('Hay propuestas sin aprobar. ¿Querés reemplazar todo el pedido y perderlas?')) {
          button.disabled = false;
          return;
        }
        result = await post(received.action, {...payload, replace_token: result.confirm});
        if (!result.url) throw new Error();
      }
      window.location.assign(result.url);
    } catch (error) {
      alert.textContent = 'No se pudo guardar. Revisá el pedido y volvé a intentar.';
      button.disabled = false;
    }
  });

  const form = root.querySelector('#drafts');
  if (!form) return;
  for (const factor of form.querySelectorAll('[data-kg]')) {
    const unit = factor.closest('tr').querySelector('[name=unit]');
    unit.addEventListener('change', () => {
      if (![factor.defaultValue, factor.dataset.kg].includes(factor.value)) return;
      factor.value = unit.value === 'kg' ? factor.dataset.kg : factor.defaultValue;
      factor.dispatchEvent(new Event('input'));
    });
  }
  const common = form.querySelector('#common');
  const selectedRows = () => [...form.querySelectorAll('[name=line]:checked:enabled')].map(input => input.closest('tr'));
  common.querySelector('button').addEventListener('click', () => {
    for (const select of common.querySelectorAll('select')) {
      if (select.value) selectedRows().forEach(row => { const target = row.querySelector('[name=' + select.name + ']');
        target.value = select.value;
        target.dispatchEvent(new Event('change')); });
    }
  });
  const submit = form.querySelector('[type=submit]');
  const alert = form.querySelector('[role=alert]');
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (submit.disabled) return;
    const rows = selectedRows();
    if (!rows.length) {
      alert.textContent = 'Seleccioná al menos una fila.';
      return;
    }
    const choices = [];
    for (const row of rows) {
      row.querySelector('[data-result]').textContent = '';
      const value = key => row.querySelector('[name=' + key + ']').value.trim();
      const price = Number(row.querySelector('output').dataset.price);
      if (!value('name') || !value('unit') || !value('category') || !price || price > 999999999999) {
        row.querySelector('[data-result]').textContent = 'Revisá nombre, categoría, unidad, factor y precio.';
        row.scrollIntoView({block: 'center'});
        return;
      }
      choices.push({line: Number(value('line')), name: value('name'), category: Number(value('category')),
                    unit: value('unit'), factor: value('factor'), price});
    }
    submit.disabled = true;
    alert.textContent = 'Guardando selección…';
    const disable = flag => rows.forEach(row => row.querySelectorAll('input,select').forEach(el => { el.disabled = flag; }));
    disable(true);
    rows[0].querySelector('[name=line]').dispatchEvent(new Event('change'));
    try {
      const saved = await post(root.dataset.url, choices);
      alert.textContent = 'Selección guardada. Consultá el resultado de cada fila.';
      for (const item of saved) {
        const row = form.querySelector('[name=line][value="' + item.line + '"]').closest('tr');
        await send(item.id, row.querySelector('[data-result]'));
      }
    } catch (error) {
      disable(false);
      rows[0].querySelector('[name=line]').dispatchEvent(new Event('change'));
      alert.textContent = error.message + ' Si hubo un corte, revisá Borradores del lote antes de cambiar la selección.';
    } finally {
      submit.disabled = false;
    }
  });
})();
