// Khoi / hoi nong 3D (v3): faint, diffuse, warm vapour. Wide soft sprites (low-contrast noise, few gaps), low opacity,
// widening as they rise; emission is GATED on the pot opening (open_frame from motion.py --mouth) and ramps in
// over ~0.4 s; nothing is drawn before. Layer is blurred again in ffmpeg (gblur). RGBA output.
import * as THREE from 'three';
import { fitCamera } from '../common.js';

export const meta = { alpha: true };

const VS = `
uniform float uFrame, uH, uSpread, uRise, uOpen; uniform vec3 uE;
attribute vec4 aS; attribute vec4 aS2; // aS: phase, x0, width, depthN ; aS2: lifeScale, seed, curlDir, bright
varying vec2 vUv; varying float vA; varying float vSeed;
void main(){
  float L = 65.0 + 25.0 * aS2.x;                       // life 65-90 frames
  float birth = uOpen + aS.x * L * 0.50;               // emission starts at the opening, births spread over the first ~L frames
  float born = step(birth, uFrame);
  float age = fract((uFrame - birth) / L);
  float z = (aS.w - 0.5) * 500.0;
  float w = aS.z * (0.55 + 1.15 * age), h = w * (1.5 + 1.2 * aS2.x);
  // K4-3d: one wind bends every strand the same way, in an S that grows with height; three lanes out of
  // phase (0 / 0.55 / 1.1 rad: close enough not to cancel into one straight column) so they never read
  // as parallel columns; a steady drift to one side (110-170 px * age^2)
  float lane = floor(aS2.y * 3.0);
  float wind = sin(uFrame * 0.045 - age * 4.8 + lane * 0.55) * (75.0 + 165.0 * age);
  float x = uE.x + (aS.y - 0.5) * uSpread + wind + (110.0 + 60.0 * aS2.w) * age * age;
  float y = uE.y + age * uRise + h * 0.5 * smoothstep(0.0, 0.4, age);
  vec4 mv = viewMatrix * vec4(x, y, z, 1.0);
  float tilt = aS2.z * (0.32 + 0.13 * aS2.w) * sin(age * 4.0 + aS2.y * 30.0 + lane * 0.55);
  float ca = cos(tilt), sa = sin(tilt);
  vec2 q = vec2(position.x * w, position.y * h);
  mv.xy += vec2(ca * q.x - sa * q.y, sa * q.x + ca * q.y);
  gl_Position = projectionMatrix * mv;
  vUv = position.xy + 0.5; vSeed = aS2.y;
  float fin = smoothstep(0.0, 0.14, age), fout = 1.0 - smoothstep(0.50, 1.0, age);
  vA = fin * fout * (0.5 + 0.5 * aS2.w) * born;
}`;
const FS = `
uniform float uFrame, uGain;
varying vec2 vUv; varying float vA; varying float vSeed;
float h21(vec2 p){ p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
float vn(vec2 p){ vec2 i = floor(p), f = fract(p); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(h21(i), h21(i + vec2(1, 0)), f.x), mix(h21(i + vec2(0, 1)), h21(i + vec2(1, 1)), f.x), f.y); }
float fbm(vec2 p){ float v = 0.0, a = 0.5; for (int i = 0; i < 4; i++){ v += a * vn(p); p = p * 2.03 + 9.7; a *= 0.5; } return v; }
void main(){
  float t = uFrame * 0.045;
  vec2 q = vec2((vUv.x - 0.5) * 2.0, vUv.y);
  // turbulence: the wisp meanders sideways and shears as it rises
  float warp = (fbm(vec2(vUv.y * 2.6 + vSeed * 9.0, t * 0.7 + vSeed * 5.0)) - 0.5) * 1.45 * (0.25 + vUv.y);
  float dx = abs(q.x + warp);
  float core = smoothstep(1.0, 0.0, dx); core *= core;
  float env = pow(sin(3.14159265 * vUv.y), 0.9);
  // filaments + gaps: thresholded noise stretched along the flow
  float n = fbm(vec2(q.x * 1.4 + vSeed * 13.0, vUv.y * 1.3 - t + vSeed * 7.0));
  float broken = mix(1.0, smoothstep(0.15, 0.85, n), 0.62);
  float a = core * env * broken * vA * uGain;
  if (a < 0.002) discard;
  vec3 col = vec3(1.0, 0.95, 0.88);
  gl_FragColor = vec4(col, a);
#include <colorspace_fragment>
  gl_FragColor.rgb *= gl_FragColor.a;
}`;

export async function setup(ctx) {
  const { W, H, params: p } = ctx; const N = p.count || 110;
  const { cam, z } = fitCamera(W, H, 40); ctx.cam = cam; ctx.cz = z;
  const mj = await ctx.json(p.motion); ctx.open = mj.open_frame ?? 0;
  const rnd = ctx.rng(p.seed || 31);
  const rows = []; for (let k = 0; k < N; k++) rows.push({ aS: [rnd(), 0.5 + (rnd() + rnd() - 1.0) * 0.5, 65 + rnd() * 75, rnd()], aS2: [rnd(), rnd(), rnd() < 0.5 ? -1 : 1, rnd()] });
  rows.sort((a, b) => a.aS[3] - b.aS[3]);
  const aS = new Float32Array(N * 4), aS2 = new Float32Array(N * 4);
  rows.forEach((r, k) => { aS.set(r.aS, k * 4); aS2.set(r.aS2, k * 4); });
  const base = new THREE.PlaneGeometry(1, 1);
  const ig = new THREE.InstancedBufferGeometry(); ig.index = base.index; ig.setAttribute('position', base.getAttribute('position')); ig.instanceCount = N;
  ig.setAttribute('aS', new THREE.InstancedBufferAttribute(aS, 4)); ig.setAttribute('aS2', new THREE.InstancedBufferAttribute(aS2, 4));
  ctx.mat = new THREE.ShaderMaterial({ vertexShader: VS, fragmentShader: FS, transparent: true, depthWrite: false, depthTest: false,
    blending: THREE.CustomBlending, blendSrc: THREE.OneFactor, blendDst: THREE.OneMinusSrcAlphaFactor, blendSrcAlpha: THREE.OneFactor, blendDstAlpha: THREE.OneMinusSrcAlphaFactor,
    uniforms: { uFrame: { value: 0 }, uH: { value: H }, uSpread: { value: p.spread || 230 }, uOpen: { value: 0 }, uRise: { value: H * (p.rise ?? 0.2) },
      uE: { value: new THREE.Vector3((p.ex || 0) * W, (0.5 - p.ey) * H, 0) }, uGain: { value: p.gain ?? 0.36 } } });
  ctx.scene = new THREE.Scene(); const m = new THREE.Mesh(ig, ctx.mat); m.frustumCulled = false; ctx.scene.add(m);
}

export async function frame(ctx, i) {
  ctx.mat.uniforms.uFrame.value = i; ctx.mat.uniforms.uOpen.value = ctx.open;
  const ramp = Math.max(0, Math.min(1, (i - ctx.open) / 14)); // ~0.47 s fade-in after the opening
  ctx.mat.uniforms.uGain.value = (ctx.params.gain ?? 0.36) * ramp * ramp * (3 - 2 * ramp);
  ctx.cam.position.x = 0; ctx.cam.position.y = 0; ctx.cam.lookAt(0, 0, 0); // a still camera: the foot of the steam stays on the pot's mouth
  ctx.renderer.render(ctx.scene, ctx.cam);
}
