(() => {
  const page = document.querySelector('.expiries');
  const find = selector => page.querySelector(selector);
  const search = find('#expiry-search'), status = find('#status');
  const dialog = find('#editor'), form = find('form'), save = find('#save');
  const problem = find('#problem'), add = find('#add'), summary = find('#summary');
  const reasons = JSON.parse(page.dataset.reasons);
  const params = new URLSearchParams(location.search);
  let productId = params.get('producto') || '', selected = params.get('franja') || '';
  let product, current, closing, confirmation, busy = false, revision = 0;
  status.value = selected === 'alerts' ? 'alerts' : params.get('estado') || 'open';

  const label = p => [p.name, p.presentation, p.barcode].filter(Boolean).join(' · ');
  const date = row => row.expires_on.split('-').reverse().join('/');
  const details = row => [row.lot && 'Lote ' + row.lot, row.location,
    row.quantity && row.quantity.replace('.', ',') + ' ' + row.unit,
    row.notice_days && row.notice_days !== 30 && 'Aviso con ' + row.notice_days + (row.notice_days === 1 ? ' día' : ' días'),
    row.notes].filter(Boolean).join(' · ');
  const description = row => [date(row), details(row)].filter(Boolean).join(' · ');

  function render(report) {
    for (const button of page.querySelectorAll('[data-band]')) {
      button.setAttribute('aria-pressed', String(selected === button.dataset.band));
      button.querySelector('strong').textContent = report.counts[button.dataset.band];
    }
    const list = find('#controls');
    list.replaceChildren();
    summary.textContent = report.items.length ? 'Controles: ' + report.items.length : 'No hay controles para mostrar.';
    find('#opened').hidden = Boolean(selected) || status.value !== 'open';
    if (product && !find('#opened').hidden) {
      find('#opened').textContent = report.items.length
        ? 'Abiertos:\n' + report.items.map(description).join('\n') : 'Sin controles abiertos.';
      add.disabled = false;
    }
    for (const row of report.items) {
      const article = find('#control').content.firstElementChild.cloneNode(true);
      article.querySelector('strong').textContent = label(row.product);
      article.querySelector('.muted').textContent = details(row);
      const stamp = article.querySelector('b');
      const open = row.status === 'open';
      stamp.textContent = date(row) + ' · ' + (open
        ? row.days < 0 ? 'Vencido' : row.days === 0 ? 'Vence hoy' : row.days === 1 ? 'Vence mañana' : 'En ' + row.days + ' días'
        : reasons[row.status]);
      stamp.classList.toggle('urgent', open && row.days <= 0);
      const edit = article.querySelector('[data-edit]'), close = article.querySelector('[data-close]');
      edit.hidden = close.hidden = !open;
      edit.setAttribute('aria-label', 'Editar ' + row.product.name + ' del ' + date(row));
      edit.onclick = () => editor(row, false);
      close.onclick = () => editor(row, true);
      list.append(article);
    }
  }

  async function read(url, signal) {
    const response = await fetch(url, {headers: {Accept: 'application/json'}, signal});
    if (!response.ok || response.redirected) throw new Error();
    return response.json();
  }

  async function refresh() {
    const id = ++revision;
    const query = new URLSearchParams({estado: selected === 'alerts' ? 'open' : status.value, producto: productId, franja: selected});
    try {
      const report = await read('/vencimientos?' + query);
      if (id === revision) render(report);
    } catch {
      if (id !== revision) return;
      find('#controls').replaceChildren();
      summary.textContent = 'No pudimos actualizar la lista. Recargá la página.';
    }
  }

  function choose(row) {
    product = row;
    productId = row?.id || '';
    selected = '';
    status.value = 'open';
    find('#selection').hidden = !row;
    if (row) {
      search.value = row.barcode || row.name;
      find('#chosen').textContent = label(row);
      find('#opened').textContent = 'Buscando controles…';
      add.textContent = 'Cargar fecha';
      add.disabled = true;
    }
    refresh();
  }

  window.AppSuggestions.attach(search.closest('.field'), {
    load: (q, signal) => q.trim() ? read('/vencimientos/productos?q=' + encodeURIComponent(q), signal) : [],
    render: (option, row) => { option.textContent = label(row); },
    choose,
    edit: () => { if (productId) choose(null); },
    emptyMessage: q => q.trim() ? 'No encontramos ese producto.' : ''
  });
  find('#clear').onclick = () => {
    search.value = '';
    choose(null);
    search.focus();
  };
  for (const button of page.querySelectorAll('[data-band]')) {
    button.onclick = () => {
      selected = selected === button.dataset.band ? '' : button.dataset.band;
      status.value = 'open';
      refresh();
    };
  }
  status.onchange = () => { selected = status.value === 'alerts' ? 'alerts' : ''; refresh(); };

  function resetWarning() {
    confirmation = '';
    problem.hidden = true;
    save.textContent = 'Guardar';
  }

  function editor(row, close) {
    current = row;
    closing = close;
    form.reset();
    resetWarning();
    find('#editor-title').textContent = close ? '¿Cómo terminó?' : row ? 'Editar control' : 'Nuevo control';
    find('#detail').textContent = label(row?.product || product) + (close ? ' · ' + description(row) : '');
    find('fieldset').disabled = find('fieldset').hidden = save.hidden = close;
    find('#reasons').hidden = !close;
    find('details').open = Boolean(row && details(row));
    find('#location').readOnly = Boolean(row);
    if (row) {
      for (const name of ['expires_on', 'lot', 'quantity', 'unit', 'notes', 'location', 'notice_days']) {
        form.elements[name].value = row[name] ?? '';
      }
    }
    dialog.showModal();
    if (!close) find('#date').focus();
  }

  add.onclick = () => editor(null, false);
  find('.crud-cancel').onclick = () => dialog.close();
  dialog.oncancel = event => { if (busy) event.preventDefault(); };
  form.oninput = resetWarning;
  form.onsubmit = async event => {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(form);
    let url = '/vencimientos';
    if (current) {
      url += '/' + current.id + (closing ? '/cerrar' : '/editar');
      data.set('version', current.version);
      if (closing) data.set('reason', event.submitter.value);
    } else {
      data.set('product_id', productId);
      data.set('request_key', find('#new-key').value);
    }
    if (confirmation) data.set('confirm', confirmation);
    busy = true;
    form.querySelectorAll('button').forEach(button => { button.disabled = true; });
    try {
      const response = await fetch(url, {method: 'POST', headers: {Accept: 'application/json'}, body: data});
      const result = await response.json();
      if (!response.ok) {
        problem.hidden = false;
        problem.textContent = result.detail;
        if (result.duplicates) {
          confirmation = result.confirm;
          problem.textContent += '\n' + result.duplicates.map(description).join('\n');
          save.textContent = 'Guardar igual';
        } else if (response.status === 409) {
          save.hidden = true;
          find('#reasons').hidden = true;
          refresh();
        }
        problem.scrollIntoView({block: 'nearest'});
        return;
      }
      dialog.close();
      document.dispatchEvent(new Event('expiries-changed'));
      if (!current) {
        find('#new-key').value = result.request_key;
        add.textContent = 'Otro lote';
        selected = '';
        status.value = 'open';
      }
      window.AppNotifications?.show(closing ? 'Control cerrado.' : 'Control guardado.');
      refresh();
    } catch {
      problem.hidden = false;
      problem.textContent = 'No pudimos confirmar el cambio. Volvé a intentar.';
    } finally {
      busy = false;
      form.querySelectorAll('button').forEach(button => { button.disabled = false; });
    }
  };
  const preview = find('#preview'), message = preview.querySelector('p');
  const whatsapp = preview.querySelector('a'), send = find('[data-send]');
  find('[data-dismiss]').onclick = () => preview.close();
  send.onclick = async () => {
    try {
      await navigator.share({text: message.textContent});
    } catch (error) {
      if (error.name !== 'AbortError') window.AppNotifications?.show('Probá con WhatsApp.', {error: true});
    }
  };
  find('#share').onclick = async () => {
    whatsapp.hidden = send.hidden = true;
    message.textContent = 'Armando resumen…';
    preview.showModal();
    find('#share').disabled = true;
    try {
      const {items, today} = await read('/vencimientos?franja=alerts');
      if (!items.length) {
        message.textContent = 'No hay vencimientos en aviso.';
        return;
      }
      const lines = ['Vencimientos · ' + today.split('-').reverse().join('/')];
      for (const [title, overdue] of [['Vencidos', true], ['Hoy y próximos en aviso', false]]) {
        const group = items.filter(row => (row.days < 0) === overdue);
        lines.push('', title + ' (' + group.length + ')');
        for (const row of group) {
          lines.push([date(row), row.product.name, row.product.presentation, row.lot && 'Lote ' + row.lot]
            .filter(Boolean).join(' · '));
        }
      }
      message.textContent = lines.join('\n');
      whatsapp.href = 'https://wa.me/?text=' + encodeURIComponent(message.textContent);
      whatsapp.hidden = false;
      send.hidden = !navigator.share;
    } catch {
      message.textContent = 'No pudimos armar el resumen. Volvé a intentar.';
    } finally {
      find('#share').disabled = false;
    }
  };
  render(JSON.parse(page.dataset.report));
})();
