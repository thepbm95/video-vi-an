// Anh bay 3D: four dish stills hang as rounded cards in a 3D corridor; the camera glides along a spline past
// them (parallax, depth fog, floating bokeh dust) and lands exactly full-screen on the last card.
import * as THREE from 'three';
import { fitCamera, ease, clamp01 } from '../common.js';

export const meta = { alpha: false };

const CARD_VS = 'varying vec2 vUv; varying vec3 vW; void main(){ vUv = uv; vec4 w = modelMatrix * vec4(position, 1.0); vW = w.xyz; gl_Position = projectionMatrix * viewMatrix * w; }';
const CARD_FS = `uniform sampler2D tex; uniform float uRad, uBorder, uShine; uniform vec3 uCam; uniform vec2 uSize; varying vec2 vUv; varying vec3 vW;
void main(){
  vec2 p = (vUv - 0.5) * uSize; vec2 b = uSize * 0.5 - uRad;
  vec2 d = abs(p) - b; float sd = length(max(d, 0.0)) + min(max(d.x, d.y), 0.0) - uRad;
  float aa = 1.0; float cover = 1.0 - smoothstep(-aa, aa, sd);
  if (cover < 0.01) discard;
  vec3 col = texture2D(tex, vUv).rgb;
  float bd = smoothstep(-uBorder - aa, -uBorder + aa, sd);   // frame ring
  col = mix(col, vec3(0.97, 0.94, 0.88), bd * step(0.5, uBorder));
  float dist = length(vW - uCam);
  col *= mix(1.0, 0.22, smoothstep(1500.0, 4200.0, dist));
  col += vec3(1.0, 0.9, 0.7) * uShine * smoothstep(0.35, 0.0, abs(vUv.x + vUv.y * 0.6 - 0.5 - uShine * 0.0)) * 0.0;
  gl_FragColor = vec4(col, cover);
#include <colorspace_fragment>
}`;
const GLOW_FS = `varying vec2 vUv; void main(){ vec2 q = abs(vUv - 0.5) * 2.0; float d = max(q.x * 1.0, q.y); float a = smoothstep(1.0, 0.55, max(q.x * 1.12, q.y)) ; a = a * a * 0.30; gl_FragColor = vec4(vec3(1.0, 0.62, 0.28) * a, a);
#include <colorspace_fragment>
}`;

