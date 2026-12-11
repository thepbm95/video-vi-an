// The Vi An text card: one to four lines of text on a warm dark backdrop, for the "animated scenes"
// the studio makes for a missing shot (dish title, price, address, opening). The text is plain data
// from the studio (menu / restaurant details), never typed into the page; the font is the shipped
// Be Vietnam Pro (OFL, Vietnamese capable). Time comes only from the frame index.
import * as THREE from 'three';
import { fitCamera, ease, clamp01 } from '../common.js';

export const meta = { alpha: false };

const GOLD = '#e3a93c', CREAM = '#f6ecd9', MUTED = '#c9b79c', BRIGHT = '#f4c35a';
// role -> [font px, colour, line height, letter spacing px]
const ROLES = {
  brand: [44, GOLD, 1.25, 8],
  title: [124, CREAM, 1.12, 0],
  sub: [68, GOLD, 1.2, 0],
  small: [42, MUTED, 1.3, 1],
  label: [40, GOLD, 1.25, 1],   // a branch's short name: gold accent
  body: [46, CREAM, 1.3, 0],    // an address: cream
  accent: [52, BRIGHT, 1.2, 1], // the hotline: a brighter gold
};
let MAX_W = 900; // params.maxWidth narrows it (the address card keeps clear of the app's buttons)

const BG_VS = 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * viewMatrix * modelMatrix * vec4(position, 1.0); }';
const BG_FS = `varying vec2 vUv; uniform float uT, uK;
void main(){
  vec2 c = vUv - vec2(0.5, 0.46);
  float r = length(c * vec2(1.0, 0.62));
  vec3 base = mix(vec3(0.165, 0.082, 0.035), vec3(0.035, 0.016, 0.008), smoothstep(0.0, 0.78, r));
  float glow = exp(-pow(length(c - vec2(0.12 * sin(uT * 0.55), 0.06 * cos(uT * 0.4))) * 2.4, 2.0)) * 0.10;
  vec3 col = base + vec3(1.0, 0.62, 0.24) * glow;
  // light film grain (about +-2.75 levels, new every frame) so the dark gradient shows no rings
  float n = fract(sin(dot(gl_FragCoord.xy + uT * 61.0, vec2(12.9898, 78.233))) * 43758.5453);
  col += (n - 0.5) * (5.5 / 255.0);
  gl_FragColor = vec4(col * uK, 1.0);
}`;

function wrapAt(ctx2d, text, maxW) {
  const words = String(text).split(/\s+/).filter(Boolean); const out = []; let cur = '';
  for (const w of words) {
    const t = cur ? cur + ' ' + w : w;
    if (cur && ctx2d.measureText(t).width > maxW) { out.push(cur); cur = w; } else cur = t;
  }
  if (cur) out.push(cur);
  return out;
}

// Wrap in as few rows as fit, then as narrow as keeps that row count: rows come out even
// ("Gỏi cuốn / tôm thịt", never "Gỏi cuốn tôm / thịt").
function wrap(ctx2d, text, maxW) {
  const rows = wrapAt(ctx2d, text, maxW);
  if (rows.length < 2) return rows;
  let lo = maxW * 0.4, hi = maxW, best = rows;
  for (let k = 0; k < 12; k++) {
    const mid = (lo + hi) / 2, r = wrapAt(ctx2d, text, mid);
    if (r.length <= rows.length) { best = r; hi = mid; } else lo = mid;
  }
  return best;
}

function lineCanvas(text, role) {
  const [size0, color, lh, spacing] = ROLES[role] || ROLES.small;
  const cv = document.createElement('canvas'); const g = cv.getContext('2d');
  let size = size0, rows;
  for (;;) { // shrink a long text until it fits in 3 rows (never below 60 % of its size)
    g.font = `800 ${size}px VianCard`; g.letterSpacing = spacing + 'px';
    rows = wrap(g, role === 'brand' ? String(text).toUpperCase() : text, MAX_W);
    if (rows.length <= 3 || size <= size0 * 0.6) break;
    size -= 4;
  }
  const step = Math.round(size * lh), w = MAX_W + 80, h = step * rows.length + 24;
  cv.width = w; cv.height = h;
  g.font = `800 ${size}px VianCard`; g.letterSpacing = spacing + 'px'; g.textAlign = 'center'; g.textBaseline = 'middle';
  g.shadowColor = 'rgba(0,0,0,0.6)'; g.shadowBlur = 18; g.shadowOffsetY = 4;
  g.fillStyle = color;
  rows.forEach((row, k) => g.fillText(row, w / 2, 12 + step * k + step / 2));
  return { cv, w, h };
}

