(() => {
  const coupon = document.querySelector('[data-coupon-url]');
  if (!coupon) return;

  const form = coupon.closest('form');
  const input = coupon.querySelector('[name=coupon_code]');
  const reviewedTotal = coupon.querySelector('[name=coupon_total_cents]');
  const status = coupon.querySelector('[role=status]');
  const applyButton = coupon.querySelector('[data-coupon-apply]');
  const total = document.querySelector('[data-coupon-total]');
  const savings = document.querySelector('[data-coupon-saving]');
  const submit = document.querySelector('[data-coupon-submit]');
  const payment = form.querySelector('.driver-rental-payment, [data-coupon-payment]');
  const unavailable = form.querySelector('[data-payment-unavailable]');
  const originalButton = submit?.textContent;
  const money = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
  const subtotal = Number(coupon.dataset.couponSubtotal);
  let appliedCode = '';
  let requestNumber = 0;

  function display(cents, discount = 0) {
    if (total) total.textContent = cents === 0 ? 'Free' : money.format(cents / 100);
    if (savings) {
      savings.hidden = !discount;
      savings.textContent = discount ? `Coupon savings ${money.format(discount / 100)}` : '';
    }
    if (payment) payment.hidden = cents === 0;
    if (unavailable) unavailable.hidden = cents === 0;
    if (submit) {
      submit.textContent = cents === 0 ? submit.dataset.freeLabel : originalButton;
      if (unavailable) submit.disabled = cents > 0 || form.dataset.missingVehicle === 'true';
    }
  }

  function show(message, error = false) {
    status.textContent = message;
    status.toggleAttribute('data-error', error);
    status.hidden = !message;
  }

  function reset() {
    requestNumber += 1;
    appliedCode = '';
    reviewedTotal.value = '';
    applyButton.disabled = false;
    show('');
    display(subtotal);
  }

  async function apply() {
    const code = input.value.trim();
    if (!code) { reset(); return; }
    const current = ++requestNumber;
    show('Checking coupon…');
    applyButton.disabled = true;
    try {
      const response = await fetch(coupon.dataset.couponUrl, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-CSRFToken': form.querySelector('[name=csrf_token]').value,
        },
        body: JSON.stringify({
          kind: coupon.dataset.couponKind,
          id: coupon.dataset.couponId ? Number(coupon.dataset.couponId) : undefined,
          email: form.querySelector('[name=email]')?.value,
          code,
        }),
      });
      const quote = await response.json();
      if (current !== requestNumber) return;
      if (!response.ok) throw new Error(quote.error || 'This coupon could not be checked.');
      appliedCode = quote.code;
      input.value = appliedCode;
      reviewedTotal.value = quote.total_cents;
      display(quote.total_cents, quote.discount_cents);
      show(`${quote.code} applied`);
    } catch (error) {
      if (current !== requestNumber) return;
      reset();
      show(error instanceof SyntaxError ? 'This coupon could not be checked.' : error.message, true);
    } finally {
      if (current === requestNumber) applyButton.disabled = false;
    }
  }

  input.addEventListener('input', reset);
  form.querySelector('[name=email]')?.addEventListener('input', reset);
  input.addEventListener('keydown', event => {
    if (event.key === 'Enter') { event.preventDefault(); void apply(); }
  });
  applyButton.addEventListener('click', apply);
  form.addEventListener('submit', event => {
    if (input.value.trim() && input.value !== appliedCode) {
      event.preventDefault();
      event.stopImmediatePropagation();
      void apply();
    }
  }, true);
})();
