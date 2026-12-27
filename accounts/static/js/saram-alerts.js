// SweetAlert pop-ups for the shop and the admin pages.
document.addEventListener('DOMContentLoaded', function () {
  var titles = {error: 'Sorry', warning: 'Please check', success: 'Done', info: 'Message'};
  var found = Array.prototype.slice.call(document.querySelectorAll('.saram-message'));
  if (found.length) {
    // One pop-up for everything: several would replace each other
    var order = ['error', 'warning', 'success', 'info'];
    var tag = order.find(function (name) { return found.some(function (m) { return m.dataset.tag === name; }); }) || 'info';
    swal({title: titles[tag], text: found.map(function (m) { return m.textContent.trim(); }).join('\n'), icon: tag, button: 'OK'});
  }
});

// Ask first: data-confirm="Question?" on a form, on one of its buttons, or on a link.
// Optional: data-title, data-yes (button words) and data-sign (its picture).
function saramAsk(data) {
  return swal({title: data.title || 'Are you sure?', text: data.confirm, icon: data.sign || 'warning', buttons: ['No, go back', data.yes || 'Yes']});
}
document.addEventListener('submit', function (e) {
  var form = e.target, button = e.submitter;
  var data = button && button.dataset.confirm ? button.dataset : form.dataset;
  if (!data.confirm) return;
  if (form.dataset.confirmed) { delete form.dataset.confirmed; return; }
  e.preventDefault();
  saramAsk(data).then(function (yes) {
    if (!yes) return;
    form.dataset.confirmed = '1';
    form.requestSubmit(button || undefined);
  });
});
document.addEventListener('click', function (e) {
  var link = e.target.closest('a[data-confirm]');
  if (!link) return;
  e.preventDefault();
  saramAsk(link.dataset).then(function (yes) { if (yes) location.href = link.href; });
});
