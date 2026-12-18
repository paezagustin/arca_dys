(() => {
  const all = document.querySelector('.bulk-links [data-all]');
  if (!all) return;
  const lines = [...all.form.querySelectorAll('[name=line]')];
  function update() {
    const enabled = lines.filter(line => !line.disabled);
    const count = enabled.filter(line => line.checked).length;
    all.checked = count > 0 && count === enabled.length;
    all.indeterminate = count > 0 && !all.checked;
  }
  all.addEventListener('change', () => lines.forEach(line => { if (!line.disabled) line.checked = all.checked; }));
  lines.forEach(line => line.addEventListener('change', update));
  update();

  // Dos decimales del costo y hasta seis del multiplicador de IVA.
  const scale = 100000000n;
  function scaled(value) {
    const [whole, fraction = ''] = value.split('.');
    return BigInt(whole + fraction.padEnd(8, '0'));
  }
  all.form.querySelectorAll('[data-gross]').forEach(input => {
    function recalculate() {
      const output = input.closest('tr').querySelector('output');
      const factor = input.value.trim().replace(',', '.');
      if (!/^\d{1,9}(\.\d{1,6})?$/.test(factor) || !scaled(factor)) {
        output.dataset.price = '';
        output.textContent = 'Revisá el factor';
        return;
      }
      const numerator = scaled(input.dataset.gross) * (100n * scale + scaled(input.dataset.markup));
      const divisor = scaled(factor) * 10000n * scale;
      const price = ((numerator + divisor - 1n) / divisor) * 100n;
      output.dataset.price = String(price);
      output.textContent = '$ ' + price.toLocaleString('es-AR') + ',00';
    }
    input.addEventListener('input', recalculate);
    if (input.closest('#drafts')) recalculate();
  });
})();
