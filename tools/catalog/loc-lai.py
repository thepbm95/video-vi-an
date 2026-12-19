"""Lọc lại am-thanh.jsonl theo luật mới (không chạy Whisper lại): gộp doan+bo, phân loại lại, cập nhật co_loi.
Luật: bỏ đoạn khi (nsp > 0.6 VÀ lp < -1.0), hoặc cr > 2.4, hoặc text rỗng, hoặc khớp câu bịa quen.
Chạy: python loc-lai.py [--ids 1-50]  (mặc định: mọi dòng). Ghi tạm rồi os.replace; đọc lại file ngay trước khi thay để không mất dòng nghe.py vừa nối."""
import argparse, json, os, re, sys, unicodedata
sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.abspath(os.environ.get("THU_MUC_LAM_VIEC", os.getcwd()))
P = os.path.join(HERE, "ket-qua", "am-thanh.jsonl")
CAU_BIA = ["hẹn gặp lại", "đăng ký kênh", "đăng kí kênh", "cảm ơn các bạn đã theo dõi", "cám ơn các bạn đã theo dõi",
           "subscribe", "like và share", "ghiền mì gõ", "phụ đề", "bấm chuông", "theo dõi kênh", "video tiếp theo",
           "la la school", "lalaschool", "chào tạm biệt quý vị", "kênh youtube", "cảm ơn các bạn cảm ơn"]
def chuan(s):
    s = unicodedata.normalize("NFC", s or "").lower()
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s)).strip()
def ly_do(d):
    t = chuan(d.get("text"))
    if not t: return "rỗng"
    for p in CAU_BIA:
        if chuan(p) in t: return "câu bịa: " + p
    if (d.get("nsp") or 0) > 0.6 and (d.get("lp") or 0) < -1.0: return "no_speech_prob>0.6 và avg_logprob<-1.0"
    if (d.get("cr") or 0) > 2.4: return "compression_ratio>2.4"
    return None
def loc(o):
    doan, bo = [], []
    for d in sorted((o.get("doan") or []) + (o.get("bo") or []), key=lambda x: (x.get("t0", 0), x.get("t1", 0))):
        d = {k: v for k, v in d.items() if k != "ly_do"}
        l = ly_do(d)
        if l: d["ly_do"] = l; bo.append(d)
        else: doan.append(d)
    o["doan"], o["bo"], o["co_loi"] = doan, bo, len(doan) > 0
    return o
ap = argparse.ArgumentParser(); ap.add_argument("--ids"); a = ap.parse_args()
chon = None
if a.ids:
    chon = set()
    for part in a.ids.split(","):
        x, _, y = part.partition("-"); chon.update(range(int(x), int(y or x) + 1))
lines = open(P, encoding="utf-8").read().splitlines()
out, doi = [], []
for ln in lines:
    if not ln.strip(): continue
    o = json.loads(ln)
    if "loi" not in o and (chon is None or int(o["id"]) in chon):
        truoc = o.get("co_loi"); o = loc(o)
        if truoc != o["co_loi"]: doi.append(f'{o["id"]}: {truoc}->{o["co_loi"]}')
    out.append(json.dumps(o, ensure_ascii=False))
moi = open(P, encoding="utf-8").read().splitlines()[len(lines):]  # dòng nghe.py nối thêm trong lúc lọc
out += [l for l in moi if l.strip()]
open(P + ".tmp", "w", encoding="utf-8").write("\n".join(out) + "\n"); os.replace(P + ".tmp", P)
print("đổi co_loi:", ", ".join(doi) or "không"); print("tổng dòng", len(out), "| thêm trong lúc lọc", len(moi))
