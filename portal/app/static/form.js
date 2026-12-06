// Live validation prompts for the "email or WhatsApp number" field.
// Progressive: the server re-validates everything; this only improves the prompt as you type.
(function () {
  var fields = document.querySelectorAll('input[data-validate="identifier"]');
  if (!fields.length) return;
  var form = fields[0].form;
  var example = (form && form.getAttribute('data-phone-example')) || '+1 415 555 0132';

  function classify(raw) {
    var s = raw.trim();
    if (!s) return { state: 'empty', msg: '' };
    if (s.indexOf('@') !== -1) {
      var ok = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(s);
      return ok ? { state: 'good', kind: 'email', msg: 'Looks like an email — we\'ll send your code there.' }
                : { state: 'bad', kind: 'email', msg: 'That email isn\'t complete yet. Example: name@example.com' };
    }
    if (/^[\s()+\-.\d]+$/.test(s)) {
      var digits = s.replace(/\D/g, '');
      if (digits.length < 6) return { state: 'typing', kind: 'phone', msg: 'Looks like a phone number — include your country code, e.g. ' + example };
      if (s.charAt(0) !== '+') return { state: 'warn', kind: 'phone', msg: 'Add your country code with a leading +, e.g. ' + example + ' (we\'ll assume your local country otherwise).' };
      if (digits.length < 8 || digits.length > 15) return { state: 'bad', kind: 'phone', msg: 'That number has the wrong length. Example: ' + example };
      return { state: 'good', kind: 'phone', msg: 'Looks like a WhatsApp number — we\'ll send your code there.' };
    }
    return { state: 'bad', msg: 'Enter either an email address (name@example.com) or a mobile number with country code (' + example + ').' };
  }

  fields.forEach(function (input) {
    var hint = document.querySelector('[data-hint-for="' + input.id + '"]');
    var baseHint = hint ? hint.textContent : '';
    function update() {
      var r = classify(input.value);
      if (!hint) return;
      hint.classList.remove('good', 'bad');
      if (r.state === 'empty') { hint.textContent = baseHint; input.removeAttribute('aria-invalid'); input.removeAttribute('data-valid'); return; }
      hint.textContent = r.msg;
      if (r.state === 'good') { hint.classList.add('good'); input.setAttribute('data-valid', 'true'); input.removeAttribute('aria-invalid'); }
      else if (r.state === 'bad') { hint.classList.add('bad'); input.setAttribute('aria-invalid', 'true'); input.removeAttribute('data-valid'); }
      else { input.removeAttribute('aria-invalid'); input.removeAttribute('data-valid'); }
      if (r.kind === 'phone') { input.setAttribute('inputmode', 'tel'); } else { input.setAttribute('inputmode', 'email'); }
    }
    input.addEventListener('input', update);
    input.addEventListener('blur', update);
    if (input.value) update();
  });
})();
