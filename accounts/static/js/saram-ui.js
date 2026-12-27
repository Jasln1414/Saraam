// Shared behaviour for SARAAM forms and pop-ups.
document.addEventListener('DOMContentLoaded', function () {
  // Show / hide button on every password box
  document.querySelectorAll('.saram-form input[type="password"]').forEach(function (input) {
    var box = document.createElement('div');
    box.className = 'password-box';
    input.parentNode.insertBefore(box, input);
    box.appendChild(input);
    var button = document.createElement('button');
    button.type = 'button';
    button.className = 'password-toggle';
    button.textContent = 'Show';
    button.setAttribute('aria-label', 'Show password');
    button.addEventListener('click', function () {
      var show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      button.textContent = show ? 'Hide' : 'Show';
      button.setAttribute('aria-label', show ? 'Hide password' : 'Show password');
    });
    box.appendChild(button);
  });

  // Highlight fields that need fixing only after the customer tries to submit
  document.querySelectorAll('.saram-form').forEach(function (form) {
    form.addEventListener('invalid', function () { form.classList.add('was-checked'); }, true);
  });

  // On phones, scroll the account menu to the current page
  var active = document.querySelector('.account-menu a.active');
  if (active) active.parentNode.scrollLeft = active.offsetLeft - active.parentNode.offsetLeft - 20;

  // Quick view pop-up in the shop
  document.querySelectorAll('[data-quick-view]').forEach(function (button) {
    button.addEventListener('click', function () {
      var data = button.dataset;
      var view = document.getElementById('quickView');
      view.querySelector('img').src = data.image;
      view.querySelector('img').alt = data.name;
      view.querySelector('.modal-title').textContent = data.name;
      view.querySelector('.quick-color').textContent = data.color;
      view.querySelector('.quick-price').textContent = '₹' + data.price;
      view.querySelector('.quick-old').textContent = data.old ? '₹' + data.old : '';
      view.querySelector('.quick-text').textContent = data.text;
      view.querySelector('.quick-link').href = data.url;
      var form = view.querySelector('.quick-form');
      var sizes = (data.sizes || '').split('|').filter(Boolean);
      form.hidden = !data.cart || !sizes.length;
      form.action = data.cart || '';
      form.querySelector('.pd-sizes').replaceChildren.apply(form.querySelector('.pd-sizes'), sizes.map(function (size) {
        var label = document.createElement('label'), input = document.createElement('input'), text = document.createElement('span');
        input.type = 'radio'; input.name = 'size'; input.value = size; input.required = true; input.checked = sizes.length === 1;
        text.textContent = size;
        label.append(input, text);
        return label;
      }));
      window.jQuery(view).modal('show');
    });
  });
});

// Product page: photos, zoom and quantity
document.addEventListener('DOMContentLoaded', function () {
  var main = document.getElementById('pdMain');
  if (!main) return;
  document.querySelectorAll('.pd-thumbs button').forEach(function (button) {
    button.addEventListener('click', function () {
      document.querySelector('.pd-thumbs .active').classList.remove('active');
      button.classList.add('active');
      main.src = button.querySelector('img').src;
    });
  });
  main.parentNode.addEventListener('mousemove', function (e) {
    var box = main.parentNode.getBoundingClientRect();
    main.style.transformOrigin = (e.clientX - box.left) / box.width * 100 + '% ' + (e.clientY - box.top) / box.height * 100 + '%';
  });
  document.querySelectorAll('.pd-qty button').forEach(function (button) {
    button.addEventListener('click', function () {
      var input = document.querySelector('.pd-qty input');
      input.value = Math.min(9, Math.max(1, Number(input.value) + Number(button.dataset.step)));
    });
  });
});

// Copy buttons
document.addEventListener('click', function (e) {
  var button = e.target.closest('[data-copy]');
  if (!button) return;
  document.getElementById(button.dataset.copy).select();
  document.execCommand('copy');
  button.textContent = 'Copied';
  setTimeout(function () { button.textContent = 'Copy'; }, 1500);
});

