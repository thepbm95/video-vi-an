"""Đo thông số mọi clip trong thư mục clip gốc (chỉ đọc) bằng ffprobe. Ghi thong-so.json vào thư mục làm việc.
Dùng: NGUON_CLIP=./source THU_MUC_LAM_VIEC=./lam-viec python do-thong-so.py"""
import json, os, subprocess, sys, zipfile, glob
# Thư mục clip gốc (chỉ đọc) và thư mục làm việc (thong-so.json, khung.json, khung/, ket-qua/):
#   biến NGUON_CLIP (mặc định ./source) và THU_MUC_LAM_VIEC (mặc định thư mục hiện tại)
SRC = os.environ.get("NGUON_CLIP", "source")
HERE = os.path.abspath(os.environ.get("THU_MUC_LAM_VIEC", os.getcwd()))
os.makedirs(HERE, exist_ok=True)
OUT = os.path.join(HERE, "thong-so.json")
rows = []
for name in sorted(os.listdir(SRC)):
    p = os.path.join(SRC, name)
    if not os.path.isfile(p) or not name.lower().endswith((".mov", ".mp4")):
        continue
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", p],
                       capture_output=True, text=True, encoding="utf-8")
    try:
        j = json.loads(r.stdout)
    except Exception:
        rows.append({"file": name, "error": r.stderr[-300:]}); continue
    v = next((s for s in j.get("streams", []) if s.get("codec_type") == "video"), {})
    a = any(s.get("codec_type") == "audio" for s in j.get("streams", []))
    rot = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd: rot = int(sd["rotation"])
    if "rotate" in v.get("tags", {}): rot = int(v["tags"]["rotate"])
    w, h = v.get("width"), v.get("height")
    if rot in (90, -90, 270, -270): w, h = h, w
    fr = v.get("avg_frame_rate", "0/1"); n, d = fr.split("/"); fps = round(int(n) / int(d), 2) if int(d) else 0
    tags = j.get("format", {}).get("tags", {})
    rows.append({"file": name, "size_mb": round(os.path.getsize(p) / 2**20, 1),
                 "duration_s": round(float(j["format"].get("duration", 0)), 2), "w": w, "h": h, "fps": fps,
                 "codec": v.get("codec_name"), "hdr": v.get("color_transfer") in ("arib-std-b67", "smpte2084"),
                 "audio": a, "created": tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time"),
                 "camera": tags.get("com.apple.quicktime.model") or tags.get("com.apple.quicktime.make"),
                 "mtime": os.path.getmtime(p)})
# zip: so tên + cỡ với file đã giải nén
zipinfo = []
for z in sorted(glob.glob(os.path.join(SRC, "*.zip"))):
    for i in zipfile.ZipFile(z).infolist():
        fn = i.filename
        try: fn = fn.encode("cp437").decode("utf-8") if not (i.flag_bits & 0x800) else fn
        except Exception: pass
        p = os.path.join(SRC, fn)
        zipinfo.append({"zip": os.path.basename(z), "file": fn, "size": i.file_size,
                        "extracted_same_size": os.path.isfile(p) and os.path.getsize(p) == i.file_size})
json.dump({"clips": rows, "zip": zipinfo}, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(len(rows), "clips;", sum(z["extracted_same_size"] for z in zipinfo), "/", len(zipinfo), "zip entries already extracted")
