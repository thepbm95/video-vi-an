"""Cấu hình chung demo "đối tượng nhô ra khỏi thẻ" (3 đối tượng, thẻ ngang, bố cục chốt cuối video).

Mọi đường dẫn và nội dung lấy từ MỘT file JSON (xem cau-hinh-vi-du.json), chỉ định bằng biến môi trường
CAU_HINH hoặc mặc định ./cau-hinh.json trong thư mục hiện tại. Không có đường dẫn máy nào trong mã.
"""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
_CFG_PATH = os.environ.get("CAU_HINH", "cau-hinh.json")
if not os.path.isfile(_CFG_PATH):
    raise SystemExit("Thiếu file cấu hình: %s (đặt biến CAU_HINH hoặc tạo cau-hinh.json, mẫu: cau-hinh-vi-du.json)" % _CFG_PATH)
CFG = json.load(open(_CFG_PATH, encoding="utf-8"))

TMP = os.path.abspath(CFG.get("tmp", os.path.join(HERE, "tmp")))      # mặt nạ, khung cắt, meta
RAW = os.path.abspath(CFG.get("raw", os.path.join(TMP, "raw")))       # khung thô giải mã (lớn, xoá được)
SRC = os.path.abspath(CFG["nguon"])                                   # thư mục clip gốc (chỉ đọc)
FONT = CFG["font"]                                                    # file .ttf (nên là font biến thiên có trục wght)
W, H, FPS = 1080, 1920, 30
SAFE = dict(left=60, right=120, top=200, bottom=480)                  # vùng an toàn chữ (px) cho khung 1080x1920

# Màu (RGB). nhan/nhan2: màu nhấn phủ màn kết (trên -> dưới); kem: kính thẻ ở màn kết; toi: viền/bóng chữ;
# cuoi: màu tắt dần cuối video.
_MAU = dict(nhan=(70, 90, 120), nhan2=(110, 120, 140), kem=(235, 225, 210), toi=(30, 30, 40), cuoi=(20, 24, 32))
_MAU.update({k: tuple(v) for k, v in CFG.get("mau", {}).items()})
MAU = _MAU

# Mỗi đối tượng: key, file, a, b (giây đoạn lấy), cut (giây khung cắt/đóng băng), ten (chữ trên thẻ),
# xoay (true nếu đối tượng nằm ngang cần xoay thẳng), mat_na: {"ten": ..., "isnet": số|null, "hoan_thien": "grow"|"ellipse"|null}
SEGS = CFG["doi_tuong"]
if len(SEGS) != 3:
    raise SystemExit("Bố cục hiện làm cho đúng 3 đối tượng")
for s in SEGS:
    s["n"] = int(round((s["b"] - s["a"]) * FPS))
    s["k"] = int(round((s["cut"] - s["a"]) * FPS))
    s["name"] = s["ten"]
