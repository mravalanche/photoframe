(() => {
  const dock = document.getElementById('activity-dock');
  if (!dock) return;
  const title = dock.querySelector('[data-activity-title]');
  const detail = dock.querySelector('[data-activity-detail]');
  const progress = dock.querySelector('progress');
  const dismiss = dock.querySelector('[data-activity-dismiss]');
  const cancel = dock.querySelector('[data-activity-cancel]');
  const contextAction = dock.querySelector('[data-context-action]');
  let contextActionHandler = null, updateState = null, contextualVisible = false;
  let cancelling = false;
  let timer, polling = false, submitting = false, trackedAlbum = null, state = null;
  let currentKey = null, refreshedAlbum = null, pendingFrame = false;
  let dismissed = null, completedAt = 0, completionKey = null, failures = 0, localError = null;
  try { dismissed = window.sessionStorage.getItem('photoframe-dismissed-activity'); } catch (_) { /* Storage may be disabled. */ }
  const terminal = phase => ['complete', 'failed', 'cancelled'].includes(phase);
  const keyOf = (kind, job) => `${kind}:${job.id || job.operation_id || job.started_at || ''}:${job.phase}`;
  const albumOperation = value => value?.album?.active ? value.album : value?.library?.active ? value.library
    : value?.album?.id === trackedAlbum ? value.album : value?.library?.id === trackedAlbum ? value.library
    : value?.album?.id ? value.album : value?.library || {};
  function show(heading, message, active, failed = false, counts = null) {
    dock.hidden = false;
    if (cancel) cancel.hidden = true;
    if (contextAction) contextAction.hidden = true;
    contextActionHandler = null;
    contextualVisible = false;
    document.body.classList.add('has-activity');
    dock.classList.toggle('border-error', failed);
    if (title.textContent !== heading) title.textContent = heading;
    if (detail.textContent !== message) detail.textContent = message;
    progress.hidden = !active;
    if (counts && counts.total > 0) {
      progress.max = counts.total;
      progress.value = counts.completed;
    } else progress.removeAttribute('value');
    dismiss.hidden = active;
  }
  function hide() { dock.hidden = true; document.body.classList.remove('has-activity'); }
  function showContext() {
    const updatesPage = document.getElementById('managed-controls');
    const phases = new Set(['queued', 'checking', 'downloading', 'staging', 'verifying', 'activating', 'restarting', 'health_check', 'rolling_back']);
    let heading, message, active = false, failed = false, counts = null, label, handler;
    if (updatesPage && (updateState?.managed || updateState?.phase === 'unavailable')) {
      if (phases.has(updateState.phase)) {
        heading = 'Update in progress'; message = updateState.message || 'The frame is preparing your update.';
        active = true; counts = {completed: updateState.progress || 0, total: 100};
        label = 'View status'; handler = () => document.getElementById('status-title')?.scrollIntoView({behavior: 'smooth', block: 'start'});
      } else if (updateState.staged_version) {
        heading = 'Ready to install'; message = `v${updateState.staged_version} is verified. Apply when you are ready to restart.`;
        label = 'Apply & restart'; handler = () => document.getElementById('apply-update')?.click();
      } else if (updateState.upgrade_available) {
        heading = 'Update available'; message = 'Download and verify it before restarting.';
        label = 'Download & verify'; handler = () => document.getElementById('stage-update')?.click();
      } else if (updateState.phase === 'unavailable') {
        heading = 'Connection interrupted'; failed = true;
        message = updateState.retry_paused ? 'Check the device, then reconnect.' : 'Waiting for Photoframe to reconnect…';
        active = !updateState.retry_paused;
        if (updateState.retry_paused) {
          label = 'Reconnect'; handler = () => document.getElementById('reconnect')?.click();
        }
      }
    }
    if (!heading) { hide(); return; }
    show(heading, message, active, failed, counts);
    contextualVisible = true;
    dismiss.hidden = true;
    if (contextAction && handler) {
      contextAction.textContent = label;
      contextAction.hidden = false;
      contextActionHandler = handler;
    }
  }
  function render() {
    if (submitting || pendingFrame) return;
    if (!state) { showContext(); return; }
    const album = albumOperation(state), frame = state.render || {};
    // A different album can replace the running job; only block double submits.
    setAlbumBusy(submitting);
    const announcement = document.querySelector('[data-album-announcement]');
    if (album.active && announcement && announcement.textContent !== 'Album change in progress. Follow the pinned status below.') {
      announcement.textContent = 'Album change in progress. Follow the pinned status below.';
    }
    let kind, job;
    if (album.active) { kind = 'album'; job = album; }
    else if (frame.active) { kind = 'frame'; job = frame; }
    else if (album.id && (album.phase === 'failed' || terminal(album.phase) && trackedAlbum === album.id)) { kind = 'album'; job = album; }
    else if (frame.phase === 'failed' || (frame.phase === 'complete' && frame.operation_id && frame.operation_id === currentRenderIntent())) { kind = 'frame'; job = frame; }
    else { if (localError) show('Album change not confirmed', localError, false, true); else showContext(); return; }
    localError = null;
    const key = keyOf(kind, job);
    currentKey = key;
    if (key === dismissed) { showContext(); return; }
    if (job.phase === 'complete') {
      if (completionKey !== key) { completionKey = key; completedAt = job.finished_at ? Date.parse(job.finished_at) : Date.now(); }
      if (Date.now() - completedAt > 8000) { showContext(); return; }
    }
    const multi = job.album_ids?.length > 1;
    const headings = kind === 'album' ? {
      loading: multi ? 'Loading albums' : 'Loading album', checking: 'Preparing photos',
      saving: multi ? 'Saving albums' : 'Saving album',
      waiting: 'Waiting to load album', cancelling: 'Cancelling album loading',
      complete: multi ? 'Albums ready' : 'Album ready', failed: 'Album change failed', cancelled: 'Album loading cancelled',
    } : {preparing:'Preparing photo', sending:'Sending to frame', waiting:'Refreshing e-ink display', complete:'Frame updated', failed:'Frame update failed'};
    let message = job.message || (kind === 'album' ? job.album_name || 'Preparing your album…' : 'Please wait while the frame updates.');
    if (kind === 'album' && job.phase === 'checking' && job.total != null) message = `${job.completed} of ${job.total} photos ready. ${job.album_name || ''}`;
    if (kind === 'frame' && job.phase === 'waiting') message = 'Waiting for the display to finish. E-ink refreshes can take a minute.';
    show(headings[job.phase] || 'Working…', message, job.active, job.phase === 'failed', kind === 'album' && job.phase === 'checking' ? job : null);
    if (cancel) {
      cancel.hidden = kind !== 'album' || !job.active || !job.cancellable;
      cancel.disabled = cancelling;
    }
  }
  async function refreshWorkspace(album) {
    // A job started on another page must not replace a Settings form or its edits.
    if (document.body.dataset?.page === 'settings') return;
    const panel = document.querySelector('[data-settings-panel="album"] > summary');
    const top = panel?.getBoundingClientRect().top;
    const headers = {};
    headers['X-Photoframe-View'] = document.body.dataset?.page === 'photos' ? 'photos' : 'frame';
    if (headers['X-Photoframe-View'] === 'photos') headers['HX-Current-URL'] = window.location.href;
    const intent = currentRenderIntent();
    if (intent) headers['X-Photoframe-Render-Intent'] = intent;
    const response = await fetch('/partials/workspace', {headers, cache:'no-store', signal:AbortSignal.timeout(10000)});
    if (!response.ok) throw new Error('Workspace refresh unavailable');
    const html = await response.text();
    const restoreFocus = document.activeElement?.closest('#album-settings, [data-activity-cancel]')
      || (document.activeElement === document.body && panel?.parentElement.open);
    if (panel && album.phase === 'cancelled' && pendingAlbumSelection
        && JSON.stringify(pendingAlbumSelection.ids) === JSON.stringify(album.album_ids)) {
      pendingAlbumSelection = null;
    }
    htmx.swap('#workspace', html, {swapStyle:'outerHTML'});
    const next = document.querySelector('[data-settings-panel="album"] > summary');
    if (next && Number.isFinite(top)) window.scrollBy(0, next.getBoundingClientRect().top - top);
    if (album.phase !== 'complete' && album.message) announceAlbum(album.message);
    if (restoreFocus) {
      const target = document.querySelector('[data-album-count]') || next;
      target?.focus({preventScroll: true});
      target?.scrollIntoView({block: 'nearest'});
    }
  }
  async function poll() {
    clearTimeout(timer);
    if (polling) return;
    polling = true;
    try {
      const response = await fetch('/api/activity', {cache:'no-store', signal:AbortSignal.timeout(10000)});
      if (!response.ok) throw new Error('Unavailable');
      const next = await response.json();
      failures = 0;
      const album = albumOperation(next);
      if (album.active) trackedAlbum = album.id;
      const finished = trackedAlbum && album.id === trackedAlbum && terminal(album.phase)
        && refreshedAlbum !== `${album.id}:${album.phase}`;
      state = next;
      render();
      if (finished) {
        await refreshWorkspace(album);
        refreshedAlbum = `${album.id}:${album.phase}`;
      }
    } catch (_) {
      failures++;
      if (!dock.hidden || submitting) show('Connection interrupted', 'Reconnecting to check progress. The frame may still be working.', true);
    } finally {
      polling = false;
      timer = setTimeout(poll, failures ? Math.min(15000, failures * 2000) : albumOperation(state).active || state?.render?.active || (!dock.hidden && !contextualVisible) ? 1000 : 5000);
    }
  }
  cancel?.addEventListener('click', async () => {
    const job = albumOperation(state);
    if (!job.active || !job.cancellable || cancelling) return;
    cancelling = true; cancel.disabled = true;
    try {
      const response = await fetch('/api/album/cancel', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({id:job.id}), signal:AbortSignal.timeout(15000)});
      if (!response.ok) throw new Error('Cancellation could not be confirmed. Please check the current status and try again.');
    } catch (error) { localError = error.message; show('Cancellation not confirmed', error.message, false, true); }
    finally { cancelling = false; await poll(); }
  });
  dismiss.addEventListener('click', () => {
    dismissed = currentKey;
    localError = null;
    try { if (dismissed) window.sessionStorage.setItem('photoframe-dismissed-activity', dismissed); } catch (_) { /* Storage may be disabled. */ }
    hide();
  });
  contextAction?.addEventListener('click', () => contextActionHandler?.());
  document.addEventListener('photoframe:update-status', event => { updateState = event.detail; render(); });
  document.addEventListener('submit', async event => {
    const form = event.target.closest?.('[data-album-confirm-form], [data-album-refresh-form]');
    if (!form) return;
    event.preventDefault(); event.stopImmediatePropagation();
    if (submitting) return;
    submitting = true; localError = null; setAlbumBusy(true);
    announceAlbum('Album change in progress. Follow the pinned status below.');
    show('Starting album change', 'Loading the album. Your current frame stays visible.', true);
    try {
      const selection = form.hasAttribute?.('data-album-confirm-form');
      const payload = selection ? {album_ids: new FormData(form).getAll('album_id')} : {};
      const response = await fetch(selection ? '/api/album/select' : '/api/album/refresh', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload), signal: AbortSignal.timeout(15000),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.message || result.detail || 'Unable to start the album change.');
      trackedAlbum = result.id || result.album?.id;
      state = null;
    } catch (error) { localError = error.message; announceAlbum(error.message); show('Album change not confirmed', `${error.message} Reconnecting to check whether it started.`, false, true); }
    finally { submitting = false; await poll(); }
  }, true);
  document.addEventListener('htmx:afterSwap', render);
  document.addEventListener('htmx:beforeRequest', event => {
    const path = event.detail.requestConfig?.path?.split('?', 1)[0];
    if (['/render/start', '/photo/next'].includes(path)) {
      pendingFrame = true;
      show('Preparing photo', 'Getting the photo ready for the frame…', true);
    }
  });
  document.addEventListener('htmx:afterRequest', event => {
    const path = event.detail.requestConfig?.path?.split('?', 1)[0];
    if (['/render/start', '/photo/next'].includes(path)) {
      pendingFrame = false;
      document.querySelectorAll('.notification-stack .notice.success').forEach(notice => dismissNotice(notice));
    }
    if (event.detail.requestConfig?.verb === 'post') poll();
  });
  document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });
  poll();
})();
