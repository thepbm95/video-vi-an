// Vo kinh: clip A is a sheet of glass; a Voronoi crack pattern spreads from the impact point, the shards
// (real 3D slabs, Phong specular from a moving light) fly toward the camera and reveal clip B.
import * as THREE from 'three';
import { Seq, fitCamera, ease, clamp01 } from '../common.js';
import { mulberry32 } from '../stage.js';

export const meta = { alpha: false };
const T = 6; // slab thickness, world px (K4-3d: a thin edge, was 16)

function clip(poly, nx, ny, d) { // keep points with nx*x+ny*y <= d
  const out = [];
  for (let k = 0; k < poly.length; k++) {
    const a = poly[k], b = poly[(k + 1) % poly.length];
    const da = nx * a[0] + ny * a[1] - d, db = nx * b[0] + ny * b[1] - d;
    if (da <= 0) out.push(a);
    if ((da < 0 && db > 0) || (da > 0 && db < 0)) { const t = da / (da - db); out.push([a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]); }
  }
  return out;
}

export async function setup(ctx) {
  const { W, H, params: p } = ctx;
  const rnd = mulberry32(p.seed || 7);
  ctx.A = new Seq(ctx, p.aDir, p.aCount); ctx.B = new Seq(ctx, p.bDir, p.bCount);
  const { cam, z: cz } = fitCamera(W, H, 40); ctx.cam = cam; ctx.cz = cz;
  const scene = ctx.scene = new THREE.Scene();
  const impact = new THREE.Vector2(p.impactX ?? 40, p.impactY ?? 150);
  // seeds: dense near the impact, sparse at the edges
  const seeds = [[impact.x, impact.y]];
  // radial cracks + a ring round the impact: a few seeds on a close circle (K4-3d; round 2: 10, pow 1.6), then the rest dense near the centre
  for (let k = 0; k < 10; k++) {
    const ang = (k / 10) * Math.PI * 2 + rnd() * 0.3, r = 110 + rnd() * 80;
    seeds.push([impact.x + Math.cos(ang) * r, impact.y + Math.sin(ang) * r]);
  }
  for (let k = 0; k < 110; k++) {
    const ang = rnd() * Math.PI * 2, r = Math.pow(rnd(), 1.6) * 1250 + 40;
    const s = [impact.x + Math.cos(ang) * r * 0.75, impact.y + Math.sin(ang) * r];
    if (Math.abs(s[0]) < W / 2 + 160 && Math.abs(s[1]) < H / 2 + 160) seeds.push(s);
  }
  // materials
  ctx.front = new THREE.MeshPhongMaterial({ color: 0x000000, emissive: 0xffffff, emissiveIntensity: 1, specular: 0x555555, shininess: 240, toneMapped: false });
  // thin cold glass edge: dark, clear, catches the light sharply (K4-3d; was a dull blue-grey at 0.55)
  const glass = new THREE.MeshPhongMaterial({ color: 0x4a5e6b, emissive: 0x1e2c36, emissiveIntensity: 0.35, specular: 0xdde8f0, shininess: 180, transparent: true, opacity: 0.24, side: THREE.DoubleSide, depthWrite: false, toneMapped: false });
  ctx.bg = new THREE.MeshBasicMaterial({ toneMapped: false, color: 0xffffff });
  const bgScale = (cz + 500) / cz;
  const bgMesh = new THREE.Mesh(new THREE.PlaneGeometry(W * bgScale, H * bgScale), ctx.bg); bgMesh.position.z = -500; scene.add(bgMesh);
  scene.add(new THREE.AmbientLight(0xffffff, 0.5));
  ctx.light = new THREE.DirectionalLight(0xffffff, 1.1); scene.add(ctx.light); scene.add(ctx.light.target);
  ctx.shards = [];
  const maxD = Math.hypot(W, H);
  for (let s = 0; s < seeds.length; s++) {
    let poly = [[-W / 2, -H / 2], [W / 2, -H / 2], [W / 2, H / 2], [-W / 2, H / 2]];
    for (let o = 0; o < seeds.length && poly.length >= 3; o++) {
      if (o === s) continue;
      const dx = seeds[o][0] - seeds[s][0], dy = seeds[o][1] - seeds[s][1], L = Math.hypot(dx, dy);
      const mx = (seeds[o][0] + seeds[s][0]) / 2, my = (seeds[o][1] + seeds[s][1]) / 2;
      poly = clip(poly, dx / L, dy / L, (dx * mx + dy * my) / L);
    }
    if (poly.length < 3) continue;
    // irregular glass: nudge interior vertices a little
    let cx = 0, cy = 0; poly.forEach((v) => { cx += v[0]; cy += v[1]; }); cx /= poly.length; cy /= poly.length;
    const n = poly.length, pos = [], uv = [], idx = [];
    const add = (x, y, z) => { pos.push(x - cx, y - cy, z); uv.push((x + W / 2) / W, (y + H / 2) / H); return pos.length / 3 - 1; };
    // front fan
    const f0 = poly.map((v) => add(v[0], v[1], T / 2));
    for (let k = 1; k < n - 1; k++) idx.push(f0[0], f0[k], f0[k + 1]);
    const frontCount = idx.length;
    // back fan (reverse) + side quads share the glass material
    const b0 = poly.map((v) => add(v[0], v[1], -T / 2));
    for (let k = 1; k < n - 1; k++) idx.push(b0[0], b0[k + 1], b0[k]);
    for (let k = 0; k < n; k++) { const k2 = (k + 1) % n; idx.push(f0[k], b0[k], b0[k2], f0[k], b0[k2], f0[k2]); }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3)); g.setAttribute('uv', new THREE.Float32BufferAttribute(uv, 2));
    g.setIndex(idx); g.addGroup(0, frontCount, 0); g.addGroup(frontCount, idx.length - frontCount, 1); g.computeVertexNormals();
    // front/back share vertices with sides -> recompute flat normals via non-indexed copy is overkill; fix the front normals:
    const tx = (rnd() - 0.5) * 0.22, ty = (rnd() - 0.5) * 0.22, tl = Math.hypot(tx, ty, 1);
    const nrm = g.getAttribute('normal'); for (const v of f0) nrm.setXYZ(v, tx / tl, ty / tl, 1 / tl); for (const v of b0) nrm.setXYZ(v, 0, 0, -1);
    const mesh = new THREE.Mesh(g, [ctx.front, glass]);
    mesh.position.set(cx, cy, 0); scene.add(mesh);
    // crack outline
    const lp = []; for (let k = 0; k < n; k++) { const a = poly[k], b = poly[(k + 1) % n]; lp.push(a[0] - cx, a[1] - cy, T / 2 + 0.6, b[0] - cx, b[1] - cy, T / 2 + 0.6); }
    const lg = new THREE.BufferGeometry(); lg.setAttribute('position', new THREE.Float32BufferAttribute(lp, 3));
    const lm = new THREE.LineBasicMaterial({ color: 0xfff6e8, transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false, toneMapped: false });
    const lines = new THREE.LineSegments(lg, lm); mesh.add(lines);
    const d = Math.hypot(cx - impact.x, cy - impact.y) / maxD; // 0..~1
    const area = Math.abs(poly.reduce((s2, v, k) => { const w = poly[(k + 1) % n]; return s2 + v[0] * w[1] - w[0] * v[1]; }, 0)) / 2;
    const dir = new THREE.Vector2(cx - impact.x, cy - impact.y).normalize();
    ctx.shards.push({ mesh, lm, d, cx, cy, dir, side: Math.sqrt(area), small: 1 / Math.sqrt(Math.max(area, 500)) * 60,
      tCrack: p.tImpact + d * 4, tRelease: p.tImpact + 3 + d * 8 + rnd() * 2,
      vz: 1000 + rnd() * 1500 + (1 - d) * 400, vxy: 140 + rnd() * 340, w: [rnd() - 0.5, rnd() - 0.5, rnd() - 0.5] });
  }
}

