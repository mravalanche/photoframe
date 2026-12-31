// Preserve album and keyboard order. Only the positions of the original forms change.
(() => {
  function ratio(image) {
    const width = image.naturalWidth || Number(image.getAttribute('width'));
    const height = image.naturalHeight || Number(image.getAttribute('height'));
    // Bound extreme panoramas so their actions remain usable. object-fit: contain
    // keeps the entire image visible, including when the provider has no dimensions.
    return width > 0 && height > 0 ? Math.max(0.5, Math.min(3, width / height)) : 1;
  }

  function nextGroup(tiles, start) {
    const trio = tiles.slice(start, start + 3);
    const wide = trio.filter(tile => tile.ratio > 1);
    const tall = trio.find(tile => tile.ratio < 1);
    if (wide.length === 2 && tall) {
      // Keep a portrait at full height, flanked by the two neighbouring landscapes.
      return trio[0] === tall ? [[tall], wide] : [wide, [tall]];
    }
    return [[tiles[start]]];
  }

  function measure(columns, width, gap, maxHeight = Infinity) {
    // Each column has a common width. A stack divides its available height
    // between the photos in proportion to their individual height/width ratios.
    const ratios = columns.map(col => 1 / col.reduce((sum, tile) => sum + 1 / tile.ratio, 0));
    const inset = ratios.reduce((sum, r, j) => sum + r * (columns[j].length - 1) * gap, 0);
    const available = width - (columns.length - 1) * gap;
    const height = Math.min(maxHeight, (available + inset) / ratios.reduce((a, b) => a + b));
    const widths = ratios.map((r, j) => r * (height - (columns[j].length - 1) * gap));
    return { columns, height, widths };
  }

  function layout(gallery) {
    const width = gallery.clientWidth;
    if (!width) return;
    const gap = parseFloat(getComputedStyle(gallery).columnGap) || 0;
    const tiles = Array.from(gallery.children, form => ({
      form, ratio: ratio(form.querySelector('img')),
    }));
    const count = Math.max(2, Math.min(6, Math.floor(width / 160)));
    let y = 0;
    for (let i = 0; i < tiles.length;) {
      let row;
      while (i < tiles.length) {
        const group = nextGroup(tiles, i);
        const columns = [...(row?.columns ?? []), ...group];
        // Avoid stranding a single photo before the next portrait group.
        if (columns.length > count) {
          const lastSingle = group.length === 1 &&
            (i + 1 === tiles.length || nextGroup(tiles, i + 1).length === 2);
          if (!lastSingle) break;
        }
        const candidate = measure(columns, width, gap);
        const fits = columns.every((col, j) => candidate.widths[j] >= 92 &&
          col.every(tile => candidate.widths[j] / tile.ratio >= 72));
        if (!fits) {
          if (row) break;
          row = measure([[tiles[i++]]], width, gap);
          break;
        }
        row = candidate;
        i += group.length === 2 ? 3 : 1;
      }
      // Keep small albums and incomplete final rows from producing giant tiles.
      if (i === tiles.length && row.height > 400) row = measure(row.columns, width, gap, 400);
      let x = 0;
      row.columns.forEach((col, j) => {
        const w = row.widths[j];
        let top = y;
        for (const tile of col) {
          const h = w / tile.ratio;
          Object.assign(tile.form.style, {
            left: x + 'px', top: top + 'px', width: w + 'px', height: h + 'px',
          });
          top += h + gap;
        }
        x += w + gap;
      });
      y += row.height + gap;
    }
    gallery.style.height = Math.max(0, y - gap) + 'px';
    gallery.dataset.mosaic = 'ready';
  }

  const widths = new WeakMap();
  const pending = new Set();
  let frame;
  function queueLayout(gallery) {
    pending.add(gallery);
    if (frame) return;
    frame = requestAnimationFrame(() => {
      for (const group of pending) if (group.isConnected) layout(group);
      pending.clear();
      frame = null;
    });
  }
  const observer = new ResizeObserver(entries => {
    for (const entry of entries) {
      if (widths.get(entry.target) === entry.contentRect.width) continue;
      widths.set(entry.target, entry.contentRect.width);
      queueLayout(entry.target);
    }
  });
  let current;
  function setup() {
    const container = document.getElementById('photo-gallery');
    if (current === container) return;
    observer.disconnect();
    current = container;
    if (!container) return;
    for (const gallery of container.querySelectorAll('.pf-mosaic')) {
      gallery.addEventListener('load', event => {
        const image = event.target;
        if (image instanceof HTMLImageElement) {
          const expected = Number(image.getAttribute('width')) / Number(image.getAttribute('height'));
          if (!expected || Math.abs(ratio(image) - expected) > 0.01) queueLayout(gallery);
        }
      }, true);
      widths.set(gallery, gallery.clientWidth);
      layout(gallery);
      observer.observe(gallery);
    }
  }
  document.addEventListener('DOMContentLoaded', setup);
  document.addEventListener('htmx:afterSwap', setup);
})();
