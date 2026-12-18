const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const test = require('node:test');

const context = {};
vm.runInNewContext(fs.readFileSync(require.resolve('../app/assets/order-paste.js'), 'utf8'), {window: context});
const parse = context.parsePastedOrder;
const plain = value => JSON.parse(JSON.stringify(value));

test('tabla con encabezados en cualquier orden, tabulada', () => {
  const text = 'Cant.\tDescripción\tCód\tP. Unit.\tImporte\n2\tAlfajor  triple x12\t00123\t$ 12.345,50\t$ 24.691,00\n' +
               '1,5\tAzúcar 1 kg\t\t1.200\t1.800\nSubtotal\t\t\t\t26.491\n';
  assert.deepEqual(plain(parse(text)), {rows: [
    {name: 'Alfajor triple x12', code: '00123', quantity: '2', cost: '12346'},
    {name: 'Azúcar 1 kg', code: '', quantity: '1,5', cost: '1200'},
  ], errors: []});
});

test('punto y coma, comillas, punto decimal y centavos hacia arriba', () => {
  const text = 'Producto;Cantidad;Costo unitario\n"Globo; perlado";10;1234.56\nVela;3;"1,234.5"\n';
  assert.deepEqual(plain(parse(text).rows), [
    {name: 'Globo; perlado', code: '', quantity: '10', cost: '1235'},
    {name: 'Vela', code: '', quantity: '3', cost: '1235'},
  ]);
});

test('sin encabezados: producto, cantidad y precio, o código primero', () => {
  assert.deepEqual(plain(parse('Maní 1 kg;2;4.917').rows), [{name: 'Maní 1 kg', code: '', quantity: '2', cost: '4917'}]);
  assert.deepEqual(plain(parse('A1|Maní|2|4917,10').rows), [{name: 'Maní', code: 'A1', quantity: '2', cost: '4918'}]);
});

test('precio inválido o faltante se informa sin descartar la fila', () => {
  const result = plain(parse('Producto;Cantidad;Precio\nSin precio;1;\nRaro;x;12,345\n'));
  assert.equal(result.rows.length, 2);
  assert.equal(result.rows[1].quantity, '1');
  assert.equal(result.errors.length, 2);
  assert.match(parse('').errors[0], /Pegá/);
});
