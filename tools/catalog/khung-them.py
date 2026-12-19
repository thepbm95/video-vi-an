"""Trích 8 khung cho các clip MỚI (chưa có trong khung.json), cách làm y như khung.py.
Chỉ đọc clip gốc. Không đụng khung cũ.

Cách chạy (sau khi chạy lại do-thong-so.py để thong-so.json có clip mới):
  python khung-them.py --dry   chỉ in số clip mới, id đầu/cuối; không ghi gì
  python khung-them.py         làm thật: ghi khung/<id>.jpg, nối khung.json, ghi danh-sach-moi.txt
"""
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
DRY = "--dry" in sys.argv
N = 8
CW_D, CH_D = 300, 533      # clip dọc: ô 300x533
CW_N, CH_N = 533, 300      # clip ngang (w>h): ô 533x300
COLS, ROWS = 4, 2

def load(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as f:
        return json.load(f)

thong = load("thong-so.json")["clips"]
old = load("khung.json")
old_files = {r["file"] for r in old}
next_id = max(int(r["id"]) for r in old) + 1
todo = sorted((c for c in thong if c["file"] not in old_files), key=lambda c: c["file"])
jobs = [("%03d" % (next_id + i), c) for i, c in enumerate(todo)]
print("clip mới:", len(jobs))
if jobs:
    print("id đầu:", jobs[0][0], jobs[0][1]["file"])
    print("id cuối:", jobs[-1][0], jobs[-1][1]["file"])
if DRY:
    print("DRY: không ghi gì.")

def extract(c, cw, ch):
    d = c["duration_s"]; ts = [round(d * (k + 0.5) / N, 2) for k in range(N)]
    frames, hashes, fails = [], [], []
    for k, t in enumerate(ts):
        r = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", os.path.join(SRC, c["file"]),
                            "-map", "0:v:0", "-frames:v", "1",
                            "-vf", f"scale={cw}:{ch}", "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True)
        if r.returncode != 0 or not r.stdout:
            fails.append(k)
        im = Image.open(io.BytesIO(r.stdout)).convert("RGB") if r.stdout else Image.new("RGB", (cw, ch))
        frames.append(im); hashes.append(phash(im))
    sheet = Image.new("RGB", (cw * COLS, ch * ROWS), "white"); dr = ImageDraw.Draw(sheet)
    font = tim_font()
    for k, im in enumerate(frames):
        x, y = (k % COLS) * cw, (k // COLS) * ch
        sheet.paste(im.resize((cw, ch)), (x, y))
        dr.rectangle([x, y, x + 92, y + 34], fill="black"); dr.text((x + 6, y + 3), f"{ts[k]:.1f}s", fill="yellow", font=font)
    return sheet, ts, hashes, fails

def one(job):
    sid, c = job
    land = c["w"] > c["h"]
    cw, ch = (CW_N, CH_N) if land else (CW_D, CH_D)
    sheet, ts, hashes, fails = extract(c, cw, ch)
    sheet.save(os.path.join(OUT, sid + ".jpg"), quality=82)
    return {"id": sid, "file": c["file"], "times": ts, "phash": hashes}, [(sid, c["file"], k) for k in fails]

res, failed = [], []
if not DRY:
    os.makedirs(OUT, exist_ok=True)
    clash = [s for s, _ in jobs if os.path.exists(os.path.join(OUT, s + ".jpg"))]
    if clash:
        raise SystemExit("đã có file khung cũ, dừng để không đè: " + ", ".join(clash))
    with ThreadPoolExecutor(6) as ex:
        for row, fl in ex.map(one, jobs):
            res.append(row); failed.extend(fl)
    if failed:
        print("CẢNH BÁO ffmpeg lỗi (khung để đen):", failed)

merged = old + [{"id": s, "file": c["file"]} for s, c in jobs] if DRY else old + res

# kiểm cuối: id không trùng, liên tục
ids = [r["id"] for r in merged]
assert len(set(ids)) == len(ids), "id bị trùng"
assert ids == ["%03d" % i for i in range(1, len(ids) + 1)], "id không liên tục"
print("kiểm id: không trùng, liên tục 001..%s" % ids[-1])

if not DRY:
    tmp = os.path.join(HERE, "khung.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(merged, f, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(HERE, "khung.json"))
    with open(os.path.join(HERE, "danh-sach-moi.txt"), "w", encoding="utf-8") as f:
        for r in res:
            f.write("%s %s\n" % (r["id"], r["file"]))
    print("đã ghi khung.json, danh-sach-moi.txt, và", len(res), "tờ khung mới")
print("tổng khung.json:", len(merged))
