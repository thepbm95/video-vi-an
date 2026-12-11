"""Motion-sync data: per-frame motion centroid + energy from frame differencing (ffmpeg + numpy).

usage: python -I motion.py <video> <start_s> <duration_s> <fps> <out.json>
Output JSON: {"fps":..,"start":..,"frames":[{"i":0,"t":0.0,"cx":0..1,"cy":0..1,"energy":0..1,"sx":..,"sy":..,"vx":..,"vy":..}, ...]}
cx/cy are normalised to the frame (0,0 = top-left). energy is normalised by the clip's own 95th percentile.
Runs in ~1 s for a 3 s window, so it can be done at clip-import time or at render time.
"""
import json, os, subprocess, sys
import numpy as np

FFMPEG = "ffmpeg"
if "--ffmpeg" in sys.argv:  # the studio passes its configured ffmpeg: --ffmpeg <path> (anywhere)
    _i = sys.argv.index("--ffmpeg")
    FFMPEG = sys.argv[_i + 1]
    del sys.argv[_i : _i + 2]

W, H = 108, 192  # analysis resolution (a 576x1024 frame / ~5.3)

def decode(video, start, dur, fps):
    # one extra frame before `start` so frame 0 also has a difference image
    pre = 1.0 / fps
    cmd = [FFMPEG, "-v", "error", "-ss", f"{max(0.0, start - pre):.4f}", "-i", video, "-t", f"{dur + pre:.4f}",
           "-vf", f"fps={fps},scale={W}:{H}:flags=area,format=rgb24", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, check=True, capture_output=True).stdout
    n = len(raw) // (W * H * 3)
    rgb = np.frombuffer(raw[: n * W * H * 3], np.uint8).reshape(n, H, W, 3).astype(np.float32)
    return rgb

def blur(a, k=2):
    # cheap separable box blur, k passes
    for _ in range(k):
        a = (np.roll(a, 1, 0) + a + np.roll(a, -1, 0)) / 3.0
        a = (np.roll(a, 1, 1) + a + np.roll(a, -1, 1)) / 3.0
    return a

def main():
    video, start, dur, fps, out = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), int(sys.argv[4]), sys.argv[5]
    mouth = None
    if len(sys.argv) > 6 and sys.argv[6] == "--mouth":  # --mouth cx cy rx ry (fractions of the frame): region that is covered by a lid while closed
        mouth = [float(v) for v in sys.argv[7:11]]
    rgb = decode(video, start, dur, fps)
    g = rgb @ np.array([0.299, 0.587, 0.114], np.float32)
    ys, xs = np.mgrid[0:H, 0:W]
    raw = []
    fire = []
    last = (0.5, 0.5)
    # shot cuts (a whole-frame change) are not motion: detect them and reuse the previous frame's values
    cut_level = max(12.0, 4.0 * float(np.median([np.abs(g[k] - g[k - 1]).mean() for k in range(1, len(g))]) if len(g) > 2 else 12.0))
    for k in range(1, len(g)):
        if np.abs(g[k] - g[k - 1]).mean() > cut_level and raw:
            raw.append(raw[-1]); fire.append(np.zeros((H, W), bool)); continue
        d = blur(np.abs(g[k] - g[k - 1]))
        m = np.where(d > 6.0, d, 0.0) ** 2           # squared: the fastest-moving blob dominates
        s = float(m.sum())
        e = float(d.mean())
        if s > 1e-3:
            cx = float((m * xs).sum() / s) / (W - 1); cy = float((m * ys).sum() / s) / (H - 1)
            sx = float(np.sqrt((m * (xs / (W - 1) - cx) ** 2).sum() / s)); sy = float(np.sqrt((m * (ys / (H - 1) - cy) ** 2).sum() / s))
            last = (cx, cy)
        else:
            cx, cy = last; sx = sy = 0.0
        raw.append((cx, cy, e, sx, sy))
        # fire: bright saturated orange/yellow pixels that also flicker (rejects static orange food)
        px = rgb[k]; r, gg, b = px[..., 0], px[..., 1], px[..., 2]
        fm = (r > 215) & (gg > 70) & (gg < 215) & (b < 120) & (r - b > 120) & (np.abs(g[k] - g[k - 1]) > 8)
        fire.append(fm)
    a = np.array(raw, np.float32)
    # temporal smoothing (EMA both ways -> zero lag), energy normalised to its own 95th percentile
    def ema(v, al):
        o = v.copy()
        for i in range(1, len(v)): o[i] = al * v[i] + (1 - al) * o[i - 1]
        for i in range(len(v) - 2, -1, -1): o[i] = al * o[i] + (1 - al) * o[i + 1]
        return o
    for c in range(a.shape[1]): a[:, c] = ema(a[:, c], 0.45)
    p95 = float(np.percentile(a[:, 2], 95)) or 1.0
    en = np.clip(a[:, 2] / p95, 0, 1.0)
    frames = []
    rng = np.random.default_rng(1234)
    for i in range(len(a)):
        fm = fire[i]; ys_, xs_ = np.nonzero(fm); nf = len(xs_)
        ffrac = nf / float(W * H)
        if nf:
            pick = rng.choice(nf, size=min(24, nf), replace=False)
            fpts = [[round(float(xs_[j]) / (W - 1), 4), round(float(ys_[j]) / (H - 1), 4)] for j in pick]
            fc = [round(float(xs_.mean()) / (W - 1), 4), round(float(ys_.mean()) / (H - 1), 4)]
        else:
            fpts, fc = [], None
        vx = float(a[i, 0] - a[i - 1, 0]) * fps if i else 0.0
        vy = float(a[i, 1] - a[i - 1, 1]) * fps if i else 0.0
        frames.append({"i": i, "t": round(i / fps, 4), "cx": round(float(a[i, 0]), 4), "cy": round(float(a[i, 1]), 4),
                       "energy": round(float(en[i]), 4), "sx": round(float(a[i, 3]), 4), "sy": round(float(a[i, 4]), 4),
                       "vx": round(vx, 3), "vy": round(vy, 3), "fire": round(ffrac, 5), "fc": fc, "fpts": fpts})
    open_frame = None
    if mouth:
        cx0, cy0, rx0, ry0 = mouth
        x0, x1 = int((cx0 - rx0) * W), int((cx0 + rx0) * W); y0, y1 = int((cy0 - ry0) * H), int((cy0 + ry0) * H)
        lum = g[1:, y0:y1, x0:x1]                                       # frame k of the output is g[k + 1]
        dark = (lum < 110).mean(axis=(1, 2))                            # lid = bright cream, open pot = dark stew
        sm = np.convolve(np.pad(dark, 2, mode="edge"), np.ones(5) / 5, mode="valid")
        for i in range(len(sm) - 3):
            if sm[i] > 0.55 and sm[i + 1] > 0.55 and sm[i + 2] > 0.55:  # open = dark for 3 frames in a row
                open_frame = i; break
        for i, f in enumerate(frames): f["mouth_dark"] = round(float(sm[i]), 3)
    json.dump({"open_frame": open_frame, "fps": fps, "start": start, "duration": dur, "source": video.replace("\\", "/").split("/")[-1], "frames": frames}, open(out, "w"))
    en_list = [f["energy"] for f in frames]
    print(f"{video} {start}+{dur}: {len(frames)} frames, mean energy {np.mean(en_list):.2f}, p95 raw {p95:.2f}")

main()
