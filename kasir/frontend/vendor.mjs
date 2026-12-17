// Copies the third-party browser files into app/static so the app needs no CDN.
import { cpSync, mkdirSync, readdirSync } from 'node:fs';
const S = '../app/static';
const copy = (from, to) => { mkdirSync(to.replace(/\/[^/]+$/, ''), { recursive: true }); cpSync(from, to); };
copy('node_modules/htmx.org/dist/htmx.min.js', `${S}/vendor/htmx.min.js`);
copy('node_modules/alpinejs/dist/cdn.min.js', `${S}/vendor/alpine.min.js`);
copy('node_modules/echarts/dist/echarts.min.js', `${S}/vendor/echarts.min.js`);
copy('node_modules/qrcode-generator/qrcode.js', `${S}/vendor/qrcode.js`);
for (const f of ['inter-latin-wght-normal.woff2', 'inter-latin-ext-wght-normal.woff2'])
  copy(`node_modules/@fontsource-variable/inter/files/${f}`, `${S}/fonts/${f}`);
mkdirSync(`${S}/icons`, { recursive: true });
for (const f of readdirSync('node_modules/heroicons/24/outline')) copy(`node_modules/heroicons/24/outline/${f}`, `${S}/icons/${f}`);
console.log('vendored into', S);
