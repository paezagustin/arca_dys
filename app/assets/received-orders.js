(() => {
  const root = document.querySelector('#received-prices');
  const base = '/precios-pedidos';
  const path = location.pathname;
  const manual = root.querySelector('#manual');
  const approval = root.querySelector('#approval');
  const field = (row, name) => row.querySelector('[name="' + name + '"]');
  const compact = new Intl.NumberFormat('es-AR', {style:'currency', currency:'ARS', maximumFractionDigits:0});
  const finalValue = input => input.value.replaceAll('.', '');
  const grouped = value => value.replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  const money = new Intl.NumberFormat('es-AR', {style:'currency', currency:'ARS'});

  async function request(url, body) {
    const res = await fetch(url, body ? {
      method:'POST', headers:{'Content-Type':'application/json', 'X-CSRF-Token':root.dataset.token},
      body:JSON.stringify(body)
    } : {});
    const data = await res.json();
    if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Revisá los valores de las filas.');
    return data;
  }

  // Mantener numerador y divisor enteros hasta el último paso, incluso en límites de $100.
  function scaled(input, places, digits, allowZero = false) {
    const value = input.value.trim().replace(',', '.');
    const valid = new RegExp('^[0-9]{1,' + digits + '}(\\.[0-9]{1,' + places + '})?$').test(value);
    const [whole, fraction = ''] = value.split('.');
    const amount = valid ? BigInt(whole + fraction.padEnd(places, '0')) : 0n;
    input.setCustomValidity(valid && (amount || allowZero) ? '' : 'Revisá el número. Usá hasta ' + places + ' decimales.');
    return amount;
  }
  function calculate(box) {
    const get = name => field(box, name);
    const cost = scaled(get('cost'), 2, 16);
    const factor = scaled(get('factor'), 3, 9);
    const vat = scaled(get('vat_pct'), 4, 3, true);
    if (vat > 1000000n) get('vat_pct').setCustomValidity('El IVA no puede superar el 100 %.');
    const markup = scaled(get('markup'), 4, 3, true);
    const gross = cost * (1000000n + (get('vat_included').checked ? 0n : vat));
    const divisor = 100000n * factor;
    const numerator = gross * (1000000n + markup);
    const denominator = divisor * 1000000n;
    function show(selector, n, d) {
      for (const el of box.querySelectorAll(selector)) {
        el.textContent = n && d ? (manual ? money : compact).format(Number((n*100n+d/2n)/d)/100) : '—';
      }
    }
    show('[data-cost]', cost, 100n);
    show('[data-gross]', gross, 100000000n);
    show('[data-unit-cost]', gross, divisor);
    show('[data-marked]', numerator, denominator);
    const step = denominator * 100n;
    const final = get('proposed');
    const price = step && numerator ? (numerator + step - 1n) / step * 100n : 0n;
    final.dataset.auto = price ? String(price) : '';
    final.value = manual ? final.dataset.auto : grouped(final.dataset.auto);
  }
  function init(box) {
    box.append(document.querySelector('#calculation').content.cloneNode(true));
    calculate(box);
    box.addEventListener('input', e => {
      if (e.target.name !== 'sale_unit') calculate(box);
    });
  }
  function decimal(value) {
    return String(Number(value)).replace('.', ',');
  }
  function values(row) {
    const result = {};
    for (const input of row.querySelectorAll('input[name]')) {
      if (input.name === 'proposed') {
        if (!manual && finalValue(input) !== input.dataset.auto) result.proposed = Number(finalValue(input));
      } else result[input.name] = input.type === 'checkbox' ? input.checked : input.value.trim();
    }
    return result;
  }

  let defaultsReady = true;
  async function save(form) {
    if (form.dataset.busy) return;
    const alert = form.querySelector('[role=alert]');
    alert.textContent = '';
    form.dataset.busy = '1';
    try {
      if (manual) {
        const rows = [...form.querySelectorAll('[data-line]')];
        if (!defaultsReady) throw new Error('Esperá la consulta del IVA y el recargo o volvé a elegir el proveedor.');
        if (rows.some(row => row.loading)) throw new Error('Esperá a que termine la búsqueda del pedido anterior.');
        const lines = rows.map(row => {
          const line = values(row);
          for (const key of ['markup','vat_pct','vat_included']) {
            if (!field(row, key).dataset.edited) delete line[key];
          }
          return line;
        });
        const {number, order_date, supplier_id} = form.elements;
        const result = await request(path, {lines, number:number.value, order_date:order_date.value,
                                             supplier_id:Number(supplier_id.value)});
        location.assign(result.url);
      } else if (approval) {
        const lines = [...form.querySelectorAll('input:checked')].map(el => el.closest('[data-review]').review);
        if (!lines.length || lines.length > 25) throw new Error('Elegí de 1 a 25 productos.');
        location.assign((await request(path, {lines})).url);
      }
    } catch (error) {
      alert.textContent = error.message || 'No pudimos guardar. Volvé a intentar.';
      delete form.dataset.busy;
    }
  }
  root.addEventListener('submit', e => {
    if (!e.target.matches('#manual,#approval')) return;
    e.preventDefault();
    save(e.target);
  });
  if (manual) {
    const rows = manual.querySelector('#rows');
    const template = document.querySelector('#calculation').content;
    async function changeSupplier() {
      const supplier = manual.elements.supplier_id;
      const id = supplier.value;
      if (!id) return;
      const alert = manual.querySelector('[role=alert]');
      defaultsReady = false;
      try {
        const data = await request(base + '/predeterminados?supplier_id=' + encodeURIComponent(id));
        if (id !== supplier.value) return;
        field(template, 'vat_pct').defaultValue = decimal(data.vat_pct);
        field(template, 'vat_included').defaultChecked = data.vat_included;
        field(template, 'markup').defaultValue = data.markup;
        for (const row of rows.children) {
          for (const key of ['vat_pct','vat_included','markup']) {
            const input = field(row, key);
            if (input.dataset.edited) continue;
            if (key === 'vat_included') input.checked = data[key];
            else input.value = input.defaultValue = field(template, key).defaultValue;
          }
          calculate(row.querySelector('[data-calc]'));
          remember(row);
        }
        alert.textContent = '';
      } catch {
        if (id === supplier.value) alert.textContent = 'No pudimos consultar el IVA y el recargo. Volvé a elegir el proveedor.';
        return;
      }
      defaultsReady = true;
    }
    function add() {
      if (rows.children.length >= 1000) return;
      rows.append(document.querySelector('#manual-row').content.cloneNode(true));
      const row = rows.lastElementChild;
      init(row.querySelector('[data-calc]'));
      if (rows.children.length > 1) field(row,'name').focus();
    }
    add();
    manual.querySelector('[data-add]').onclick = add;
    rows.onclick = e => {
      if (e.target.matches('[data-remove]') && rows.children.length > 1) e.target.closest('section').remove();
    };
    async function remember(row) {
      const supplier_id = manual.elements.supplier_id.value;
      const name = field(row,'name').value.trim();
      const code = field(row,'code').value.trim();
      const status = row.querySelector('[role=status]');
      const order_date = manual.elements.order_date.value;
      const query = new URLSearchParams({supplier_id,name,code,order_date}).toString();
      row.query = query;
      status.textContent = '';
      row.loading = Boolean(supplier_id && order_date && (name || code));
      if (!row.loading) return;
      try {
        const data = await request(base + '/anterior?' + query);
        if (row.query !== query) return;
        for (const key of ['factor','markup','sale_unit']) {
          const input = field(row,key);
          if (!input.dataset.edited) input.value = data[key] ?
            (key === 'sale_unit' ? data[key] : decimal(data[key])) : input.defaultValue;
        }
        if (data.factor) status.textContent = 'Revisá los datos del pedido anterior.';
        calculate(row.querySelector('[data-calc]'));
      } catch { status.textContent = 'No pudimos consultar el pedido anterior.'; }
      finally { if (row.query === query) row.loading = false; }
    }
    rows.oninput = e => {
      const input = e.target;
      if (['factor','markup','sale_unit','vat_pct','vat_included'].includes(input.name)) input.dataset.edited = '1';
      if (!['name','code'].includes(input.name)) return;
      const row = input.closest('section');
      row.loading = true;
      row.query = '';
      clearTimeout(row.timer);
      row.timer = setTimeout(() => remember(row), 250);
    };
    const paste = manual.querySelector('[data-paste]');
    paste.querySelector('[data-paste-load]').onclick = () => {
      const status = paste.querySelector('[data-paste-status]');
      const {rows: pasted, errors} = window.parsePastedOrder(manual.elements.pasted.value);
      const blank = row => !field(row,'name').value.trim() && !field(row,'code').value.trim() && !field(row,'cost').value.trim();
      [...rows.children].filter(blank).forEach(row => { if (rows.children.length > 1 || pasted.length) row.remove(); });
      let added = 0;
      for (const item of pasted) {
        if (rows.children.length >= 1000) break;
        add();
        const row = rows.lastElementChild;
        for (const key of ['name','code','quantity','cost']) field(row, key).value = item[key];
        calculate(row.querySelector('[data-calc]'));
        remember(row);
        added++;
      }
      if (!rows.children.length) add();
      status.textContent = (added ? 'Agregamos ' + added + (added === 1 ? ' producto' : ' productos') +
        '. Revisá cuántos salen del bulto, el IVA y el precio de cada uno. ' : '') + errors.join(' ');
      if (added) manual.elements.pasted.value = '';
    };
    manual.elements.supplier_id.onchange = changeSupplier;
    manual.elements.order_date.onchange = () => [...rows.children].forEach(remember);
  }

  async function review(row, id) {
    const box = row.querySelector('[type=checkbox]');
    const live = row.querySelector('[data-live]');
    const warning = row.querySelector('[data-warning]');
    const d = row.dataset;
    box.checked = false;
    box.disabled = true;
    warning.textContent = '';
    row.review = {position:Number(d.position), version:d.version};
    if (!id) {
      live.textContent = 'Sin ficha · Se guarda solo en ARCA.';
      box.disabled = false;
      return;
    }
    live.textContent = 'Consultando Dulce y Salado…';
    const current = row.review;
    try {
      const data = await request(base + '/fichas/' + id);
      if (current !== row.review) return;
      const {name,presentation,unit,expected,revision} = data;
      Object.assign(current, {product_id:Number(id),unit,expected,revision});
      live.textContent = 'Dulce y Salado · ' + name + ' ' + presentation + ' · ' + money.format(expected) + ' por ' + unit;
      if (unit.toLowerCase() !== d.unit.trim().toLowerCase())
        warning.textContent = 'Atención: la ficha dice ' + unit + ' y acá se vende por ' + d.unit + '.';
      box.disabled = false;
    } catch { if (current === row.review) live.textContent = 'No pudimos leer la ficha. Volvé a abrir la página.'; }
  }
  if (approval) {
    const observer = new IntersectionObserver(entries => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        observer.unobserve(entry.target);
        review(entry.target, entry.target.dataset.product);
      }
    }, {rootMargin:'300px'});
    for (const row of approval.querySelectorAll('[data-review]')) {
      if (row.dataset.product) observer.observe(row);
      else review(row, null);
      const search = row.querySelector('[type=search]');
      if (!search) continue;
      const list = row.querySelector('[data-options]');
      search.oninput = () => {
        clearTimeout(row.timer);
        list.replaceChildren();
        review(row, null);
        const q = search.value.trim();
        if (!q) return;
        row.timer = setTimeout(async () => {
          try {
            const items = await request(base + '/fichas?q=' + encodeURIComponent(q));
            if (search.value.trim() !== q) return;
            if (!items.length) list.textContent = 'No encontramos fichas.';
            for (const item of items) {
              const button = document.createElement('button');
              button.type = 'button';
              button.className = 'quiet';
              button.textContent = item.label;
              button.onclick = () => {
                list.replaceChildren();
                search.value = item.label;
                review(row, item.id);
              };
              list.append(button);
            }
          } catch { list.textContent = 'No pudimos buscar.'; }
        }, 200);
      };
    }
  }
  const sheet = root.querySelector('#sheet');
  if (!sheet) return;

  const prices = sheet.querySelector('#prices');
  const find = sheet.querySelector('#find');
  const general = sheet.querySelector('#general');
  const changes = sheet.querySelector('#changes');
  const error = sheet.querySelector('#sheet-error');
  const notice = sheet.querySelector('#notice');
  const small = matchMedia('(max-width: 960px)');
  const dirty = new Set();
  let filter = 0;
  let busy = false;

  function layout(row) {
    // Un colspan mayor que las columnas visibles crea columnas vacías.
    row.rows[1].cells[0].colSpan = small.matches ? 5 : 12;
    for (const name of ['factor', 'sale_unit']) {
      const slot = row.rows[small.matches ? 1 : 0].querySelector('[data-slot="'+name+'"]');
      slot.append(field(row, name));
    }
  }
  small.onchange = () => Array.from(prices.tBodies).forEach(layout);

  function toggle(row, open) {
    row.rows[1].hidden = !open;
    row.querySelector('.product').setAttribute('aria-expanded', open);
  }

  function compare(row) {
    const final = field(row, 'proposed');
    const value = finalValue(final);
    const valid = /^([0-9]{1,12}|[0-9]{1,3}(\.\d{3}){1,3})$/.test(final.value) && Number(value) > 0;
    final.setCustomValidity(valid ? '' : 'Ingresá un precio entero positivo.');
    const today = row.querySelector('[data-today]');
    const price = Number(row.dataset.price);
    if (price) {
      const diff = valid ? Number(value) - price : null;
      today.querySelector('b').textContent = diff === null ? '' : diff > 0 ? '↑' : diff < 0 ? '↓' : '=';
      today.querySelector('small').hidden = row.dataset.unit === field(row,'sale_unit').value.trim();
      today.classList.toggle('up', diff > 0);
      today.classList.toggle('down', diff < 0);
    }
    row.querySelector('[data-current]').textContent = today.firstChild.textContent +
      (price ? ' ' + today.querySelector('b').textContent + ' por ' + row.dataset.unit : '');
    row.different = !price || price !== Number(value) || !today.querySelector('small').hidden;
  }

  function start(row) {
    layout(row);
    calculate(row);
    const final = field(row,'proposed');
    if (row.dataset.pending) final.value = grouped(row.dataset.pending);
    row.initialPrice = finalValue(final);
    row.fixed = row.initialPrice !== final.dataset.auto;
    row.initialLabel = row.querySelector('.product').textContent;
    label(row);
    row.custom = false;
    compare(row);
  }

  const normalize = text => text.normalize('NFD').replace(/\p{M}/gu,'').toLowerCase().trim();
  function display() {
    const q = normalize(find.value);
    let count = 0;
    for (const row of prices.tBodies) {
      const matches = [true, row.different, dirty.has(row), row.dataset.pending][filter];
      const hide = !matches || !row.search.includes(q);
      if (row.hidden !== hide && !row.contains(document.activeElement)) row.hidden = hide;
      if (!row.hidden) count++;
    }
    sheet.querySelector('#empty').hidden = !!count;
    changes.hidden = !dirty.size;
    changes.querySelector('span').textContent = dirty.size + (dirty.size === 1 ? ' fila' : ' filas') + ' sin guardar';
  }

  function label(row) {
    const product = row.querySelector('.product');
    const short = field(row,'short_name');
    product.textContent = short.value === short.defaultValue ? row.initialLabel : short.value.trim() || product.title;
    row.search = normalize([product.title, product.textContent, short.value, row.dataset.code].join(' '));
  }
  for (const row of prices.tBodies) start(row);
  display();

  function edit(row, input, individual = true) {
    const key = input.name;
    if (key === 'short_name') label(row);
    else if (key === 'proposed') row.fixed = true;
    else if (key !== 'sale_unit') {
      if (key === 'markup' && individual) row.custom = true;
      calculate(row);
      row.fixed = false;
    }
    compare(row);
    let changed = false;
    for (const control of row.querySelectorAll('input')) {
      const original = control.type === 'checkbox' ? control.checked === control.defaultChecked :
        control.name === 'proposed' ? finalValue(control) === row.initialPrice : control.value === control.defaultValue;
      control.classList.toggle('edited', !original);
      if (!original) changed = true;
    }
    if (changed) dirty.add(row);
    else dirty.delete(row);
  }

  prices.addEventListener('focusin', e => {
    if (e.target.name === 'proposed' && e.target.validity.valid) {
      e.target.value = finalValue(e.target);
      e.target.select();
    }
  });
  prices.addEventListener('focusout', e => {
    if (e.target.name === 'proposed' && e.target.validity.valid) e.target.value = grouped(finalValue(e.target));
    if (filter || find.value) setTimeout(display, 0);
  });
  prices.oninput = e => {
    error.textContent = '';
    edit(e.target.closest('tbody'), e.target);
    display();
  };
  find.oninput = display;
  function selectFilter(index) {
    filter = index;
    for (const tab of sheet.querySelectorAll('[data-filter]'))
      tab.setAttribute('aria-pressed', Number(tab.dataset.filter) === filter);
    display();
  }
  for (const tab of sheet.querySelectorAll('[data-filter]'))
    tab.onclick = () => selectFilter(Number(tab.dataset.filter));

  general.onchange = () => general.reportValidity();
  general.oninput = () => {
    scaled(general, 4, 3, true);
    if (!general.validity.valid) return;
    for (const row of prices.tBodies) {
      if (row.hidden || row.custom || row.fixed) continue;
      const input = field(row,'markup');
      input.value = general.value.trim();
      edit(row, input, false);
    }
    display();
  };

  prices.onkeydown = e => {
    if (e.key !== 'Enter' || !e.target.name) return;
    e.preventDefault();
    let next = e.target.closest('tbody').nextElementSibling;
    while (next?.hidden) next = next.nextElementSibling;
    if (!next) return e.target.blur();
    const input = field(next,e.target.name);
    if (input.closest('tr').hidden) toggle(next,true);
    input.focus();
    input.select();
  };

  function reveal(row) {
    find.value = '';
    selectFilter(0);
    toggle(row,true);
  }

  async function perform(action) {
    if (busy) return;
    busy = true;
    error.textContent = notice.textContent = '';
    sheet.inert = true;
    try { return await action(); }
    catch (err) { error.textContent = err.message || 'No pudimos guardar.'; }
    finally { sheet.inert = busy = false; }
  }

  prices.onclick = async e => {
    const row = e.target.closest('tbody');
    if (!row) return;
    if (e.target.closest('.product')) return toggle(row,row.rows[1].hidden);
    const action = e.target.dataset.action;
    if (!action || busy || e.detail > 1) return;
    const {position, version, group, pending} = row.dataset;
    if (action === 'quitar' && (pending || dirty.has(row)) && !confirm('¿Quitar esta forma y descartar su propuesta y sus cambios?')) return;
    const result = await perform(() => request(path+'/'+position+'/'+action, {version}));
    if (!result) return;
    if (action === 'quitar') {
      dirty.delete(row);
      row.remove();
      display();
      notice.textContent = 'Forma de venta quitada.';
      return;
    }
    row.dataset.version = result.version;
    const siblings = prices.querySelectorAll('tbody[data-group="'+group+'"]');
    siblings[siblings.length-1].insertAdjacentHTML('afterend',result.html);
    const child = document.getElementById('r'+result.position);
    child.querySelector('.product').textContent = row.initialLabel;
    start(child);
    if (filter || !child.search.includes(normalize(find.value))) {
      find.value = '';
      selectFilter(0);
    }
    child.classList.add('fresh');
    setTimeout(() => child.classList.remove('fresh'), 1700);
    if (small.matches) toggle(child,true);
    child.scrollIntoView({block:'nearest'});
    field(child,'factor').focus();
    field(child,'factor').select();
    notice.textContent = 'Forma agregada debajo de ' + row.querySelector('.product').textContent + '.';
  };

  sheet.querySelector('#undo').onclick = () => {
    for (const row of prices.tBodies) {
      for (const input of row.querySelectorAll('input')) {
        if (input.type === 'checkbox') input.checked = input.defaultChecked;
        else input.value = input.defaultValue;
        input.classList.remove('edited');
      }
      row.querySelector('.product').textContent = row.initialLabel;
      start(row);
    }
    general.value = general.defaultValue;
    general.setCustomValidity('');
    dirty.clear();
    error.textContent = '';
    display();
  };
  sheet.querySelector('#save').onclick = async () => {
    const lines = [];
    for (const row of dirty) {
      const invalid = row.querySelector(':invalid');
      if (invalid) {
        reveal(row);
        invalid.reportValidity();
        return;
      }
      const data = values(row);
      if (field(row,'short_name').value === field(row,'short_name').defaultValue) delete data.short_name;
      lines.push({...data, position:Number(row.dataset.position), version:row.dataset.version});
    }
    if (await perform(() => request(path+'/propuestas',{lines}))) {
      dirty.clear();
      location.reload();
    }
  };
  window.addEventListener('beforeunload', e => {
    if (dirty.size) {
      e.preventDefault();
      e.returnValue = true;
    }
  });
})();
