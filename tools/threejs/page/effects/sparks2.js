// Tia lua (v2, physically plausible): sparks/embers are emitted ONLY from real flame pixels detected in the
// source clip (motion.py "fire" mask), rate follows flame size x stir/toss energy. Small, few, short-lived,
// warm orange, plus a faint heat glow at the flame centroid. Additive on black (screen-blended later).
import * as THREE from 'three';
import { fitCamera } from '../common.js';

export const meta = { alpha: false };

const VS = `
attribute vec3 iPos; attribute vec2 iVel; attribute vec3 iPar;
varying vec2 vQ; varying float vAge; varying float vKind; varying float vSeed;
void main(){
  float age = iPar.x, size = iPar.y, kind = iPar.z;
  vec2 dir = normalize(iVel + vec2(1e-4)); float sp = length(iVel);
  float len = kind < 0.5 ? size * (1.0 + sp * 0.9) : size;
  float wid = kind < 0.5 ? size * 0.42 : size;
  vec2 perp = vec2(-dir.y, dir.x);
  vec2 off = kind < 0.5 ? dir * position.x * len + perp * position.y * wid : position.xy * size;
  vec3 wp = vec3(iPos.xy + off, iPos.z);
  vQ = position.xy * 2.0; vAge = age; vKind = kind; vSeed = fract(iPos.x * 0.013 + iPos.y * 0.007);
  gl_Position = projectionMatrix * viewMatrix * vec4(wp, 1.0);
}`;
const FS = `
varying vec2 vQ; varying float vAge; varying float vKind; varying float vSeed;
vec3 ramp(float a){ vec3 c0 = vec3(1.0, 0.80, 0.38), c1 = vec3(1.0, 0.50, 0.12), c2 = vec3(0.62, 0.13, 0.03);
  return a < 0.45 ? mix(c0, c1, a / 0.45) : mix(c1, c2, (a - 0.45) / 0.55); }
void main(){
  float fade = pow(1.0 - vAge, 1.3);
  float v;
  if (vKind < 0.5) { float along = vQ.x * 0.5 + 0.5; v = exp(-vQ.y * vQ.y * 5.0) * smoothstep(0.0, 0.85, along) * (0.45 + 0.8 * along); }
  else { float r = length(vQ); v = exp(-r * r * 3.4) * (0.7 + 0.3 * sin(vAge * 38.0 + vSeed * 50.0)); }
  vec3 col = ramp(clamp(vAge, 0.0, 1.0)) * v * fade * (vKind < 0.5 ? 1.15 : 0.8);
  gl_FragColor = vec4(col, 1.0);
#include <colorspace_fragment>
}`;
const GLOW = `uniform float uI; varying vec2 vUv; void main(){ vec2 q = vUv * 2.0 - 1.0; float a = exp(-dot(q, q) * 3.0);
  gl_FragColor = vec4(vec3(1.0, 0.45, 0.10) * a * uI, 1.0);
#include <colorspace_fragment>
}`;

