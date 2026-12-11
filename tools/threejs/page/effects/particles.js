// Tan thanh hat (K4-3d): a soft diagonal sweep carries the picture from A to B (a noisy edge, ~10 % of the
// frame wide, with a faint warm glow along it); a couple of thousand small round dots lift off along the
// edge as it passes, drift a little in the sweep's direction and fade. No cell grid, no dark backdrop, a
// still camera. Everything is an analytic function of the frame number (no state, no clock), so any frame
// can be rendered alone.
import * as THREE from 'three';
import { Seq, fitCamera } from '../common.js';

export const meta = { alpha: false };
const COUNT = 5000;

const COMMON = `
uniform float uFrame; uniform vec4 uT; // uT = sweep start, sweep end, (first) landing, last landing
float h21(vec2 p){ p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
float vn(vec2 p){ vec2 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(h21(i), h21(i + vec2(1.0, 0.0)), f.x), mix(h21(i + vec2(0.0, 1.0)), h21(i + vec2(1.0, 1.0)), f.x), f.y); }
float fbm(vec2 p){ float v = 0.0, a = 0.5; for (int i = 0; i < 4; i++){ v += a * vn(p); p = p * 2.03 + 9.7; a *= 0.5; } return v; }
// where the sweep reaches this point of the picture (0 at the bottom left corner .. 1 at the top right)
float edgeOf(vec2 uv){ return 0.5 * uv.x + 0.5 * uv.y + (fbm(uv * 5.0) - 0.5) * 0.12; }
// the sweep's position, from before the first edge (-0.10) to past the last (1.10)
float sweepAt(){ return mix(-0.10, 1.10, clamp((uFrame - uT.x) / max(uT.y - uT.x, 1.0), 0.0, 1.0)); }
`;

