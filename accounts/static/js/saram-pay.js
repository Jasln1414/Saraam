// Card payment in a small pop-up on the checkout page.
(function () {
  var order = document.getElementById('placeOrderForm'), modal = document.getElementById('payModal');
  if (!order || !modal) return;
  var form = document.getElementById('payForm'), pay = form.querySelector('button'), busy = false, cancelUrl = '';
  var error = modal.querySelector('[data-pay-error]'), loading = modal.querySelector('[data-pay-loading]');
  var colour = {plum: '#8c1f48', text: '#2a1620', line: '#dccbd5'};

  function fail(text) { swal({title: 'Sorry', text: text, icon: 'error', button: 'OK'}); }

  // Runs before the "Place this order?" question: the pop-up itself asks the customer to pay.
  document.addEventListener('submit', function (e) {
    var method = order.querySelector('[name=payment_method]:checked');
    if (e.target !== order || !method || method.value.indexOf('Stripe') !== 0) return;
    if (!window.Stripe) { order.dataset.confirmed = '1'; return; }  // backup: the full Stripe page
    e.preventDefault();
    e.stopImmediatePropagation();
    if (busy) return;
    busy = true;
    var button = order.querySelector('.btn-block[type=submit]');
    button.disabled = true;
    fetch(order.action, {method: 'POST', body: new FormData(order), headers: {'X-Requested-With': 'XMLHttpRequest'}})
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (data.status !== 'pay') { fail(data.message || 'Please try again.'); return; }
        return open(data);
      })
      .catch(function () { fail('Card payment could not be started. Please try again.'); })
      .then(function () { busy = false; button.disabled = false; });
  }, true);

  function open(data) {
    cancelUrl = data.cancel_url;
    $(modal).modal('show');
    var rupees = order.querySelector('[name=payment_method]:checked').value === 'Stripe INR';
    var checkout = Stripe(data.publishable_key).initCheckoutElementsSdk({
      clientSecret: data.client_secret,
      // Rupee payments start with India; the customer can choose another country.
      defaultValues: rupees ? {billingAddress: {address: {country: 'IN'}}} : undefined,
      elementsOptions: {
        savedPaymentMethod: {enableSave: 'never', enableRedisplay: 'never'},
        fonts: [{cssSrc: 'https://fonts.googleapis.com/css2?family=Montserrat:wght@500;600&display=swap'}],
        appearance: {theme: 'stripe', variables: {colorPrimary: colour.plum, colorText: colour.text, fontFamily: 'Montserrat, sans-serif', fontSizeBase: '15px', borderRadius: '10px', spacingUnit: '3.5px'}, rules: {'.Input': {borderColor: colour.line, boxShadow: 'none'}}}
      }
    });
    var card = checkout.createPaymentElement({layout: 'tabs', wallets: {applePay: 'never', googlePay: 'never', link: 'never'}});
    card.on('ready', function () { loading.hidden = true; });
    card.mount('#payElement');
    checkout.on('change', function (session) { if (!pay.dataset.paying) pay.disabled = !session.canConfirm; });
    return checkout.loadActions().then(function (loaded) {
      if (loaded.type === 'error') { loading.hidden = true; error.textContent = loaded.error.message; return; }
      var session = loaded.actions.getSession(), label = 'Pay ' + session.total.total.amount;
      pay.textContent = label;
      pay.disabled = !session.canConfirm;
      form.addEventListener('submit', function (e) {
        e.preventDefault();
        if (pay.dataset.paying) return;
        pay.dataset.paying = '1';
        pay.disabled = true;
        pay.textContent = 'Paying...';
        error.textContent = '';
        // After a good payment Stripe opens our success page.
        loaded.actions.confirm().then(function (result) {
          if (result.type === 'error') error.textContent = result.error.message;
          return result.type === 'error';
        }, function () {
          error.textContent = 'The payment did not go through. Please try again.';
          return true;
        }).then(function (again) {
          if (!again) return;
          delete pay.dataset.paying;
          pay.disabled = false;
          pay.textContent = label;
        });
      });
    });
  }

  // Closing cancels the unpaid order on the server and keeps the cart.
  modal.querySelector('[data-pay-close]').addEventListener('click', function () {
    if (!pay.dataset.paying) location.href = cancelUrl || location.href;
  });
})();
