(() => {
  const dialog = document.querySelector('[data-event-qr-dialog]');
  if (!dialog || typeof dialog.showModal !== 'function') return;

  const image = dialog.querySelector('[data-event-qr-image]');
  const title = dialog.querySelector('[data-event-qr-title]');
  document.querySelectorAll('[data-qr-dialog]').forEach(link => {
    link.addEventListener('click', event => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      title.textContent = link.dataset.qrDialog;
      image.src = link.href;
      dialog.showModal();
    });
  });
  dialog.addEventListener('close', () => image.removeAttribute('src'));
})();
