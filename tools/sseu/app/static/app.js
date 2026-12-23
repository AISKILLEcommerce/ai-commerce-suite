const token = document.querySelector('meta[name="csrf-token"]').content;
document.querySelectorAll('form').forEach(form => {
  const input = document.createElement('input');
  input.type = 'hidden'; input.name = 'csrf'; input.value = token; form.append(input);
  form.addEventListener('submit', async event => {
    if (form.dataset.confirm && !confirm(form.dataset.confirm)) {event.preventDefault(); return;}
    if (form.enctype === 'multipart/form-data') {
      event.preventDefault();
      const response = await fetch(form.action, {method:'POST', body:new FormData(form), headers:{'X-CSRF-Token':token}});
      if (response.ok) location.href = response.url;
      else { const html = await response.text(); document.open(); document.write(html); document.close(); }
    }
  });
});
document.querySelectorAll('.copy').forEach(button => button.addEventListener('click', async () => {
  await navigator.clipboard.writeText(document.getElementById(button.dataset.target).value); button.textContent = '已复制';
}));
document.getElementById('filter-product')?.addEventListener('change', event => {
  document.querySelectorAll('tr[data-product]').forEach(row => row.hidden = !!event.target.value && row.dataset.product !== event.target.value);
});
const productChoice = document.getElementById('product-choice');
if (productChoice) {
  const sync = () => { const o=productChoice.selectedOptions[0]; document.getElementById('country').value=o.dataset.country; document.getElementById('language').value=o.dataset.language; };
  productChoice.addEventListener('change',sync); sync();
}
