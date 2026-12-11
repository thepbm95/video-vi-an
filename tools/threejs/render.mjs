// usage: node render.mjs <spec.json>
// Renders one effect to a numbered frame sequence (f0001.jpg / f0001.png). The Python service
// (vian_studio.rendering.threejs.stage) writes the spec, runs this, then encodes the frames.
//
// spec = { effect, params, frames, width, height, format: 'jpeg'|'png', workDir, framesDir,
//          mode: 'auto'|'gpu'|'software', browserPath? }
// - effect must match /^[a-z0-9-]+$/ and name a file in page/effects (checked here and again in the page)
// - params is data only; the page can read files only below /work/ (workDir) and /assets/
// stdout: one JSON line {ok:true, frames, software, renderer, avgMs, totalMs}; failure: message on
// stderr, exit code 1.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const EFFECT_NAME = /^[a-z0-9-]+$/;
const MODES = new Set(['auto', 'gpu', 'software']);

function fail(message) {
  console.error(message);
  process.exit(1);
}

function readSpec(file) {
  let spec;
  try { spec = JSON.parse(fs.readFileSync(file, 'utf8')); } catch (e) { fail('bad spec: ' + e.message); }
  if (typeof spec.effect !== 'string' || !EFFECT_NAME.test(spec.effect)) fail('bad effect name');
  if (!fs.existsSync(path.join(HERE, 'page', 'effects', spec.effect + '.js'))) fail('unknown effect');
  for (const k of ['frames', 'width', 'height']) if (!Number.isInteger(spec[k]) || spec[k] < 1) fail('bad ' + k);
  if (spec.frames > 2000 || spec.width > 4096 || spec.height > 4096) fail('too large');
  if (!['jpeg', 'png'].includes(spec.format)) fail('bad format');
  if (!MODES.has(spec.mode)) fail('bad mode');
  if (typeof spec.workDir !== 'string' || !fs.statSync(spec.workDir, { throwIfNoEntry: false })?.isDirectory()) fail('bad workDir');
  if (typeof spec.framesDir !== 'string' || !spec.framesDir) fail('bad framesDir');
  if (spec.params === null || typeof spec.params !== 'object' || Array.isArray(spec.params)) fail('bad params');
  return spec;
}

async function renderWith(spec, gpu, { startServer, launch, renderSequence }) {
  const { server, port } = await startServer(spec.workDir);
  let browser;
  try {
    browser = await launch({ gpu, executablePath: spec.browserPath || undefined });
    const r = await renderSequence({ effect: spec.effect, params: spec.params, outDir: spec.framesDir, frames: spec.frames,
      W: spec.width, H: spec.height, gpu, format: spec.format, browser, port });
    return r;
  } finally {
    if (browser) await browser.close().catch(() => {});
    server.close();
  }
}

const spec = readSpec(process.argv[2]);
// playwright-core and three are loaded only after the spec passed the checks above.
const driver = await import('./lib/stage-driver.mjs');
let r, software = spec.mode === 'software';
try {
  r = await renderWith(spec, spec.mode !== 'software', driver);
} catch (e) {
  if (spec.mode !== 'auto') fail('render failed: ' + String(e.message || e).slice(0, 400));
  software = true; // no usable GPU: fall back to the software renderer (slower)
  try { r = await renderWith(spec, false, driver); } catch (e2) { fail('render failed: ' + String(e2.message || e2).slice(0, 400)); }
}
const renderer = String(r.info.renderer || 'n/a');
if (/swiftshader|software/i.test(renderer)) software = true;
console.log(JSON.stringify({ ok: true, frames: r.frames, software, renderer, avgMs: r.avgMs, totalMs: r.totalMs }));