export async function frame(ctx, i) {
  const { p = ctx.params, scene, cam, renderer } = { ...ctx, p: ctx.params };
  ctx.front.emissiveMap = await ctx.A.get(i);
  ctx.bg.map = await ctx.B.get(i - p.bOffset);
  ctx.bg.needsUpdate = false;
  // the front stays matt (specular <= 0.02) while it cracks; it only catches the light once the first shards are free (K4-3d)
  ctx.front.specular.setScalar(0.015 + 0.055 * ease.smooth(clamp01((i - ctx.params.tImpact - 3) / 6)));
  const lightT = i / 30;
  ctx.light.position.set(Math.cos(lightT * 1.6) * 900, 600 + Math.sin(lightT * 1.1) * 300, 1400);
  ctx.light.target.position.set(0, 0, 0);
  let freed = 0;
  for (const s of ctx.shards) {
    const tau = Math.max(0, (i - s.tRelease) / 30);
    const m = s.mesh;
    if (tau <= 0) {
      m.position.set(s.cx, s.cy, 0); m.rotation.set(0, 0, 0); m.scale.setScalar(1); m.visible = true;
      const jit = clamp01((i - s.tRelease + 5) / 5) * 0; // (held steady: any visible wobble looks like a video glitch)
      s.lm.opacity = 0.6 * ease.out(clamp01((i - s.tCrack) / 2));
    } else {
      freed++;
      // zScale (1: the spike) slows the flight toward the camera
      const z = (s.vz * tau + 6 * tau * tau * 100) * (p.zScale ?? 1);
      m.position.set(s.cx + s.dir.x * s.vxy * tau, s.cy + s.dir.y * s.vxy * tau - 500 * tau * tau, z);
      const k = 1.8 + s.small * 1.5;
      m.rotation.set(s.w[0] * k * 4 * tau, s.w[1] * k * 4 * tau, s.w[2] * k * 3 * tau);
      s.lm.opacity = 0.6 * (1 - clamp01((tau - 0.05) / 0.10)); // the crack line is gone 0.15 s after the break
      // maxPx (none: the spike): a shard never looks bigger than this on screen, it shrinks
      // instead (so none comes up to the lens as a frosted pane); tEnd: all shrink away over the
      // last 8 frames before it
      let scale = 1;
      if (p.maxPx) {
        const near = ctx.cz - z;
        scale = near <= 40 ? 0 : Math.min(1, p.maxPx / (s.side * ctx.cz / near));
      }
      if (p.tEnd) scale *= clamp01((p.tEnd - 1 - i) / 8);
      m.scale.setScalar(Math.max(scale, 1e-4));
      m.visible = scale > 0.01;
    }
  }
  const gone = freed / ctx.shards.length;
  ctx.bg.color.setScalar(0.90 + 0.10 * clamp01(gone * 1.2));
  renderer.render(scene, cam);
}
