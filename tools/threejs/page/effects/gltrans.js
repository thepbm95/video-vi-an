// gl-transitions (MIT) run as a Three.js ShaderMaterial on a full-screen quad.
import * as THREE from 'three';
import { Seq, ease, clamp01 } from '../common.js';

export const meta = { alpha: false };

function wrap(src, over = {}) {
  // uniforms with a "// = value" default become constants (the gl-transitions convention)
  const body = src.replace(/^\s*uniform\s+(\w+)\s+(\w+)\s*;\s*\/\/\s*=\s*(.+)$/gm, (_, ty, nm, v) => `const ${ty} ${nm} = ${/^[A-Za-z]+$/.test(nm) && /^[-0-9.]+$/.test(String(over[nm] ?? '')) ? over[nm] : v.trim()};`);
  return `
precision highp float;
uniform sampler2D tFrom, tTo; uniform float progress; uniform float ratio;
varying vec2 vUv;
vec4 getFromColor(vec2 uv){ return texture2D(tFrom, uv); }
vec4 getToColor(vec2 uv){ return texture2D(tTo, uv); }
${body}
void main(){ gl_FragColor = transition(vUv); gl_FragColor.a = 1.0;
#include <colorspace_fragment>
}`;
}

export async function setup(ctx) {
  const p = ctx.params;
  if (!/^[A-Za-z]+$/.test(p.name)) throw new Error('bad transition');
  const src = await (await fetch(`/assets/gl-transitions/${p.name}.glsl`)).text();
  ctx.A = new Seq(ctx, p.aDir, p.aCount); ctx.B = new Seq(ctx, p.bDir, p.bCount);
  ctx.mat = new THREE.ShaderMaterial({
    uniforms: { tFrom: { value: null }, tTo: { value: null }, progress: { value: 0 }, ratio: { value: ctx.W / ctx.H } },
    vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }',
    fragmentShader: wrap(src, p.over || {}), depthTest: false, depthWrite: false,
  });
  ctx.scene = new THREE.Scene(); ctx.cam = new THREE.Camera();
  ctx.scene.add(new THREE.Mesh(new THREE.PlaneGeometry(2, 2), ctx.mat));
}

export async function frame(ctx, i) {
  const p = ctx.params;
  const prog = ease.smooth(clamp01((i - p.t0) / (p.t1 - p.t0)));
  ctx.mat.uniforms.tFrom.value = await ctx.A.get(i);
  ctx.mat.uniforms.tTo.value = await ctx.B.get(i - p.bOffset);
  ctx.mat.uniforms.progress.value = prog;
  ctx.renderer.render(ctx.scene, ctx.cam);
}