// Shop dropdowns: go as soon as something is chosen, and leave out the "All" ones
document.addEventListener('change', function (e) {
  var form = e.target.closest('.filter-bar');
  if (!form) return;
  var empty = Array.prototype.filter.call(form.querySelectorAll('select'), function (s) { return !s.value; });
  empty.forEach(function (s) { s.disabled = true; });
  form.submit();
  empty.forEach(function (s) { s.disabled = false; });
});

// Add to cart without leaving the page, then show the pop-up with the cart total
function rupees(value) { return '₹' + Number(value).toFixed(2); }
document.addEventListener('submit', function (e) {
  var form = e.target;
  if (!form.matches('[data-add-cart]') || !window.fetch) return;
  e.preventDefault();
  if (form.dataset.busy) return;
  form.dataset.busy = '1';
  fetch(form.getAttribute('action'), {method: 'POST', body: new FormData(form), headers: {'X-Requested-With': 'XMLHttpRequest'}})
    .then(function (answer) {
      if (answer.redirected) {
        return swal({title: 'Please log in', text: 'Log in to add this to your cart.', icon: 'info', buttons: ['Not now', 'Log in']})
          .then(function (yes) { if (yes) location.href = answer.url; });
      }
      return answer.json().then(function (data) {
        if (data.status !== 'success') return swal('Sorry', data.message, 'error');
        var box = document.getElementById('cartAdded');
        box.querySelector('img').src = data.image;
        box.querySelector('img').alt = data.name;
        var words = {name: data.name, details: data.details, price: rupees(data.price), count: data.count + (data.count === 1 ? ' product' : ' products'), subtotal: rupees(data.subtotal)};
        Object.keys(words).forEach(function (key) { box.querySelector('[data-added="' + key + '"]').textContent = words[key]; });
        document.querySelectorAll('[data-cart-count]').forEach(function (tip) { tip.textContent = data.count; });
        var open = window.jQuery('.modal.show');
        if (open.length) open.one('hidden.bs.modal', function () { window.jQuery(box).modal('show'); }).modal('hide');
        else window.jQuery(box).modal('show');
      });
    })
    .catch(function () { swal('Sorry', 'This could not be added. Please try again.', 'error'); })
    .then(function () { delete form.dataset.busy; });
});

// Cart page: change a quantity and update the totals
document.addEventListener('click', function (e) {
  var button = e.target.closest('[data-cart-step]');
  if (!button) return;
  var card = button.closest('.cart-item'), input = card.querySelector('.pd-qty input'), box = document.querySelector('[data-cart-total]');
  var wanted = Math.min(9, Math.max(1, Number(input.value) + Number(button.dataset.cartStep)));
  if (wanted === Number(input.value) || card.dataset.busy) return;
  card.dataset.busy = '1';
  var body = new URLSearchParams({cart_item_id: card.dataset.item, new_quantity: wanted, csrfmiddlewaretoken: box.dataset.token});
  fetch(box.dataset.url, {method: 'POST', body: body, headers: {'X-Requested-With': 'XMLHttpRequest'}})
    .then(function (answer) { return answer.json(); })
    .then(function (data) {
      if (data.error) return swal('Sorry', data.error, 'error');
      var free = data.shipping_fee === 'Free';
      input.value = wanted;
      card.querySelector('[data-line]').textContent = rupees(data.new_total_price);
      box.querySelector('[data-subtotal]').textContent = rupees(data.subtotal);
      box.querySelector('[data-shipping]').textContent = free ? 'Free' : rupees(data.shipping_fee);
      box.querySelector('[data-total]').textContent = rupees(data.total);
      box.querySelector('[data-ship-note]').textContent = free ? 'You have free delivery' : 'Buy 5 or more pieces for free delivery';
      box.querySelector('[data-meter]').style.width = Math.min(100, data.pieces * 20) + '%';
    })
    .catch(function () { swal('Sorry', 'The total could not be updated. Please try again.', 'error'); })
    .then(function () { delete card.dataset.busy; });
});
