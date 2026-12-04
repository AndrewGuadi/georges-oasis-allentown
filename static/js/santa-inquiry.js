(() => {
  const trigger = document.getElementById('santa-inquiry-trigger');
  const dialog = document.getElementById('santa-dialog');
  if (!trigger || typeof dialog?.showModal !== 'function') return;

  // Without dialog support or JavaScript, the same form stays on the page.
  dialog.removeAttribute('open');
  const close = dialog.querySelector('.santa-close');
  close.hidden = false;
  trigger.setAttribute('aria-haspopup', 'dialog');
  trigger.setAttribute('aria-controls', dialog.id);

  function openInquiry() {
    if (dialog.open || document.querySelector('dialog:modal')) return;
    dialog.showModal();
    const invalid = dialog.querySelector('[aria-invalid="true"]');
    (invalid || close).focus();
  }

  trigger.addEventListener('click', event => {
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    openInquiry();
  });
  close.addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', () => trigger.focus());

  if (dialog.querySelector('.santa-error') || window.location.hash === '#santa-inquiry') {
    openInquiry();
  }
})();
