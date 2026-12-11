// Lat trang: clip A is a sheet of paper that peels off along a tilted line, rolling over a cylinder
// (analytic normals, Blinn specular, back of the page = lightened print-through, soft shadow on B).
import * as THREE from 'three';
import { Seq, fitCamera, ease, clamp01 } from '../common.js';

export const meta = { alpha: false };

const VS = `
uniform vec2 dirv; uniform float c; uniform float r; uniform float sMax;
varying vec2 vUv; varying vec3 vN; varying vec3 vP; varying float vTheta; varying float vS;
void main(){
  vUv = uv;
  vec2 d = dirv; vec2 pr = vec2(-d.y, d.x);
  float s = dot(position.xy, d); float u = dot(position.xy, pr);
  vS = s;
  float theta = max(0.0, (s - c) / r);
  float ns = s; float z = 0.0; vec3 n = vec3(0.0, 0.0, 1.0);
  if (theta > 0.0) {
    float rr = r * (1.0 - 0.05 * max(0.0, theta - 3.14159265) / 3.14159265);
    ns = c + rr * sin(theta); z = rr * (1.0 - cos(theta));
    n = vec3(-sin(theta) * d, cos(theta));
  }
  vTheta = theta; vN = n;
  vec3 pos = vec3(ns * d + u * pr, z);
  vP = pos;
  gl_Position = projectionMatrix * viewMatrix * vec4(pos, 1.0);
}`;
const FS = `
uniform sampler2D tA; uniform vec2 dirv; uniform float c; uniform float r; uniform float sMax; uniform vec3 camPos;
varying vec2 vUv; varying vec3 vN; varying vec3 vP; varying float vTheta; varying float vS;
void main(){
  if (vTheta > 5.9) discard;
  vec3 col = texture2D(tA, vUv).rgb;
  vec3 n = normalize(vN);
  vec3 V = normalize(camPos - vP);
  bool back = dot(n, V) < 0.0;
  if (back) n = -n;
  if (back) { float g = dot(col, vec3(0.299, 0.587, 0.114)); col = mix(vec3(0.93, 0.89, 0.80), mix(col, vec3(g), 0.5), 0.34); }
  vec3 L = normalize(vec3(-0.45, 0.55, 0.75));
  float dif = max(dot(n, L), 0.0);
  vec3 H = normalize(L + V);
  float spec = pow(max(dot(n, H), 0.0), 60.0);
  float shade = 0.5 + 0.5 * (dif / 0.75);
  float ao = 1.0 - 0.32 * smoothstep(1.6, 4.7, vTheta);
  col *= shade * ao;
  col += vec3(1.0, 0.95, 0.85) * spec * (vTheta > 0.0 ? 0.28 : 0.0);
  gl_FragColor = vec4(col, 1.0);
#include <colorspace_fragment>
}`;
const BVS = 'varying vec2 vUv; varying vec2 vXY; void main(){ vUv = uv; vXY = position.xy; gl_Position = projectionMatrix * viewMatrix * modelMatrix * vec4(position, 1.0); }';
const BFS = `uniform sampler2D tB; uniform vec2 dirv; uniform float c; uniform float r; varying vec2 vUv; varying vec2 vXY;
void main(){
  vec3 col = texture2D(tB, vUv).rgb;
  float s = dot(vXY, dirv);
  float sh = (1.0 - smoothstep(0.0, 2.6 * r, s - (c + r))) * 0.6;
  col *= 1.0 - sh;
  gl_FragColor = vec4(col, 1.0);
#include <colorspace_fragment>
}`;

export async function setup(ctx) {
  const { W, H, params: p } = ctx;
  ctx.A = new Seq(ctx, p.aDir, p.aCount); ctx.B = new Seq(ctx, p.bDir, p.bCount);
  const { cam, z } = fitCamera(W, H, 34); ctx.cam = cam;
  ctx.scene = new THREE.Scene();
  const a = THREE.MathUtils.degToRad(p.angle ?? 16);
  ctx.d = new THREE.Vector2(Math.cos(a), Math.sin(a));
  const corners = [[-W / 2, -H / 2], [W / 2, -H / 2], [W / 2, H / 2], [-W / 2, H / 2]].map((q) => q[0] * ctx.d.x + q[1] * ctx.d.y);
  ctx.sMin = Math.min(...corners); ctx.sMax = Math.max(...corners);
  const shared = { dirv: { value: ctx.d }, c: { value: ctx.sMax }, r: { value: 110 } };
  ctx.pageMat = new THREE.ShaderMaterial({ uniforms: { tA: { value: null }, sMax: { value: ctx.sMax }, camPos: { value: cam.position }, ...shared }, vertexShader: VS, fragmentShader: FS, side: THREE.DoubleSide });
  ctx.page = new THREE.Mesh(new THREE.PlaneGeometry(W, H, 180, 320), ctx.pageMat); ctx.scene.add(ctx.page);
  ctx.bMat = new THREE.ShaderMaterial({ uniforms: { tB: { value: null }, ...shared }, vertexShader: BVS, fragmentShader: BFS });
  const bp = new THREE.Mesh(new THREE.PlaneGeometry(W, H), ctx.bMat); bp.position.z = -4; ctx.scene.add(bp);
}

export async function frame(ctx, i) {
  const p = ctx.params;
  // the approved spike eases in and out (inOut); `ease` may name another curve of common.js
  const k = (ease[p.ease] || ease.inOut)(clamp01((i - p.t0) / (p.t1 - p.t0)));
  const r = 70 + 70 * k; // the roll grows as the page lifts
  const c = ctx.sMax + 10 - k * (ctx.sMax - ctx.sMin + r * 2.2 + 40);
  for (const m of [ctx.pageMat, ctx.bMat]) { m.uniforms.c.value = c; m.uniforms.r.value = r; }
  ctx.pageMat.uniforms.tA.value = await ctx.A.get(i);
  ctx.bMat.uniforms.tB.value = await ctx.B.get(i - p.bOffset);
  ctx.renderer.render(ctx.scene, ctx.cam);
}
