import { copyFileSync, mkdirSync } from 'node:fs';
import { resolve } from 'node:path';

const packageRoot = resolve('node_modules/maplibre-gl');
const destination = resolve('src/photoframe/static/vendor/maplibre');
mkdirSync(destination, { recursive: true });

for (const filename of ['maplibre-gl.mjs', 'maplibre-gl-worker.mjs', 'maplibre-gl.css']) {
  copyFileSync(resolve(packageRoot, 'dist', filename), resolve(destination, filename));
}
copyFileSync(resolve(packageRoot, 'LICENSE.txt'), resolve(destination, 'LICENSE.txt'));
