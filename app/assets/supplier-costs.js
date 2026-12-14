(() => {
  const root = document.querySelector('[data-cost-presentation]');
  if (!root) return;
  const input = root.querySelector('[role=combobox]');
  const selection = input.form.elements.presentation;
  const conversion = input.form.elements.conversion;
  const unitHelp = input.form.querySelector('[data-cost-sale-unit]');

  const { vat_mode: mode, vat_pct: vat, vat_recoverable: recoverable } = input.form.elements;
  function updateVat() {
    input.form.querySelector('[data-vat-info]').hidden = mode.value !== 'added' || recoverable.checked;
    if (mode.value === 'none') {
      vat.value = '';
      recoverable.checked = false;
    }
  }
  mode.addEventListener('change', updateVat);
  recoverable.addEventListener('change', updateVat);

  function showUnit(unit) {
    unitHelp.textContent = `Base de venta${unit ? ' · ' + unit : ''}. Ejemplo para granel por 100 gr, un empaque de 1 kg equivale a 10 bases.`;
  }

  AppSuggestions.attach(root, {
    async load(value, signal) {
      if (!value.trim()) return [];
      const url = new URL(root.dataset.endpoint, location.origin);
      url.searchParams.set('q', value);
      const response = await fetch(url, { signal });
      if (!response.ok) throw Error('No se pudo buscar');
      return response.json();
    },
    render(option, row) {
      option.textContent = row.label;
      if (!row.unit) option.setAttribute('aria-disabled', 'true');
    },
    choose(row) {
      input.value = row.label;
      selection.value = row.unit ? row.key : '';
      input.setCustomValidity(row.unit ? '' : 'Esta presentación necesita una unidad de venta sincronizada.');
      showUnit(row.unit);
    },
    edit() {
      selection.value = '';
      conversion.value = '';
      input.setCustomValidity(input.value.trim() ? 'Elegí una presentación de las sugerencias.' : '');
      showUnit('');
    },
    emptyMessage(value) { return value.trim() ? 'No hay coincidencias.' : ''; },
  });
})();
