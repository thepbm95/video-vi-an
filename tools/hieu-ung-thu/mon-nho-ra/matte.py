"""Tách nền bằng onnxruntime (model isnet-general-use / birefnet-general).

Dùng: python -I matte.py <anh.png> <model> <ra_mask.png>

Thư mục model: biến MO_HINH_TACH_NEN (mặc định ~/.rembg/models), cấu trúc <thư mục>/<tên model>/<tên model>.onnx.
Model KHÔNG kèm trong gói này: tải riêng (xem README: giấy phép từng model khác nhau, người dùng tự kiểm).
"""
import os
import sys

import cv2
import numpy as np
import onnxruntime as ort
from PIL import Image

MODELS = os.environ.get("MO_HINH_TACH_NEN", os.path.join(os.path.expanduser("~"), ".rembg", "models"))
CFG = {
    "isnet-general-use": dict(std=(1.0, 1.0, 1.0), sigmoid=False),
    "birefnet-general-lite": dict(std=(0.229, 0.224, 0.225), sigmoid=True),
    "birefnet-general": dict(std=(0.229, 0.224, 0.225), sigmoid=True),
}
_sess = {}


def raw_alpha(img_rgb, model):
    """img_rgb: PIL RGB. Trả về alpha float 0..1 cùng cỡ với ảnh."""
    if model not in _sess:
        p = os.path.join(MODELS, model, model + ".onnx")
        if not os.path.isfile(p):
            raise SystemExit("Thiếu model tách nền: %s (xem README, mục cài model)" % p)
        _sess[model] = ort.InferenceSession(p, providers=["CPUExecutionProvider"])
    s = _sess[model]
    c = CFG[model]
    im = img_rgb.convert("RGB").resize((1024, 1024), Image.LANCZOS)
    a = np.asarray(im, dtype=np.float32)
    a = a / max(a.max(), 1e-6)
    mean = (0.485, 0.456, 0.406)
    t = np.stack([(a[:, :, i] - mean[i]) / c["std"][i] for i in range(3)], 0)[None].astype(np.float32)
    out = s.run(None, {s.get_inputs()[0].name: t})[0][:, 0]
    p = out[0]
    if c["sigmoid"]:
        p = 1 / (1 + np.exp(-p))
    else:
        p = (p - p.min()) / max(p.max() - p.min(), 1e-6)
    return cv2.resize(p.astype(np.float32), img_rgb.size, interpolation=cv2.INTER_LINEAR)


def clean(p, thr=0.5):
    """Giữ thành phần liên thông lớn nhất, lấp lỗ, mềm mép. Trả về alpha float 0..1."""
    b = (p > thr).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(b, connectivity=8)
    if n > 1:
        k = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
        b = (lab == k).astype(np.uint8)
    b = cv2.morphologyEx(b, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
    inv = (1 - b).astype(np.uint8)
    h, w = b.shape
    ff = inv.copy()
    m = np.zeros((h + 2, w + 2), np.uint8)
    for seed in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]:
        if ff[seed[1], seed[0]] == 1:
            cv2.floodFill(ff, m, seed, 2)
    b = np.where(ff == 1, 1, b).astype(np.uint8)
    b = cv2.morphologyEx(b, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    return cv2.GaussianBlur(b.astype(np.float32), (0, 0), 1.6)


if __name__ == "__main__":
    src, model, out = sys.argv[1:4]
    img = Image.open(src).convert("RGB")
    a = clean(raw_alpha(img, model))
    np.save(out.replace(".png", ".npy"), a.astype(np.float16))
    Image.fromarray((a * 255).astype(np.uint8)).save(out)
