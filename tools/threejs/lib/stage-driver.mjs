// Driver: tiny local static server + headless Chromium (playwright-core) that renders an effect
// frame by frame. Everything is local (127.0.0.1), no network, effect name is whitelisted.
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const ROOT = path.resolve(HERE, '..');
const MIME = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.json': 'application/json',
  '.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.glsl': 'text/plain', '.ttf': 'font/ttf' };

export function startServer(workDir) {
  const mounts = [
    ['/three/', path.join(ROOT, 'node_modules', 'three')],
    ['/work/', workDir],
    ['/assets/', path.join(ROOT, 'assets')],
    ['/', path.join(ROOT, 'page')],
  ];
  const server = http.createServer((req, res) => {
    try {
      if (req.method !== 'GET') { res.writeHead(405).end(); return; }
      const url = decodeURIComponent(new URL(req.url, 'http://x').pathname);
      for (const [prefix, dir] of mounts) {
        if (!url.startsWith(prefix)) continue;
        const rel = url.slice(prefix.length) || 'stage.html';
        const full = path.resolve(dir, rel);
        if (!full.startsWith(path.resolve(dir) + path.sep) && full !== path.resolve(dir)) { res.writeHead(403).end(); return; }
        if (!fs.existsSync(full) || fs.statSync(full).isDirectory()) continue;
        res.writeHead(200, { 'Content-Type': MIME[path.extname(full).toLowerCase()] || 'application/octet-stream', 'Cache-Control': 'no-store' });
        fs.createReadStream(full).pipe(res);
        return;
      }
      res.writeHead(404).end();
    } catch { res.writeHead(500).end(); }
  });
  return new Promise((resolve) => server.listen(0, '127.0.0.1', () => resolve({ server, port: server.address().port })));
}

export const GPU_ARGS = ['--use-angle=d3d11', '--enable-gpu', '--ignore-gpu-blocklist', '--enable-webgl',
  '--disable-gpu-sandbox', '--use-gl=angle', '--enable-unsafe-swiftshader=false'];
export const SOFT_ARGS = ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', '--ignore-gpu-blocklist'];

// Headless, no window ever. Without `executablePath` playwright-core resolves its cached
// chromium_headless_shell; nothing is downloaded here.
export async function launch({ gpu = true, executablePath } = {}) {
  const args = gpu ? GPU_ARGS : SOFT_ARGS;
  return chromium.launch({ headless: true, args: [...args, '--hide-scrollbars', '--mute-audio'], ...(executablePath ? { executablePath } : {}) });
}

export async function openStage(browser, port, W, H) {
  const ctx = await browser.newContext({ viewport: { width: W, height: H }, deviceScaleFactor: 1, offline: false });
  const page = await ctx.newPage();
  page.on('console', (m) => { if (m.type() === 'error' || m.type() === 'warning') console.log('[page]', m.type(), m.text().slice(0, 300)); });
  page.on('pageerror', (e) => console.log('[pageerror]', String(e).slice(0, 500)));
  await page.goto(`http://127.0.0.1:${port}/stage.html`);
  await page.waitForFunction(() => window.stageReady === true, null, { timeout: 30000 });
  return { page, ctx };
}

// Render an effect to a frame sequence. effect = module name in page/effects, params = JSON (data only)
export async function renderSequence({ effect, params, outDir, frames, W = 1080, H = 1920, gpu = true, format = 'jpeg', browser, port, label }) {
  fs.mkdirSync(outDir, { recursive: true });
  const t0 = Date.now();
  const { page, ctx } = await openStage(browser, port, W, H);
  const info = await page.evaluate(({ effect, params, W, H, format }) => window.stage.init(effect, params, W, H, format), { effect, params, W, H, format });
  const tInit = Date.now() - t0;
  const ext = format === 'png' ? 'png' : 'jpg';
  const times = [];
  for (let i = 0; i < frames; i++) {
    const t = Date.now();
    const b64 = await page.evaluate((i) => window.stage.frame(i), i);
    fs.writeFileSync(path.join(outDir, `f${String(i + 1).padStart(4, '0')}.${ext}`), Buffer.from(b64, 'base64'));
    times.push(Date.now() - t);
  }
  await ctx.close();
  const total = Date.now() - t0;
  const avg = times.reduce((a, b) => a + b, 0) / times.length;
  return { label: label || effect, info, frames, initMs: tInit, avgMs: Math.round(avg), totalMs: total, firstMs: times[0] };
}
