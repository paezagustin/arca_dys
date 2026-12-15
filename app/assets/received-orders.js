(() => {
  const root = document.querySelector('#received-prices');
  const base = '/precios-pedidos';
  const path = location.pathname;
  const manual = root.querySelector('#manual');
  const approval = root.querySelector('#approval');
  const field = (row, name) => row.querySelector('[name="' + name + '"]');
  const money = new Intl.NumberFormat('es-AR', {style:'currency', currency:'ARS'});

  async function request(url, body) {
    const res = await fetch(url, body ? {
      method:'POST', headers:{'Content-Type':'application/json', 'X-CSRF-Token':root.dataset.token},
      body:JSON.stringify(body)
    } : {});
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail);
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
      box.querySelector(selector).textContent = n && d ? money.format(Number((n*100n+d/2n)/d)/100) : '—';
    }
    show('[data-gross]', gross, 100000000n);
    show('[data-unit]', gross, divisor);
    show('[data-marked]', numerator, denominator);
    const step = denominator * 100n;
    const final = get('proposed');
    final.value = step && numerator ? String((numerator + step - 1n) / step * 100n) : '';
    final.dataset.auto = final.value;
  }
  function init(box) {
    if (box.children.length) return;
    box.append(document.querySelector('#calculation').content.cloneNode(true));
    const d = box.dataset;
    if (!manual) {
      field(box,'cost').value = d.cost.replace('.', ',');
      field(box,'sale_unit').value = d.unit;
      field(box,'vat_included').checked = d.included === '1';
      field(box,'vat_pct').value = decimal(d.vat);
      field(box,'factor').value = decimal(d.factor);
      field(box,'markup').value = decimal(d.markup);
    }
    calculate(box);
    if (d.proposed) field(box,'proposed').value = d.proposed;
    box.addEventListener('input', e => {
      if (!['sale_unit','proposed'].includes(e.target.name)) calculate(box);
    });
  }
  function decimal(value) {
    return String(Number(value)).replace('.', ',');
  }
  root.addEventListener('toggle', e => {
    if (e.target.matches('details[open]')) init(e.target.querySelector('[data-calc]'));
  }, true);
  if (/^#r\d+$/.test(location.hash)) {
    const row = document.getElementById(location.hash.slice(1));
    if (row) row.open = true;
  }

  function values(row) {
    const result = {};
    for (const input of row.querySelectorAll('input[name]')) {
      if (input.name === 'proposed') {
        if (!manual && input.value !== input.dataset.auto) result.proposed = input.valueAsNumber;
      } else result[input.name] = input.type === 'checkbox' ? input.checked : input.value.trim();
    }
    return result;
  }

  async function save(form, copy = false) {
    if (form.dataset.busy) return;
    const alert = form.querySelector('[role=alert]');
    alert.textContent = '';
    form.dataset.busy = '1';
    try {
      if (manual) {
        const rows = [...form.querySelectorAll('[data-line]')];
        if (rows.some(row => row.loading)) throw new Error('Esperá a que termine la búsqueda del pedido anterior.');
        const lines = rows.map(values);
        const {number, order_date, supplier_id} = form.elements;
        const result = await request(path, {lines, number:number.value, order_date:order_date.value,
                                             supplier_id:Number(supplier_id.value)});
        location.assign(result.url);
      } else if (approval) {
        const lines = [...form.querySelectorAll('input:checked')].map(el => el.closest('[data-review]').review);
        if (!lines.length || lines.length > 25) throw new Error('Elegí de 1 a 25 productos.');
        location.assign((await request(path, {lines})).url);
      } else {
        const {position,version} = form.closest('details').dataset;
        const result = await request(path + '/' + position + (copy ? '/duplicar' : '/propuesta'),
                                     copy ? {version} : {...values(form),version});
        if (copy) {
          history.replaceState(null, '', path + '#r' + result.position);
        }
        location.reload();
      }
    } catch (error) {
      alert.textContent = error.message || 'No pudimos guardar. Volvé a intentar.';
      delete form.dataset.busy;
    }
  }
  root.addEventListener('submit', e => {
    if (!e.target.matches('#manual,#approval,[data-editor]')) return;
    e.preventDefault();
    save(e.target);
  });
  root.addEventListener('click', e => {
    if (e.target.matches('[data-copy]')) save(e.target.form, true);
  });

  if (manual) {
    const rows = manual.querySelector('#rows');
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
      const query = new URLSearchParams({supplier_id,name,code}).toString();
      row.query = query;
      status.textContent = '';
      row.loading = Boolean(supplier_id && (name || code));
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
      if (['factor','markup','sale_unit'].includes(input.name)) input.dataset.edited = '1';
      if (!['name','code'].includes(input.name)) return;
      const row = input.closest('section');
      row.loading = true;
      row.query = '';
      clearTimeout(row.timer);
      row.timer = setTimeout(() => remember(row), 250);
    };
    manual.elements.supplier_id.onchange = () => [...rows.children].forEach(remember);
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
})();
