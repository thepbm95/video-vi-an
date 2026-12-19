"""Tờ khung: 2 khung/giây, ô nhỏ có ghi giây. Dùng: python to-khung.py <video.mp4> <ra.jpg> [số cột]
Cần ffmpeg trên PATH (hoặc biến FFMPEG) và một font .ttf: biến FONT_CHU (mặc định thử Arial Bold của Windows, DejaVu Sans Bold)."""
import glob
import os
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw, ImageFont

src, out = sys.argv[1], sys.argv[2]
cols = int(sys.argv[3]) if len(sys.argv) > 3 else 10
tw, th = 216, 384
d = tempfile.mkdtemp()
subprocess.run([os.environ.get("FFMPEG", "ffmpeg"), "-v", "error", "-i", src, "-vf", "fps=2,scale=%d:%d" % (tw, th),
                os.path.join(d, "f%04d.png")], check=True)
fs = sorted(glob.glob(os.path.join(d, "f*.png")))
rows = (len(fs) + cols - 1) // cols
sheet = Image.new("RGB", (cols * tw, rows * th), (0, 0, 0))
font = None
for p in (os.environ.get("FONT_CHU"), "C:/Windows/Fonts/arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
    if p and os.path.isfile(p):
        font = ImageFont.truetype(p, 20)
        break
font = font or ImageFont.load_default()
for i, f in enumerate(fs):
    im = Image.open(f).convert("RGB")
    dr = ImageDraw.Draw(im)
    dr.rectangle((0, 0, 62, 24), fill=(0, 0, 0))
    dr.text((4, 1), "%.1f" % (i / 2.0), fill=(255, 235, 0), font=font)
    sheet.paste(im, ((i % cols) * tw, (i // cols) * th))
sheet.save(out, quality=88)
print(len(fs), "khung", sheet.size)
