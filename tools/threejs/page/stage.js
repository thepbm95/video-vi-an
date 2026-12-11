// Deterministic Three.js stage. Time comes ONLY from the frame index; randomness only from seeded rng().
import * as THREE from 'three';

export function mulberry32(a) { return function () { a |= 0; a = (a + 0x6D2B79F5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; }

const texCache = new Map();
function loadImage(url) {
  return new Promise((res, rej) => { const im = new Image(); im.onload = () => res(im); im.onerror = () => rej(new Error('load ' + url)); im.src = url; });
}

const stage = {
  ctx: null, mod: null, format: 'jpeg',
  async init(effect, params, W, H, format) {
    if (!/^[a-z0-9-]+$/.test(effect)) throw new Error('bad effect name');
    const mod = await import(`/effects/${effect}.js`);
    const alpha = !!(mod.meta && mod.meta.alpha);
    const renderer = new THREE.WebGLRenderer({ antialias: true, alpha, preserveDrawingBuffer: true, premultipliedAlpha: alpha, powerPreference: 'high-performance' });
    renderer.setPixelRatio(1);
    renderer.setSize(W, H, false);
    document.body.appendChild(renderer.domElement);
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.setClearColor(0x000000, alpha ? 0 : 1);
    const gl = renderer.getContext();
    const dbg = gl.getExtension('WEBGL_debug_renderer_info');
    const info = { renderer: dbg ? gl.getParameter(dbg.UNMASKED_RENDERER_WEBGL) : 'n/a', vendor: dbg ? gl.getParameter(dbg.UNMASKED_VENDOR_WEBGL) : 'n/a', version: gl.getParameter(gl.VERSION) };
    const ctx = {
      THREE, renderer, W, H, params, fps: params.fps || 30,
      rng: (seed) => mulberry32(seed),
      async tex(url) {
        if (texCache.has(url)) return texCache.get(url);
        const im = await loadImage(url);
        const t = new THREE.Texture(im);
        t.colorSpace = THREE.SRGBColorSpace; t.minFilter = THREE.LinearFilter; t.magFilter = THREE.LinearFilter; t.generateMipmaps = false;
        t.needsUpdate = true; texCache.set(url, t); return t;
      },
      async json(url) { return (await fetch(url)).json(); },
      dropTex(url) { const t = texCache.get(url); if (t) { t.dispose(); texCache.delete(url); } },
    };
    stage.ctx = ctx; stage.mod = mod; stage.format = format;
    if (mod.setup) await mod.setup(ctx);
    return info;
  },
  async frame(i) {
    const { ctx, mod } = stage;
    await mod.frame(ctx, i);
    const c = ctx.renderer.domElement;
    ctx.renderer.getContext().finish();
    return c.toDataURL(stage.format === 'png' ? 'image/png' : 'image/jpeg', 0.95).split(',')[1];
  },
};
window.stage = stage;
window.stageReady = true;
