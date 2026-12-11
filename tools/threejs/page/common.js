import * as THREE from 'three';

// Full-screen frame-fitting camera: perspective camera whose z=0 plane is exactly W x H world units.
export function fitCamera(W, H, fovDeg = 40) {
  const cam = new THREE.PerspectiveCamera(fovDeg, W / H, 10, 20000);
  const z = (H / 2) / Math.tan(THREE.MathUtils.degToRad(fovDeg / 2));
  cam.position.set(0, 0, z);
  cam.lookAt(0, 0, 0);
  return { cam, z };
}

export const ease = {
  inOut: (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2),
  out: (t) => 1 - Math.pow(1 - t, 3),
  in: (t) => t * t * t,
  smooth: (t) => t * t * (3 - 2 * t),
};
export const clamp01 = (x) => Math.min(1, Math.max(0, x));
export const frameUrl = (dir, k) => `${dir}/f${String(k).padStart(4, '0')}.jpg`;

// Sequence reader: keeps a few textures alive, disposes the rest (a 1080x1920 texture is 8 MB of VRAM).
export class Seq {
  constructor(ctx, dir, count) { this.ctx = ctx; this.dir = dir; this.count = count; this.live = new Map(); }
  async get(k) { // k is 0-based, clamped
    k = Math.max(0, Math.min(this.count - 1, k));
    if (!this.live.has(k)) {
      const url = frameUrl(this.dir, k + 1);
      this.live.set(k, await this.ctx.tex(url));
      for (const [kk] of this.live) if (Math.abs(kk - k) > 2) { this.ctx.dropTex(frameUrl(this.dir, kk + 1)); this.live.delete(kk); }
    }
    return this.live.get(k);
  }
}

export function quad(W, H, mat, z = 0) {
  const m = new THREE.Mesh(new THREE.PlaneGeometry(W, H), mat);
  m.position.z = z; return m;
}

// Plain frame fill with exact colours (sRGB texture -> linear -> sRGB output: identity).
export function basicMat(map) { return new THREE.MeshBasicMaterial({ map, toneMapped: false, depthWrite: false }); }