export async function setup(ctx) {
  const { W, H, params: p } = ctx;
  ctx.A = new Seq(ctx, p.aDir, p.aCount); ctx.B = new Seq(ctx, p.bDir, p.bCount);
  const { cam, z } = fitCamera(W, H, 40); ctx.cam = cam; ctx.cz = z;
  ctx.scene = new THREE.Scene();
  const T = p.t || [18, 40, 28, 50];
  const shared = { uFrame: { value: 0 }, uT: { value: new THREE.Vector4(...T) } };
  ctx.shared = shared;
  // one shader blends A into B behind the sweep edge (no holes, nothing dark behind)
  ctx.mix = new THREE.ShaderMaterial({
    uniforms: { ...shared, tA: { value: null }, tB: { value: null } },
    vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * viewMatrix * modelMatrix * vec4(position, 1.0); }',
    fragmentShader: `${COMMON} uniform sampler2D tA, tB; varying vec2 vUv;
void main(){
  float p = sweepAt(); float edge = edgeOf(vUv);
  float mask = smoothstep(p - 0.10, p + 0.10, edge); // 1 ahead of the sweep (A), 0 behind it (B)
  vec3 col = mix(texture2D(tB, vUv).rgb, texture2D(tA, vUv).rgb, mask);
  float glow = (1.0 - smoothstep(0.0, 0.10, abs(edge - p))) * smoothstep(-0.10, -0.03, p) * (1.0 - smoothstep(1.03, 1.10, p));
  col = mix(col, vec3(1.0, 0.92, 0.78), 0.06 * glow);
  gl_FragColor = vec4(col, 1.0);
#include <colorspace_fragment>
}`,
  });
  ctx.scene.add(new THREE.Mesh(new THREE.PlaneGeometry(W, H), ctx.mix));
  // dots at random places (no grid), a seed each
  const n = COUNT, uvA = new Float32Array(n * 2), seed = new Float32Array(n * 3);
  const rnd = ctx.rng(p.seed || 5);
  for (let k = 0; k < n; k++) {
    uvA[k * 2] = rnd(); uvA[k * 2 + 1] = rnd();
    seed[k * 3] = rnd(); seed[k * 3 + 1] = rnd(); seed[k * 3 + 2] = rnd();
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(new Float32Array(n * 3), 3));
  g.setAttribute('aUv', new THREE.BufferAttribute(uvA, 2)); g.setAttribute('aSeed', new THREE.BufferAttribute(seed, 3));
  g.boundingSphere = new THREE.Sphere(new THREE.Vector3(), 1e5);
  const pm = new THREE.ShaderMaterial({
    uniforms: { ...shared, tA: { value: null }, tB: { value: null }, uWH: { value: new THREE.Vector2(W, H) }, uCamZ: { value: z } },
    vertexShader: `${COMMON}
uniform sampler2D tA, tB; uniform vec2 uWH; uniform float uCamZ;
attribute vec2 aUv; attribute vec3 aSeed; varying vec3 vCol; varying float vAlpha;
void main(){
  // a dot lifts off when the sweep edge reaches it and lives 10-14 frames
  float tl = mix(uT.x, uT.y, (edgeOf(aUv) + 0.10) / 1.20);
  float life = max(uT.z - uT.x, 6.0) * (1.0 + 0.4 * aSeed.z);
  float f = (uFrame - tl) / life;
  float live = step(0.0, f) * step(f, 1.0);
  float fc = clamp(f, 0.0, 1.0);
  vec2 home = (aUv - 0.5) * uWH;
  float ang = 0.7 * (aSeed.x - 0.5) * fc; // swirl <= 0.35 rad
  float ca = cos(ang), sa = sin(ang);
  vec2 sw = vec2(ca * home.x - sa * home.y, sa * home.x + ca * home.y);
  vec2 dir = vec2(0.7071, 0.7071); // the sweep's direction
  float drift = (120.0 + 120.0 * aSeed.x) * (1.0 - (1.0 - fc) * (1.0 - fc));
  vec2 side = vec2(-dir.y, dir.x) * (aSeed.y - 0.5) * 90.0 * fc;
  vec3 pos = vec3(sw + dir * drift + side, 350.0 * aSeed.z * sin(3.14159265 * fc));
  vec4 mv = viewMatrix * vec4(pos, 1.0);
  gl_Position = projectionMatrix * mv;
  float persp = uCamZ / max(-mv.z, 50.0);
  // 55 % fine dots (4.5-7.5 px), 45 % brighter accents (8-13 px)
  float px = mix(4.5 + 3.0 * aSeed.x, 8.0 + 5.0 * aSeed.x, step(0.55, aSeed.y));
  gl_PointSize = max(px * persp * (uWH.x / 1080.0), 1.0) * live;
  vec3 a = texture2D(tA, aUv).rgb, b = texture2D(tB, aUv).rgb;
  vec3 col = mix(a, b, smoothstep(0.35, 0.8, fc));
  col = max(mix(col, vec3(1.0, 0.92, 0.78), 0.50), vec3(0.28, 0.22, 0.16)); // warmer, never dark mud
  vCol = col;
  vAlpha = live * mix(0.65, 0.85, aSeed.y) * pow(1.0 - fc, 1.4) * smoothstep(0.0, 0.12, fc);
}`,
    fragmentShader: `varying vec3 vCol; varying float vAlpha;
void main(){
  vec2 q = gl_PointCoord - 0.5;
  float a = smoothstep(0.5, 0.20, length(q)) * vAlpha; // soft round dot all its life
  if (a < 0.01) discard;
  gl_FragColor = vec4(vCol, a);
#include <colorspace_fragment>
}`, transparent: true, depthWrite: false, depthTest: false,
  });
  ctx.pm = pm; ctx.scene.add(Object.assign(new THREE.Points(g, pm), { frustumCulled: false }));
}

export async function frame(ctx, i) {
  const p = ctx.params;
  const a = await ctx.A.get(i), b = await ctx.B.get(i - p.bOffset);
  ctx.shared.uFrame.value = i;
  ctx.mix.uniforms.tA.value = a; ctx.mix.uniforms.tB.value = b;
  ctx.pm.uniforms.tA.value = a; ctx.pm.uniforms.tB.value = b;
  ctx.cam.position.z = ctx.cz; // a still camera (no zoom)
  ctx.cam.lookAt(0, 0, 0);
  ctx.pm.uniforms.uCamZ.value = ctx.cam.position.z;
  ctx.renderer.render(ctx.scene, ctx.cam);
}
