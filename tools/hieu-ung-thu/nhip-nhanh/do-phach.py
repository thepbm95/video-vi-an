#!/usr/bin/env python3
"""Thử nghiệm (chưa vào studio): dò nhịp (phách) của một bản nhạc bằng ffmpeg + numpy.

Studio chưa có dò phách; script này tự dò: dòng năng lượng bật (spectral flux), tự tương quan để ra chu
kỳ phách, rồi tìm pha khớp nhất. In JSON: bpm, chu_ky (giây/phách), pha (giây của phách đầu).

  python do-phach.py nhac1.mp3 nhac2.mp3
  python do-phach.py nhac1.mp3 --kiem     # thêm: tỉ lệ cú bật nằm trong 40 ms quanh lưới phách

Nhạc nền êm, ít bộ gõ thì phách dò được chỉ ở mức vừa phải: cần nghe bằng tai xem cú cắt có "ăn" nhạc không.
Cần: ffmpeg trên PATH (hoặc biến FFMPEG), numpy.
"""
import json
import os
import subprocess
import sys

import numpy as np

FFMPEG = os.environ.get("FFMPEG", "ffmpeg")


def nap(duong_dan, sr=22050):
    raw = subprocess.run([FFMPEG, "-v", "error", "-i", duong_dan, "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
                         capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32), sr


def dong_nang_luong(y, sr, n=1024, hop=256):
    w = np.hanning(n)
    nf = 1 + (len(y) - n) // hop
    idx = np.arange(n)[None, :] + hop * np.arange(nf)[:, None]
    s = np.abs(np.fft.rfft(y[idx] * w, axis=1))
    s = np.log1p(10 * s)
    d = np.maximum(0, np.diff(s, axis=0)).sum(1)
    d = np.concatenate([[0], d])
    d = d - np.convolve(d, np.ones(43) / 43, mode="same")
    return np.maximum(d, 0), sr / hop


def nhip(env, fps):
    e = env - env.mean()
    ac = np.correlate(e, e, "full")[len(e) - 1:]
    lo, hi = int(fps * 60 / 180), int(fps * 60 / 70)
    bpms = 60 * fps / np.arange(lo, hi)
    trong_so = np.exp(-0.5 * ((np.log2(bpms / 120)) / 0.6) ** 2)  # ưu tiên 100-140 bpm
    k = np.argmax(ac[lo:hi] * trong_so) + lo
    return 60 * fps / k, k / fps


def pha_tot_nhat(env, fps, chu_ky, dai):
    tot = (-1, 0)
    for ph in np.arange(0, chu_ky, 1 / fps):
        v = sum(env[min(len(env) - 1, int(round(t * fps)))] for t in np.arange(ph, dai, chu_ky))
        if v > tot[0]:
            tot = (v, ph)
    return tot[1]


def kiem(env, fps, chu_ky, pha):
    """Tỉ lệ đỉnh năng lượng nằm trong 40 ms quanh lưới phách / nửa phách / hai phách."""
    ngưỡng = np.percentile(env, 90)
    dinh = [i for i in range(1, len(env) - 1) if env[i] > ngưỡng and env[i] >= env[i - 1] and env[i] > env[i + 1]]
    ts = np.array(dinh) / fps
    kq = {}
    for he_so, ten in ((1, "phach"), (0.5, "nua_phach"), (2, "hai_phach")):
        p = chu_ky * he_so
        r = ((ts - pha) / p + 0.5) % 1 - 0.5
        kq[ten] = round(float(np.mean(np.abs(r * p) < 0.04)), 2)
    return kq


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    ra = {}
    for p in args:
        y, sr = nap(p)
        dai = len(y) / sr
        env, fps = dong_nang_luong(y, sr)
        bpm, chu_ky = nhip(env, fps)
        pha = pha_tot_nhat(env, fps, chu_ky, dai)
        ra[os.path.basename(p)] = dict(giay=round(dai, 1), bpm=round(bpm, 1), chu_ky=round(chu_ky, 4), pha=round(pha, 3))
        if "--kiem" in sys.argv:
            ra[os.path.basename(p)]["ti_le_khop_40ms"] = kiem(env, fps, chu_ky, pha)
    print(json.dumps(ra, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
