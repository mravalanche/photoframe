(() => {
  const dialog = document.getElementById('photo-hold-dialog');
  const form = dialog.querySelector('form[action="/photo/hold"]');
  const duration = form.elements.duration;
  const error = document.getElementById('photo-hold-error');

  function showDuration() {
    const custom = duration.value === 'custom';
    document.getElementById('photo-hold-custom').hidden = !custom;
    form.elements.resume_at.disabled = !custom;
    form.elements.resume_at.required = custom;
    error.textContent = '';
  }

  // The trigger can be replaced by a status poll while the dialog is open.
  document.addEventListener('click', event => {
    const trigger = event.target.closest('[data-hold-revision]');
    if (!trigger) return;
    form.reset();
    form.elements.revision.value = trigger.dataset.holdRevision;
    form.elements.timezone.value = trigger.dataset.timezone;
    document.getElementById('photo-hold-zone').textContent = 'Frame time · ' + trigger.dataset.timezone;
    showDuration();
    dialog.showModal();
  });
  duration.addEventListener('change', showDuration);

  function focusAction() {
    const action = document.getElementById('photo-hold-action') || document.getElementById('frame-status');
    action?.focus({ preventScroll: true });
  }
  dialog.addEventListener('close', focusAction);
  document.addEventListener('photoHoldChanged', () => {
    if (dialog.open) dialog.close();
    else focusAction();
  });
  function showFailure(event) {
    if (event.detail.elt === form) {
      error.textContent = 'Could not pause rotation. Check the frame and try again.';
    } else if (event.detail.elt?.matches('form[action="/photo/resume"]')) {
      const alert = document.getElementById('photo-resume-error');
      if (alert) alert.textContent = 'Could not resume rotation. Check the frame and try again.';
    }
  }
  ['htmx:responseError', 'htmx:sendError', 'htmx:timeout'].forEach(name => {
    document.addEventListener(name, showFailure);
  });
})();