export async function setup(ctx) {
  const { W, H, params: p } = ctx;
  const { cam, z } = fitCamera(W, H, 40); ctx.cam = cam; ctx.cz = z;
  const scene = ctx.scene = new THREE.Scene(); scene.background = new THREE.Color(0x0b0604);
  const CW = 540, CH = 960;
  const pos = [[-310, 140, 0, 0.5], [340, -90, -750, -0.55], [-300, 60, -1500, 0.45], [0, 0, -3300, 0]];
  ctx.cards = [];
  for (let k = 0; k < 4; k++) {
    const t = await ctx.tex(`${p.dir}/card${k + 1}.jpg`);
    const mat = new THREE.ShaderMaterial({ vertexShader: CARD_VS, fragmentShader: CARD_FS, transparent: false,
      uniforms: { tex: { value: t }, uRad: { value: 34 }, uBorder: { value: 7 }, uShine: { value: 0 }, uCam: { value: cam.position }, uSize: { value: new THREE.Vector2(CW, CH) } } });
    mat.transparent = true; mat.depthWrite = true;
    const m = new THREE.Mesh(new THREE.PlaneGeometry(CW, CH), mat);
    const glow = new THREE.Mesh(new THREE.PlaneGeometry(CW * 1.55, CH * 1.35), new THREE.ShaderMaterial({ vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * viewMatrix * modelMatrix * vec4(position, 1.0); }', fragmentShader: GLOW_FS, transparent: true, depthWrite: false, blending: THREE.AdditiveBlending }));
    const g = new THREE.Group(); g.add(glow); glow.position.z = -6; g.add(m);
    g.position.set(pos[k][0], pos[k][1], pos[k][2]); g.rotation.y = pos[k][3]; g.userData.base = g.position.clone(); g.userData.ry = pos[k][3];
    scene.add(g); ctx.cards.push({ g, mat, glow });
  }
  // floating bokeh dust for depth cues
  const rnd = ctx.rng(p.seed || 4), n = 420, arr = new Float32Array(n * 3), sz = new Float32Array(n);
  for (let k = 0; k < n; k++) { arr.set([(rnd() - 0.5) * 1800, (rnd() - 0.5) * 1500, 1300 - rnd() * 5000], k * 3); sz[k] = 6 + rnd() * 22; }
  const dg = new THREE.BufferGeometry(); dg.setAttribute('position', new THREE.BufferAttribute(arr, 3)); dg.setAttribute('aSz', new THREE.BufferAttribute(sz, 1));
  ctx.dust = new THREE.Points(dg, new THREE.ShaderMaterial({ transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, uniforms: { uCamZ: { value: z }, uT: { value: 0 } },
    vertexShader: 'attribute float aSz; uniform float uT; varying float vA; void main(){ vec3 p = position; p.y += sin(uT * 0.9 + position.x * 0.01) * 26.0; vec4 mv = viewMatrix * vec4(p, 1.0); gl_Position = projectionMatrix * mv; gl_PointSize = aSz * 2637.0 / max(-mv.z, 60.0); vA = smoothstep(60.0, 300.0, -mv.z) * (1.0 - smoothstep(1800.0, 4200.0, -mv.z)); }',
    fragmentShader: 'varying float vA; void main(){ float d = length(gl_PointCoord - 0.5); float a = smoothstep(0.5, 0.0, d); a *= a * 0.5 * vA; gl_FragColor = vec4(vec3(1.0, 0.72, 0.4) * a, a);\n#include <colorspace_fragment>\n}' }));
  ctx.dust.frustumCulled = false; scene.add(ctx.dust);
  ctx.curve = new THREE.CatmullRomCurve3([[-120, 90, 1750], [10, 50, 700], [70, 30, 200], [-30, -10, -750], [40, 20, -1500], [10, 5, -1750], [0, 0, -3300 + 1319]].map((a) => new THREE.Vector3(...a)), false, 'catmullrom', 0.5);
}

export async function frame(ctx, i) {
  const p = ctx.params, N = p.frames;
  const u = ease.inOut(clamp01(i / (N - 10)));
  const c = ctx.curve.getPoint(u); ctx.cam.position.copy(c);
  const ahead = ctx.curve.getPoint(Math.min(1, u + 0.07));
  const fin = ease.smooth(clamp01((u - 0.72) / 0.28));
  const target = new THREE.Vector3().lerpVectors(ahead, new THREE.Vector3(0, 0, -3300), fin);
  ctx.cam.up.set(0, 1, 0); ctx.cam.lookAt(target);
  ctx.cam.rotateZ(Math.sin(i * 0.04) * 0.035 * (1 - fin));
  ctx.dust.material.uniforms.uT.value = i / 30;
  ctx.cards.forEach((cd, k) => {
    const calm = k === 3 ? 1 - fin : 1;
    cd.g.position.y = cd.g.userData.base.y + Math.sin(i * 0.05 + k * 1.7) * 16 * calm;
    cd.g.rotation.y = cd.g.userData.ry + Math.sin(i * 0.03 + k) * 0.05 * calm;
    cd.g.rotation.z = Math.sin(i * 0.04 + k * 2) * 0.03 * calm;
    if (k === 3) { cd.mat.uniforms.uRad.value = 34 * (1 - fin); cd.mat.uniforms.uBorder.value = fin > 0.98 ? 0 : 7 * (1 - fin); cd.glow.visible = fin < 0.6; }
  });
  ctx.renderer.render(ctx.scene, ctx.cam);
}
