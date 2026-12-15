(() => {
  const all = document.querySelector('.bulk-links [data-all]');
  if (!all) return;
  const lines = [...all.form.querySelectorAll('[name=line]')];
  function update() {
    const count = lines.filter(line => line.checked).length;
    all.checked = count === lines.length;
    all.indeterminate = count > 0 && !all.checked;
  }
  all.addEventListener('change', () => lines.forEach(line => { line.checked = all.checked; }));
  lines.forEach(line => line.addEventListener('change', update));
  update();

  // Escala fija para no subir otro escalón por error de punto flotante.
  function scaled(value) {
    const [whole, fraction = ''] = value.split('.');
    return BigInt(whole + fraction.padEnd(6, '0'));
  }
  all.form.querySelectorAll('[data-gross]').forEach(input => {
    input.addEventListener('input', () => {
      const output = input.closest('tr').querySelector('output');
      const factor = input.value.trim().replace(',', '.');
      if (!/^\d{1,9}(\.\d{1,6})?$/.test(factor) || !scaled(factor)) {
        output.textContent = 'Revisá el factor';
        return;
      }
      const numerator = scaled(input.dataset.gross) * (100000000n + scaled(input.dataset.markup));
      const divisor = scaled(factor) * 10000000000n;
      const price = ((numerator + divisor - 1n) / divisor) * 100n;
      output.textContent = '$ ' + price.toLocaleString('es-AR') + ',00';
    });
  });
})();
