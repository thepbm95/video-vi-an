"""Trích 8 khung/clip (chỉ đọc clip gốc), ghép tờ lưới có ghi giây, và hash khung để dò trùng.
Đọc thong-so.json (do-thong-so.py), ghi khung/<id>.jpg và khung.json trong thư mục làm việc."""
import json, os, subprocess, sys, io
from concurrent.futures import ThreadPoolExecutor
from PIL import Image, ImageDraw, ImageFont
def tim_font(co=26):
    """Font cho nhãn giây trên tờ khung: biến FONT_CHU, rồi Arial Bold (Windows), rồi DejaVu Sans Bold."""
    for p in (os.environ.get("FONT_CHU"), "C:/Windows/Fonts/arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        if p and os.path.isfile(p):
            return ImageFont.truetype(p, co)
    return ImageFont.load_default()

def phash(im):
    g = im.convert("L").resize((9, 8)); p = list(g.getdata())
    bits = [p[r * 9 + c] > p[r * 9 + c + 1] for r in range(8) for c in range(8)]
    return "%016x" % int("".join("1" if b else "0" for b in bits), 2)
# Thư mục clip gốc (chỉ đọc) và thư mục làm việc (thong-so.json, khung.json, khung/, ket-qua/):
#   biến NGUON_CLIP (mặc định ./source) và THU_MUC_LAM_VIEC (mặc định thư mục hiện tại)
SRC = os.environ.get("NGUON_CLIP", "source")
HERE = os.path.abspath(os.environ.get("THU_MUC_LAM_VIEC", os.getcwd()))
OUT = os.path.join(HERE, "khung")
os.makedirs(OUT, exist_ok=True)
clips = json.load(open(os.path.join(HERE, "thong-so.json"), encoding="utf-8"))["clips"]
N, CW, CH = 8, 300, 533
font = tim_font()
def one(i_c):
    i, c = i_c
    d = c["duration_s"]; ts = [round(d * (k + 0.5) / N, 2) for k in range(N)]
    frames, hashes = [], []
    for t in ts:
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", os.path.join(SRC, c["file"]), "-frames:v", "1",
                            "-vf", f"scale={CW}:{CH}", "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True)
        im = Image.open(io.BytesIO(r.stdout)).convert("RGB") if r.stdout else Image.new("RGB", (CW, CH))
        frames.append(im); hashes.append(phash(im))
    sheet = Image.new("RGB", (CW * 4, CH * 2), "white"); dr = ImageDraw.Draw(sheet)
    for k, im in enumerate(frames):
        x, y = (k % 4) * CW, (k // 4) * CH; sheet.paste(im.resize((CW, CH)), (x, y))
        dr.rectangle([x, y, x + 92, y + 34], fill="black"); dr.text((x + 6, y + 3), f"{ts[k]:.1f}s", fill="yellow", font=font)
    sid = f"{i + 1:03d}"; sheet.save(os.path.join(OUT, f"{sid}.jpg"), quality=82)
    return {"id": sid, "file": c["file"], "times": ts, "phash": hashes}
with ThreadPoolExecutor(6) as ex:
    res = list(ex.map(one, enumerate(clips)))
json.dump(res, open(os.path.join(HERE, "khung.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("done", len(res))
