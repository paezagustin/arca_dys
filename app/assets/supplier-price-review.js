const review = document.querySelector('main');

function enablePageSelection() {
  review.querySelectorAll('[data-price-select-all][hidden]').forEach(label => { label.hidden = false; });
}

enablePageSelection();
review.addEventListener('report:updated', enablePageSelection);

review.addEventListener('change', ({ target }) => {
  if (target.matches('form[data-report-filter] select[name="estado"]')) {
    target.form.requestSubmit();
    return;
  }
  if (!(target instanceof HTMLInputElement)) return;
  const form = target.closest('[data-price-selection]');
  if (!form) return;
  const all = form.querySelector('[data-price-select-all] input');
  const rows = [...form.querySelectorAll('input[name="filas"]')];
  if (target === all) rows.forEach(row => { row.checked = all.checked; });
  const checked = rows.filter(row => row.checked).length;
  all.checked = checked > 0 && checked === rows.length;
  all.indeterminate = checked > 0 && checked < rows.length;
});