export async function setup(ctx) {
  const { W, H, params: p } = ctx;
  ctx.mo = (await ctx.json(p.motion)).frames; const N = ctx.mo.length;
  const rnd = ctx.rng(p.seed || 3);
  // smoothed flame strength (1-frame box) and centroid
  const fe = ctx.mo.map((m) => Math.min(1, (m.fire || 0) / (p.fireRef || 0.045)));
  ctx.fe = fe.map((v, i) => (v + (fe[i - 1] ?? v) + (fe[i + 1] ?? v)) / 3);
  ctx.fcen = []; let last = [0.5, 0.5];
  for (const m of ctx.mo) { if (m.fc) last = m.fc; ctx.fcen.push({ x: (last[0] - 0.5) * W, y: (0.5 - last[1]) * H }); }
  const pts = [];
  for (let f = 0; f < N; f++) {
    const m = ctx.mo[f], pp = m.fpts || [];
    if (!pp.length) continue;
    const rate = ctx.fe[f] * (0.35 + 0.65 * m.energy) * (p.rate ?? 9);
    const cnt = Math.floor(rate) + (rnd() < rate % 1 ? 1 : 0);
    for (let k = 0; k < cnt; k++) {
      const q = pp[Math.floor(rnd() * pp.length)];
      const a = Math.PI / 2 + (rnd() - 0.5) * 1.7, sp = 240 + rnd() * 460;
      pts.push({ b: f, kind: 0, x: (q[0] - 0.5) * W, y: (0.5 - q[1]) * H, z: (rnd() - 0.5) * 200, vx: Math.cos(a) * sp + m.vx * W * 0.1, vy: Math.sin(a) * sp, vz: (rnd() - 0.4) * 300,
        life: 8 + rnd() * 11, size: 9 + rnd() * 11, gy: 1100 });
    }
    if (rnd() < ctx.fe[f] * 0.5) { const q = pp[Math.floor(rnd() * pp.length)];
      pts.push({ b: f, kind: 1, x: (q[0] - 0.5) * W, y: (0.5 - q[1]) * H, z: (rnd() - 0.5) * 300, vx: (rnd() - 0.5) * 120, vy: 80 + rnd() * 160, vz: 0, life: 26 + rnd() * 30, size: 4.5 + rnd() * 4, gy: -60 }); }
  }
  ctx.pts = pts;
  const { cam } = fitCamera(W, H, 40); ctx.cam = cam;
  ctx.scene = new THREE.Scene();
  const max = Math.max(1, pts.length), base = new THREE.PlaneGeometry(1, 1);
  const ig = new THREE.InstancedBufferGeometry(); ig.index = base.index; ig.setAttribute('position', base.getAttribute('position'));
  ctx.aPos = new THREE.InstancedBufferAttribute(new Float32Array(max * 3), 3).setUsage(THREE.DynamicDrawUsage);
  ctx.aVel = new THREE.InstancedBufferAttribute(new Float32Array(max * 2), 2).setUsage(THREE.DynamicDrawUsage);
  ctx.aPar = new THREE.InstancedBufferAttribute(new Float32Array(max * 3), 3).setUsage(THREE.DynamicDrawUsage);
  ig.setAttribute('iPos', ctx.aPos); ig.setAttribute('iVel', ctx.aVel); ig.setAttribute('iPar', ctx.aPar); ig.instanceCount = 0;
  const mesh = new THREE.Mesh(ig, new THREE.ShaderMaterial({ vertexShader: VS, fragmentShader: FS, blending: THREE.AdditiveBlending, transparent: true, depthWrite: false, depthTest: false }));
  mesh.frustumCulled = false; ctx.ig = ig; ctx.scene.add(mesh);
  ctx.gm = new THREE.ShaderMaterial({ vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * viewMatrix * modelMatrix * vec4(position, 1.0); }',
    fragmentShader: GLOW, uniforms: { uI: { value: 0 } }, blending: THREE.AdditiveBlending, transparent: true, depthWrite: false, depthTest: false });
  ctx.glow = new THREE.Mesh(new THREE.PlaneGeometry(760, 760), ctx.gm); ctx.scene.add(ctx.glow);
}

export async function frame(ctx, i) {
  const N = ctx.mo.length, f = Math.min(i, N - 1);
  let n = 0; const pos = ctx.aPos.array, vel = ctx.aVel.array, par = ctx.aPar.array;
  for (const q of ctx.pts) {
    const tau = (i - q.b) / 30; if (tau < 0 || tau > q.life / 30) continue;
    const age = tau * 30 / q.life, drag = q.kind === 0 ? 1 : Math.exp(-tau * 0.9);
    pos[n * 3] = q.x + q.vx * tau * drag + (q.kind === 1 ? Math.sin(tau * 6 + q.b) * 10 * tau : 0);
    pos[n * 3 + 1] = q.y + q.vy * tau * drag - 0.5 * q.gy * tau * tau; pos[n * 3 + 2] = q.z + q.vz * tau;
    vel[n * 2] = q.vx * drag / 1000; vel[n * 2 + 1] = (q.vy * drag - q.gy * tau) / 1000;
    par[n * 3] = age; par[n * 3 + 1] = q.size; par[n * 3 + 2] = q.kind; n++;
  }
  ctx.ig.instanceCount = n; for (const a of [ctx.aPos, ctx.aVel, ctx.aPar]) a.needsUpdate = true;
  const c = ctx.fcen[f]; ctx.glow.position.set(c.x, c.y, 0); ctx.gm.uniforms.uI.value = (ctx.params.glow ?? 0.3) * ctx.fe[f];
  ctx.renderer.render(ctx.scene, ctx.cam);
}
