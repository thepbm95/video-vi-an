// Logo / chu 3D: "VỊ AN" extruded from a Vietnamese-capable open font (Be Vietnam Pro, OFL) via TTFLoader ->
// TextGeometry, gold PBR material, image-based reflections that rotate (light sweep) + a travelling point light.
import * as THREE from 'three';
import { TTFLoader } from 'three/addons/loaders/TTFLoader.js';
import { Font } from 'three/addons/loaders/FontLoader.js';
import { TextGeometry } from 'three/addons/geometries/TextGeometry.js';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import { Seq, fitCamera, ease, clamp01 } from '../common.js';

export const meta = { alpha: false };

export async function setup(ctx) {
  const { W, H, params: p, THREE: T } = ctx;
  ctx.A = new Seq(ctx, p.aDir, p.aCount);
  const { cam, z } = fitCamera(W, H, 40); ctx.cam = cam; ctx.cz = z;
  const r = ctx.renderer; r.toneMapping = THREE.ACESFilmicToneMapping; r.toneMappingExposure = 1.05;
  const scene = ctx.scene = new THREE.Scene();
  const pm = new THREE.PMREMGenerator(r); scene.environment = pm.fromScene(new RoomEnvironment(), 0.03).texture; scene.environmentIntensity = 1.0;
  // backdrop video + a soft dark gradient for legibility (neither is tone-mapped: food colours stay exact)
  ctx.bg = new THREE.MeshBasicMaterial({ toneMapped: false }); const bgm = new THREE.Mesh(new THREE.PlaneGeometry(W, H), ctx.bg); bgm.position.z = -300; bgm.scale.setScalar((z + 300) / z); scene.add(bgm);
  const shade = new THREE.ShaderMaterial({ transparent: true, depthWrite: false, uniforms: { uK: { value: 0 } },
    vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * viewMatrix * modelMatrix * vec4(position, 1.0); }',
    fragmentShader: 'varying vec2 vUv; uniform float uK; void main(){ float a = (smoothstep(0.38, 1.0, vUv.y) * 0.62 + smoothstep(0.0, 0.5, 0.5 - abs(vUv.x - 0.5)) * 0.0) * uK; gl_FragColor = vec4(0.03, 0.015, 0.0, a); }' });
  ctx.shade = shade; const sm = new THREE.Mesh(new THREE.PlaneGeometry(W, H), shade); sm.position.z = -150; sm.scale.setScalar((z + 150) / z); scene.add(sm);
  // font
  const json = await new TTFLoader().loadAsync(p.font);
  const font = new Font(json);
  const need = ['V', 'Ị', 'A', 'N']; const miss = need.filter((c) => !json.glyphs[c]);
  console.warn('glyph-check', miss.length ? 'MISSING ' + miss.join('') : 'ok: V, Ị (U+1ECA), A, N present in ' + p.font);
  const mk = (str) => {
    const g = new TextGeometry(str, { font, size: 100, depth: 34, curveSegments: 10, bevelEnabled: true, bevelThickness: 5, bevelSize: 3.2, bevelSegments: 5 });
    g.computeBoundingBox(); g.center(); return g;
  };
  ctx.geo = mk('VỊ AN');
  const bb = ctx.geo.boundingBox; ctx.tw = bb.max.x - bb.min.x;
  ctx.gold = new THREE.MeshPhysicalMaterial({ color: 0xe3a93c, metalness: 1.0, roughness: 0.27, clearcoat: 0.5, clearcoatRoughness: 0.18, envMapIntensity: 1.35 });
  ctx.text = new THREE.Mesh(ctx.geo, ctx.gold); ctx.holder = new THREE.Group(); ctx.holder.add(ctx.text); scene.add(ctx.holder);
  ctx.holder.scale.setScalar(Math.min(1, 820 / ctx.tw) * 1.0);
  ctx.holder.userData.k = (820 / ctx.tw);
  ctx.holder.scale.setScalar(820 / ctx.tw * 1.0 * 100 / 100);
  ctx.sweep = new THREE.PointLight(0xfff0d0, 0, 2400, 1.2); scene.add(ctx.sweep);
  const key = new THREE.DirectionalLight(0xffe2b8, 1.2); key.position.set(-400, 700, 900); scene.add(key);
}

export async function frame(ctx, i) {
  const p = ctx.params;
  ctx.bg.map = await ctx.A.get(i);
  const tIn = clamp01((i - p.tIn0) / (p.tIn1 - p.tIn0));
  const back = (t) => { const c1 = 1.5, c3 = c1 + 1; return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2); };
  const e = back(tIn);
  const h = ctx.holder, base = (p.width ?? 820) / ctx.tw; // width: px across (approved 820)
  h.rotation.y = (1 - e) * -Math.PI * 1.1 + Math.sin(i * 0.05) * 0.10 * tIn;
  h.rotation.x = Math.sin(i * 0.037) * 0.04 * tIn;
  h.scale.setScalar(base * (0.45 + 0.55 * ease.out(tIn)));
  h.position.set(0, p.y ?? 360, (1 - ease.out(tIn)) * -500);
  h.visible = tIn > 0.001;
  ctx.shade.uniforms.uK.value = ease.smooth(clamp01((i - 6) / 22)) * (p.shade ?? 1); // 0: no top shade
  // light sweep: environment rotates, plus a point light travelling across the face
  ctx.scene.environmentRotation.y = 0.8 + (i - p.tIn0) * 0.035;
  const sw = clamp01((i - p.sweep0) / (p.sweep1 - p.sweep0));
  ctx.sweep.position.set(-650 + 1300 * sw, (p.y ?? 360) + 140 - 120 * sw, 260);
  ctx.sweep.intensity = 1.8e5 * Math.sin(Math.PI * sw) * (sw > 0 && sw < 1 ? 1 : 0);
  // push-in toward the logo (approved 90); 0 keeps the clip behind it pixel-still, so the layer can
  // dissolve back into the clip
  ctx.cam.position.z = ctx.cz - (p.push ?? 90) * ease.smooth(clamp01(i / 84)); ctx.cam.lookAt(0, 0, 0);
  // optional fade out (J4 standalone logo): from frame fadeFrom over fadeLen frames the picture goes to black
  if (p.fadeFrom !== undefined) {
    const k = 1 - ease.smooth(clamp01((i - p.fadeFrom) / (p.fadeLen || 9)));
    ctx.bg.color.setScalar(k); ctx.gold.transparent = k < 1; ctx.gold.opacity = k; ctx.sweep.intensity *= k;
  }
  ctx.bg.needsUpdate = true;
  ctx.renderer.render(ctx.scene, ctx.cam);
}
