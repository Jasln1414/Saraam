// Search bar: shows ideas while typing (home and shop pages)
document.addEventListener('DOMContentLoaded', function () {
  const form = document.getElementById('search-form');
  if (!form) return;
  const input = document.getElementById('search-input');
  const box = document.getElementById('autocomplete-results');
  let latest = 0;

  function group(title, items) {
    if (!items.length) return;
    const heading = document.createElement('strong');
    heading.textContent = title;
    const list = document.createElement('ul');
    items.forEach(function (item) {
      const link = document.createElement('a');
      link.href = form.action + '?search=' + encodeURIComponent(item.name);
      link.textContent = item.name;  // plain text, never page code
      const row = document.createElement('li');
      row.append(link);
      list.append(row);
    });
    box.append(heading, list);
  }

  input.addEventListener('input', function () {
    const words = input.value.trim();
    const mine = ++latest;
    if (!words) { box.style.display = 'none'; return; }
    fetch(form.dataset.ideas + '?query=' + encodeURIComponent(words))
      .then(function (reply) { return reply.json(); })
      .then(function (ideas) {
        if (mine !== latest) return;  // the customer has typed more since
        box.textContent = '';
        group('Products', ideas.products);
        group('Brands', ideas.brands);
        group('Categories', ideas.categories);
        box.style.display = box.children.length ? 'block' : 'none';
      })
      .catch(function () { box.style.display = 'none'; });
  });

  document.addEventListener('click', function (event) {
    if (!form.contains(event.target)) box.style.display = 'none';
  });
  form.addEventListener('keydown', function (event) {
    if (event.key === 'Escape') box.style.display = 'none';
  });
});
