"""Giải mã 3 đoạn (30 fps, 1080x1920) ra file thô + lưu khung cắt để tách mặt nạ.
Chạy: CAU_HINH=cau-hinh.json python -I prep.py   (cần ffmpeg trên PATH hoặc biến FFMPEG)"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np
from PIL import Image
from cfg import *

sys.stdout.reconfigure(encoding="utf-8")
FFMPEG = os.environ.get("FFMPEG", "ffmpeg")
os.makedirs(TMP, exist_ok=True)
os.makedirs(RAW, exist_ok=True)
for s in SEGS:
    out = os.path.join(RAW, s["key"] + ".u8")
    cmd = [FFMPEG, "-v", "error", "-y", "-ss", str(s["a"]), "-i", os.path.join(SRC, s["file"]), "-t", str(s["b"] - s["a"] + 0.3),
           "-vf", "fps=%d,scale=%d:%d:flags=lanczos" % (FPS, W, H), "-frames:v", str(s["n"]),
           "-f", "rawvideo", "-pix_fmt", "rgb24", out]
    subprocess.run(cmd, check=True)
    n = os.path.getsize(out) // (W * H * 3)
    mm = np.memmap(out, np.uint8, "r", shape=(n, H, W, 3))
    Image.fromarray(np.array(mm[s["k"]])).save(os.path.join(TMP, "frz-%s.png" % s["key"]))
    print(s["key"], "khung", n, "khung cắt", s["k"], "giây nguồn", round(s["a"] + s["k"] / FPS, 3), flush=True)
