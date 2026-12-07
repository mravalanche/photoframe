(() => {
  const dialog = document.getElementById('photo-details-dialog');
  if (!dialog) return;

  const detailsBody = dialog.querySelector('[data-photo-details-body]');
  const detailsStatus = dialog.querySelector('[data-photo-details-status]');
  const heading = dialog.querySelector('#photo-details-dialog-title');
  const tileOrigin = 'https://tiles.openfreemap.org';
  const assets = '/static/vendor/maplibre/';
  const triggerSelector = '[data-photo-details-trigger]';
  let active = null;
  let focusAfterSwap = null;
  let mapStyles;

  function frame() {
    return document.getElementById('frame-status');
  }

  function restoreFocus(revision) {
    const currentFrame = frame();
    const trigger = currentFrame?.querySelector(triggerSelector);
    const target = trigger?.dataset.photoDetailsTrigger === revision ? trigger : currentFrame;
    target?.focus({ preventScroll: true });
  }

  function detailMessage(message) {
    detailsStatus.textContent = message;
    detailsStatus.hidden = !message;
  }

  function removeMap(details) {
    clearTimeout(details.mapTimeout);
    const map = details.map;
    details.map = null;
    map?.remove();
  }

  function releaseDetails(restore) {
    const details = active;
    if (!details) return;
    active = null;
    details.request.abort();
    removeMap(details);
    detailsBody.replaceChildren();
    detailMessage('');
    if (restore) restoreFocus(details.revision);
  }

  async function openDetails(trigger) {
    if (dialog.open) return;
    releaseDetails(false);
    const currentFrame = trigger.closest('#frame-status');
    const details = {
      revision: trigger.dataset.photoDetailsTrigger,
      scope: currentFrame.dataset.displayScope,
      locationEnabled: currentFrame.dataset.showPhotoLocation === 'true',
      request: new AbortController(),
      map: null,
      mapTimeout: null,
    };
    active = details;
    detailMessage('Loading photo details…');
    heading.tabIndex = -1;
    dialog.showModal();
    heading.focus({ preventScroll: true });

    const timeout = window.setTimeout(() => details.request.abort(), 12000);
    try {
      const params = new URLSearchParams({ revision: details.revision });
      const response = await fetch(`/partials/photo-details?${params}`, {
        cache: 'no-store', signal: details.request.signal,
      });
      if (active !== details || !dialog.open) return;
      if (response.status === 409) {
        detailMessage('The frame changed. Close this dialog and open Photo details again.');
        return;
      }
      if (!response.ok) throw new Error('Photo details could not be loaded');
      const fragment = document.createElement('template');
      fragment.innerHTML = await response.text();
      if (active !== details || !dialog.open) return;
      const content = fragment.content.querySelector('[data-photo-details-content]');
      if (!content) throw new Error('Photo details missing');
      details.locationEnabled ||= Boolean(content.querySelector('[data-photo-location]'));
      detailsBody.replaceChildren(content);
      detailMessage('');
    } catch (_error) {
      if (active === details && dialog.open) detailMessage('Photo details could not be loaded.');
    } finally {
      clearTimeout(timeout);
    }
  }

  function loadMapStyles() {
    mapStyles ??= new Promise((resolve, reject) => {
      const stylesheet = document.createElement('link');
      stylesheet.rel = 'stylesheet';
      stylesheet.href = `${assets}maplibre-gl.css`;
      stylesheet.onload = resolve;
      stylesheet.onerror = () => {
        stylesheet.remove();
        mapStyles = undefined;
        reject(new Error('Map stylesheet unavailable'));
      };
      document.head.append(stylesheet);
    });
    return mapStyles;
  }

  function mapRequest(url) {
    const resource = new URL(url);
    if (resource.origin !== tileOrigin || resource.username || resource.password) {
      throw new Error('Unexpected map resource');
    }
    return { url: resource.href, referrerPolicy: 'no-referrer', credentials: 'same-origin' };
  }

  function initialZoom(MercatorCoordinate, point, center, container) {
    const projectedPoint = MercatorCoordinate.fromLngLat(point);
    const projectedCenter = MercatorCoordinate.fromLngLat(center);
    const distance = Math.max(Math.abs(projectedPoint.x - projectedCenter.x),
      Math.abs(projectedPoint.y - projectedCenter.y));
    if (distance === 0) return 10;
    const halfViewport = Math.max(1, Math.min(container.clientWidth, container.clientHeight) / 2 - 36);
    return Math.max(0, Math.min(10, Math.log2(halfViewport / (512 * distance))));
  }

  async function openMap(button) {
    const details = active;
    if (!details || button.getAttribute('aria-disabled') === 'true') return;
    const panel = button.closest('[data-photo-map-panel]');
    const container = panel.querySelector('[data-photo-map]');
    const status = panel.querySelector('[data-photo-map-status]');
    const attribution = panel.querySelector('[data-photo-map-attribution]');
    const point = [Number(panel.dataset.longitude), Number(panel.dataset.latitude)];
    const style = document.documentElement.dataset.theme === 'photoframe-dark' ? 'dark' : 'liberty';
    button.setAttribute('aria-disabled', 'true');
    status.hidden = false;
    status.textContent = 'Loading map…';
    container.setAttribute('aria-busy', 'true');

    function unavailable() {
      if (active !== details || !dialog.open) return;
      const mapHadFocus = container.contains(document.activeElement);
      removeMap(details);
      container.hidden = true;
      attribution.hidden = true;
      container.removeAttribute('aria-busy');
      button.hidden = false;
      button.removeAttribute('aria-disabled');
      button.textContent = 'Retry map';
      status.hidden = false;
      status.textContent = 'The map is unavailable. The recorded coordinates are shown above.';
      if (mapHadFocus) button.focus({ preventScroll: true });
    }

    try {
      const [maplibre] = await Promise.all([
        import(`${assets}maplibre-gl.mjs`),
        loadMapStyles(),
      ]);
      if (active !== details || !dialog.open) return;
      maplibre.setWorkerUrl(new URL(`${assets}maplibre-gl-worker.mjs`, location.href).href);
      const center = point.map(value => Math.round(value * 10) / 10);
      center[1] = Math.max(-85, Math.min(85, center[1]));
      container.hidden = false;
      attribution.hidden = false;
      const map = new maplibre.Map({
        container, center, zoom: initialZoom(maplibre.MercatorCoordinate, point, center, container),
        maxZoom: 12, style: `${tileOrigin}/styles/${style}`, transformRequest: mapRequest,
        attributionControl: false, cooperativeGestures: true,
        dragRotate: false, pitchWithRotate: false, touchPitch: false,
        locale: { 'Marker.Title': 'Recorded photo location' },
        fadeDuration: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 0 : 300,
      });
      details.map = map;
      details.mapTimeout = window.setTimeout(unavailable, 15000);
      map.addControl(new maplibre.NavigationControl({ showCompass: false }), 'top-right');
      new maplibre.Marker({ color: '#b23b34' }).setLngLat(point).addTo(map);
      map.on('error', () => {
        if (details.map === map) unavailable();
      });
      map.once('idle', () => {
        if (active !== details || details.map !== map) return;
        clearTimeout(details.mapTimeout);
        container.removeAttribute('aria-busy');
        status.textContent = 'Map loaded.';
        const focused = document.activeElement === button;
        button.hidden = true;
        if (focused) {
          map.getCanvas().focus({ preventScroll: true });
          attribution.scrollIntoView({ block: 'nearest' });
        }
      });
    } catch (_error) {
      unavailable();
    }
  }

  document.addEventListener('click', event => {
    const trigger = event.target.closest(triggerSelector);
    if (trigger) openDetails(trigger);
    const button = event.target.closest('[data-load-photo-map]');
    if (button) openMap(button);
  });
  dialog.addEventListener('close', () => {
    if (!dialog.open) releaseDetails(true);
  });
  window.addEventListener('pagehide', () => {
    releaseDetails(false);
    if (dialog.open) dialog.close();
  });
  document.addEventListener('htmx:beforeSwap', event => {
    const trigger = document.activeElement?.closest(triggerSelector);
    if (trigger && event.detail.shouldSwap && event.detail.target.contains(trigger)) {
      focusAfterSwap = trigger.dataset.photoDetailsTrigger;
    }
  });
  document.addEventListener('htmx:afterSwap', () => {
    const current = frame();
    if (active && (!current || current.dataset.displayScope !== active.scope
      || (active.locationEnabled && current.dataset.showPhotoLocation !== 'true'))) {
      dialog.close();
      releaseDetails(true);
    } else if (focusAfterSwap !== null) restoreFocus(focusAfterSwap);
    focusAfterSwap = null;
  });
})();
