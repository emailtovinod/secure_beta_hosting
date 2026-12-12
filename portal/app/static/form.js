// Progressive enhancement only — every page works without JavaScript and the server re-validates everything.
//  1. Moves keyboard/screen-reader focus to the error summary or status message after a submit.
//  2. Gives gentle, debounced feedback on WhatsApp-number and email fields (announced politely, not per keystroke).
//  3. Keeps the one-time-code box to digits so a pasted "123 456" just works.
(function () {
  'use strict';

  var focusTarget = document.querySelector('[data-focus]');
  if (focusTarget) {
    focusTarget.setAttribute('tabindex', '-1');
    focusTarget.focus();
  }

  function checkPhone(s, example) {
    if (s.indexOf('@') !== -1) return { state: 'bad', msg: 'That looks like an email address. Enter a WhatsApp number here.' };
    if (!/^[\s()+\-.\d]+$/.test(s)) return { state: 'bad', msg: 'Use digits only, with your country code. Example: ' + example };
    var digits = s.replace(/\D/g, '');
    if (digits.length < 8) return { state: 'typing', msg: '' };
    if (digits.length > 15) return { state: 'bad', msg: 'That number is too long. Example: ' + example };
    if (s.charAt(0) !== '+') return { state: 'typing', msg: 'Tip: start with + and your country code, like ' + example };
    return { state: 'good', msg: 'Looks good. We’ll send your code to this number on WhatsApp.' };
  }

  function checkEmail(s) {
    if (s.indexOf('@') === -1) return { state: 'typing', msg: '' };
    return /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(s)
      ? { state: 'good', msg: 'Looks good. We’ll email your code to this address.' }
      : { state: 'typing', msg: 'Keep going — for example name@example.com' };
  }

  Array.prototype.forEach.call(document.querySelectorAll('input[data-check]'), function (input) {
    var live = document.getElementById(input.id + '-live');
    if (!live) return;
    var example = input.getAttribute('data-example') || '+1 415 555 0132';
    var timer = null;
    function update() {
      var s = input.value.trim();
      var r = !s ? { state: 'empty', msg: '' }
        : (input.getAttribute('data-check') === 'phone' ? checkPhone(s, example) : checkEmail(s));
      live.classList.remove('good', 'bad');
      if (r.state === 'good') live.classList.add('good');
      if (r.state === 'bad') live.classList.add('bad');
      if (live.textContent !== r.msg) live.textContent = r.msg;
    }
    input.addEventListener('input', function () {
      window.clearTimeout(timer);
      timer = window.setTimeout(update, 700);
    });
    input.addEventListener('blur', function () { window.clearTimeout(timer); update(); });
  });

  var code = document.querySelector('input.code');
  if (code) {
    code.addEventListener('input', function () {
      var digits = code.value.replace(/\D/g, '').slice(0, 6);
      if (digits !== code.value) code.value = digits;
    });
  }
})();
