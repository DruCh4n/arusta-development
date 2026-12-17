// Small helpers shared by every page: toasts, busy buttons, confirmations, Rupiah inputs, HTMX errors.
(function () {
  document.addEventListener('alpine:init', () => {
    window.Alpine.data('toasts', () => ({
      items: [],
      init() {
        const f = JSON.parse(this.$el.dataset.flash || 'null');
        if (f && f.text) this.add(f.text, f.kind);
        window.addEventListener('toast', (e) => this.add(e.detail.text, e.detail.kind));
      },
      add(text, kind = 'success') {
        const m = { id: Date.now() + Math.random(), text, kind, show: true };
        this.items.push(m);
        setTimeout(() => { m.show = false; }, kind === 'error' ? 7000 : 4000);
      },
    }));
  });
  window.toast = (text, kind = 'success') => window.dispatchEvent(new CustomEvent('toast', { detail: { text, kind } }));

  // Loading state: a submitted form disables its button and shows data-busy text.
  document.addEventListener('submit', (e) => {
    const form = e.target;
    if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) { e.preventDefault(); return; }
    const btn = form.querySelector('button[type=submit], button:not([type])');
    if (btn && !btn.disabled) {
      setTimeout(() => { btn.disabled = true; if (btn.dataset.busy) btn.textContent = btn.dataset.busy; }, 0);
    }
  });

  // Rupiah formatting as you type: <input data-rupiah> shows 12.500 and posts the plain number in a hidden input.
  const fmt = (n) => n.replace(/\D/g, '').replace(/^0+(?=\d)/, '').replace(/\B(?=(\d{3})+(?!\d))/g, '.');
  document.addEventListener('input', (e) => {
    const el = e.target;
    if (!el.matches || !el.matches('input[data-rupiah]')) return;
    el.value = fmt(el.value);
    const hidden = el.form && el.form.elements[el.dataset.rupiah];
    if (hidden) hidden.value = el.value.replace(/\./g, '');
  });

  // HTMX: show server errors as a toast instead of failing silently.
  document.addEventListener('htmx:responseError', (e) => {
    const xhr = e.detail.xhr;
    window.toast(xhr.status === 403 && xhr.responseText ? xhr.responseText.slice(0, 200) : 'Error ' + xhr.status, 'error');
  });
  document.addEventListener('htmx:sendError', () => window.toast('Offline?', 'error'));
})();
