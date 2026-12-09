// Dev-only: har .glb modelni 360° aylanma kadrlarga (shaffof PNG) render qiladi.
//   node render_turntables.mjs [frames=72] [size=512] [id ...]
// Natija: tools/model3d/renders_tmp/<id>/NNN.png  (keyin pack_frames.py WebP qiladi)
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import puppeteer from 'puppeteer-core';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const MODELS = process.env.MODELS_DIR ? path.resolve(process.env.MODELS_DIR) : path.resolve(HERE, '../../bot/assets/models3d');
const OUT = process.env.OUT_DIR ? path.resolve(process.env.OUT_DIR) : path.join(HERE, 'renders_tmp');
const [framesArg, sizeArg, ...only] = process.argv.slice(2);
const FRAMES = Number(framesArg || 72), SIZE = Number(sizeArg || 512), PITCH = 16;
const CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';

const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.glb': 'model/gltf-binary' };
const server = http.createServer((req, res) => {
  const u = decodeURIComponent(req.url.split('?')[0]);
  const file = u.startsWith('/models/') ? path.join(MODELS, u.slice(8)) : path.join(HERE, u);
  if (!file.startsWith(HERE) && !file.startsWith(MODELS)) { res.writeHead(403).end(); return; }
  fs.readFile(file, (err, data) => {
    if (err) { res.writeHead(404).end(); return; }
    res.writeHead(200, { 'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream' }).end(data);
  });
});
await new Promise(r => server.listen(0, '127.0.0.1', r));
const port = server.address().port;

const manifest = JSON.parse(fs.readFileSync(path.join(MODELS, 'manifest.json'), 'utf8'));
const ids = only.length ? only : manifest.models.map(m => m.id);
const browser = await puppeteer.launch({ executablePath: CHROME, headless: true,
  args: ['--use-angle=metal', '--enable-gpu', '--ignore-gpu-blocklist'] });
const page = await browser.newPage();
await page.setViewport({ width: SIZE, height: SIZE });
page.on('pageerror', e => console.error('page:', e.message));
await page.goto(`http://127.0.0.1:${port}/render.html?size=${SIZE}`);
await page.waitForFunction('window.ready === true');
for (const id of ids) {
  const t0 = Date.now();
  const info = await page.evaluate((u, p) => window.loadModel(u, p), `/models/${id}.glb`, PITCH);
  const dir = path.join(OUT, id); fs.mkdirSync(dir, { recursive: true });
  for (let i = 0; i < FRAMES; i++) {
    const url = await page.evaluate(a => window.frame(a), (i * 360) / FRAMES);
    fs.writeFileSync(path.join(dir, String(i).padStart(3, '0') + '.png'), Buffer.from(url.split(',')[1], 'base64'));
  }
  console.log(`${id}: ${FRAMES} kadr, ${info.tris} uchburchak, ${((Date.now() - t0) / 1000).toFixed(1)}s`);
}
await browser.close();
server.close();