export async function setup(ctx) {
  const { W, H, params: p } = ctx;
  if (p.maxWidth) MAX_W = Math.min(900, Math.max(300, p.maxWidth));
  const face = new FontFace('VianCard', `url(${p.font})`); await face.load(); document.fonts.add(face);
  const { cam, z } = fitCamera(W, H, 40); ctx.cam = cam; ctx.cz = z;
  const scene = ctx.scene = new THREE.Scene();
  ctx.bg = new THREE.ShaderMaterial({ uniforms: { uT: { value: 0 }, uK: { value: 1 } }, vertexShader: BG_VS, fragmentShader: BG_FS, depthWrite: false });
  const bgm = new THREE.Mesh(new THREE.PlaneGeometry(W, H), ctx.bg); bgm.position.z = -400; bgm.scale.setScalar((z + 400) / z); scene.add(bgm);
  // floating dust, seeded
  const rnd = ctx.rng(p.seed || 9), n = 160, arr = new Float32Array(n * 3), sz = new Float32Array(n);
  for (let k = 0; k < n; k++) { arr.set([(rnd() - 0.5) * 1500, (rnd() - 0.5) * 2400, -300 + rnd() * 500], k * 3); sz[k] = 5 + rnd() * 16; }
  const dg = new THREE.BufferGeometry(); dg.setAttribute('position', new THREE.BufferAttribute(arr, 3)); dg.setAttribute('aSz', new THREE.BufferAttribute(sz, 1));
  ctx.dust = new THREE.Points(dg, new THREE.ShaderMaterial({ transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, uniforms: { uT: { value: 0 }, uK: { value: 1 } },
    vertexShader: 'attribute float aSz; uniform float uT; varying float vA; void main(){ vec3 q = position; q.y += mod(uT * 22.0 + position.x, 2400.0) - 1200.0; q.y = mod(q.y + 1200.0, 2400.0) - 1200.0; q.x += sin(uT * 0.7 + position.y * 0.01) * 18.0; gl_Position = projectionMatrix * viewMatrix * vec4(q, 1.0); gl_PointSize = aSz * 1.4; vA = 0.55; }',
    fragmentShader: 'varying float vA; uniform float uK; void main(){ float d = length(gl_PointCoord - 0.5); float a = smoothstep(0.5, 0.0, d); a *= a * vA * uK; gl_FragColor = vec4(vec3(1.0, 0.72, 0.4) * a, a); }' }));
  ctx.dust.frustumCulled = false; scene.add(ctx.dust);
  // text lines stacked around the middle of the frame
  ctx.holder = new THREE.Group(); scene.add(ctx.holder);
  const items = []; let total = 0; const GAP = 34;
  for (const line of p.lines) {
    const { cv, w, h } = lineCanvas(line.text, line.role);
    const tex = new THREE.CanvasTexture(cv); tex.colorSpace = THREE.SRGBColorSpace; tex.minFilter = THREE.LinearFilter; tex.generateMipmaps = false;
    const mat = new THREE.MeshBasicMaterial({ map: tex, transparent: true, toneMapped: false, depthWrite: false, opacity: 0 });
    const mesh = new THREE.Mesh(new THREE.PlaneGeometry(w, h), mat);
    items.push({ mesh, mat, h }); total += h + GAP;
  }
  total -= GAP; let y = total / 2 + 60;
  items.forEach((it) => { it.y = y - it.h / 2; y -= it.h + GAP; it.mesh.position.set(0, it.y, 0); ctx.holder.add(it.mesh); });
  ctx.items = items;
  const lineMat = new THREE.MeshBasicMaterial({ color: 0xe3a93c, toneMapped: false, transparent: true, depthWrite: false });
  ctx.rules = [total / 2 + 60 + 70, -total / 2 + 60 - 70].map((yy) => { const m = new THREE.Mesh(new THREE.PlaneGeometry(420, 4), lineMat.clone()); m.position.set(0, yy, 0); ctx.holder.add(m); return m; });
}

export async function frame(ctx, i) {
  const N = ctx.params.frames, fade = 8;
  const out = 1 - ease.smooth(clamp01((i - (N - fade)) / fade));
  ctx.bg.uniforms.uT.value = i / 30; ctx.bg.uniforms.uK.value = out;
  ctx.dust.material.uniforms.uT.value = i / 30; ctx.dust.material.uniforms.uK.value = out;
  ctx.items.forEach((it, k) => {
    const t = clamp01((i - 6 - k * 7) / 20), e = ease.out(t);
    it.mat.opacity = e * out;
    it.mesh.position.y = it.y - (1 - e) * 46; it.mesh.position.z = (1 - e) * -120;
  });
  ctx.rules.forEach((m, k) => {
    const t = clamp01((i - 2 - k * 5) / 22); m.scale.x = Math.max(0.001, ease.out(t)); m.material.opacity = out * (t > 0 ? 1 : 0);
  });
  ctx.holder.rotation.y = Math.sin(i * 0.035) * 0.05; ctx.holder.rotation.x = Math.sin(i * 0.027) * 0.02;
  ctx.cam.position.z = ctx.cz - 70 * ease.smooth(clamp01(i / N)); ctx.cam.lookAt(0, 0, 0);
  ctx.renderer.render(ctx.scene, ctx.cam);
}
