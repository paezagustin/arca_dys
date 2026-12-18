// Lee una tabla copiada de una factura (planilla, PDF o WhatsApp) para «Cargar lo que llegó».
// No envía nada: arma los renglones del formulario para que se revisen antes de guardar.
(function (scope) {
  const LABELS = {
    code: ['codigo', 'cod', 'cod producto', 'codigo producto', 'codigo de producto', 'codigo de barras',
           'codigo barra', 'sku', 'ean', 'art', 'nro art', 'codigo articulo'],
    name: ['producto', 'descripcion', 'detalle', 'articulo', 'nombre', 'concepto', 'item'],
    quantity: ['cantidad', 'cant', 'unidades', 'uds', 'bultos', 'cajas'],
    cost: ['precio', 'precio unitario', 'precio unit', 'p unitario', 'p unit', 'unitario', 'costo',
           'costo unitario', 'neto', 'precio neto', 'precio sin iva', 'precio con iva', 'valor unitario', 'pu'],
  };
  const MAX_ROWS = 1000;

  function label(text) {
    return text.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase()
      .replace(/[._:/$()#°º-]+/g, ' ').replace(/\s+/g, ' ').trim();
  }

  // «$ 1.234,56», «1234,5», «1,234.56» o «1234.56» -> «1234,56». Devuelve '' si no es un número.
  // Con up, los centavos se redondean hacia arriba al peso entero: el sistema no usa centavos.
  function number(text, places, up = false) {
    let value = String(text || '').replace(/[$\s\u00a0]/g, '').replace(/^ARS/i, '');
    if (!value) return '';
    const comma = value.lastIndexOf(','), dot = value.lastIndexOf('.');
    if (comma >= 0 && dot >= 0) {
      const decimal = comma > dot ? ',' : '.';
      value = value.split(decimal === ',' ? '.' : ',').join('').replace(decimal, '.');
    } else if (comma >= 0) {
      value = /^\d{1,3}(,\d{3})+$/.test(value) && value.split(',').length > 2 ? value.replaceAll(',', '') : value.replace(',', '.');
    } else if (dot >= 0 && (/^\d{1,3}(\.\d{3})+$/.test(value))) {
      // Un punto seguido de tres cifras es separador de miles en facturas argentinas.
      value = value.replaceAll('.', '');
    }
    if (!/^\d+(\.\d+)?$/.test(value)) return '';
    let [whole, fraction = ''] = value.split('.');
    whole = whole.replace(/^0+(?=\d)/, '');
    fraction = fraction.replace(/0+$/, '');
    if (fraction.length > places) return '';
    if (up) return fraction ? String(BigInt(whole) + 1n) : whole;
    return fraction ? whole + ',' + fraction : whole;
  }

  function split(line, separator) {
    const cells = [];
    let cell = '', quoted = false;
    for (let i = 0; i < line.length; i++) {
      const ch = line[i];
      if (quoted) {
        if (ch === '"' && line[i + 1] === '"') { cell += '"'; i++; }
        else if (ch === '"') quoted = false;
        else cell += ch;
      } else if (ch === '"' && !cell.trim()) quoted = true;
      else if (ch === separator) { cells.push(cell.trim()); cell = ''; }
      else cell += ch;
    }
    cells.push(cell.trim());
    return cells;
  }

  function columnsFrom(cells) {
    const columns = {};
    cells.forEach((cell, index) => {
      const text = label(cell);
      for (const [key, names] of Object.entries(LABELS)) {
        if (names.includes(text) && !(key in columns)) columns[key] = index;
      }
    });
    return 'name' in columns ? columns : null;
  }

  function parse(text) {
    const lines = String(text || '').replace(/^\ufeff/, '').split(/\r?\n/).filter(line => line.trim());
    if (!lines.length) return {rows: [], errors: ['Pegá la tabla de la factura.']};
    const first = lines[0];
    const separator = ['\t', ';', '|'].find(s => first.includes(s)) || (first.includes(',') ? ',' : '\t');
    let columns = columnsFrom(split(first, separator));
    let start = 1;
    if (!columns) {
      // Sin encabezados: Producto, Cantidad, Precio (con Código opcional al principio si hay 4 columnas).
      columns = split(first, separator).length >= 4 ? {code: 0, name: 1, quantity: 2, cost: 3}
                                                    : {name: 0, quantity: 1, cost: 2};
      start = 0;
    }
    const rows = [], errors = [];
    for (let i = start; i < lines.length; i++) {
      const cells = split(lines[i], separator);
      const get = key => key in columns && columns[key] < cells.length ? cells[columns[key]] : '';
      const name = get('name').replace(/\s+/g, ' ').slice(0, 500);
      if (!name || /^(sub)?total\b/i.test(label(name))) continue;
      const row = {name, code: get('code').slice(0, 120), quantity: number(get('quantity'), 3) || '1',
                   cost: number(get('cost'), 2, true)};
      if (!row.cost || row.cost === '0') errors.push('Fila ' + (i + 1) + ': revisá el precio de «' + name + '».');
      if (rows.length >= MAX_ROWS) { errors.push('Se cargan hasta ' + MAX_ROWS + ' productos por pedido.'); break; }
      rows.push(row);
    }
    if (!rows.length && !errors.length) errors.push('No encontramos productos. Revisá que haya una columna Producto.');
    return {rows, errors};
  }

  scope.parsePastedOrder = parse;
})(typeof window !== 'undefined' ? window : globalThis);
