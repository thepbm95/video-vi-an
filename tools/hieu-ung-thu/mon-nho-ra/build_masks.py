
"""Dựng mặt nạ cho 3 đối tượng: ghép isnet-general-use (có đĩa) + birefnet-general (đối tượng sạch mép).
Chạy: CAU_HINH=cau-hinh.json python -I build_masks.py [khoá ...]
Sau khi chạy xem ảnh soát (viền hồng, ngoài mặt nạ tối) để chắc mặt nạ sạch trước khi dựng."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np, cv2
from PIL import Image
import matte

from cfg import TMP, SEGS

# khoá -> (tên file mặt nạ, ngưỡng isnet hoặc None, cách hoàn thiện: "grow" | "ellipse" | None), lấy từ cấu hình
#   grow    đĩa/khay hình chữ nhật sáng: lan theo vùng sáng, ít bão hoà, nối với đối tượng rồi khớp đa giác
#   ellipse đĩa tròn: khớp elip vào điểm vành đĩa
DISH = {s["key"]: (s["mat_na"]["ten"], s["mat_na"].get("isnet"), s["mat_na"].get("hoan_thien")) for s in SEGS}

def cached(img, model, key):
    f = os.path.join(TMP, 'raw-%s-%s.npy' % (model, key))
    if os.path.exists(f):
        return np.load(f).astype(np.float32)
    p = matte.raw_alpha(img, model)
    np.save(f, p.astype(np.float16))
    return p

def keep_main(b):
    n, lab, st, _ = cv2.connectedComponentsWithStats(b.astype(np.uint8), connectivity=8)
    k = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    return (lab == k).astype(np.uint8)

def fill_holes(b):
    h, w = b.shape
    inv = (1 - b).astype(np.uint8); m = np.zeros((h + 2, w + 2), np.uint8)
    ff = inv.copy()
    for s in [(0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)]:
        if ff[s[1], s[0]] == 1:
            cv2.floodFill(ff, m, s, 2)
    return np.where(ff == 1, 1, b).astype(np.uint8)

def connected_from(seed, light):
    """Cac diem sang noi lien voi mon (seed)."""
    both = np.maximum(seed, light).astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(both, connectivity=8)
    ids = np.unique(lab[seed > 0]); ids = ids[ids > 0]
    return np.isin(lab, ids).astype(np.uint8)

def add_ellipse(m, food):
    """Khop elip vao cac diem vanh dia (bien mat na xa bien mon va xa mep khung), them vao mat na."""
    h, w = m.shape
    big = keep_main(m)
    cs, _ = cv2.findContours(big, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    pts = max(cs, key=len)[:, 0, :].astype(np.float32)
    fb = cv2.dilate(food.astype(np.uint8), np.ones((3, 3), np.uint8)) - cv2.erode(food.astype(np.uint8), np.ones((3, 3), np.uint8))
    dist = cv2.distanceTransform((1 - fb).astype(np.uint8), cv2.DIST_L2, 3)
    keep = np.array([dist[int(y), int(x)] > 30 and 12 < x < w - 12 and 12 < y < h - 12 for x, y in pts])
    pts = pts[keep]
    for _ in range(4):
        e = cv2.fitEllipse(pts.reshape(-1, 1, 2))
        (cx, cy), (a, b), ang = e
        t = np.deg2rad(ang)
        dx, dy = pts[:, 0] - cx, pts[:, 1] - cy
        u = (dx * np.cos(t) + dy * np.sin(t)) / (a / 2); v = (-dx * np.sin(t) + dy * np.cos(t)) / (b / 2)
        r = np.abs(np.sqrt(u * u + v * v) - 1)
        pts = pts[r < max(np.median(r) * 2.5, 0.02)]
    ell = np.zeros_like(m); cv2.ellipse(ell, e, 1, -1)
    print('ellipse', e, len(pts))
    return np.maximum(m, ell)

def build(key):
    name, thr_is, mode = DISH[key]
    img = Image.open(os.path.join(TMP, 'frz-%s.png' % key)).convert('RGB')
    food = cached(img, 'birefnet-general', key) > 0.5
    m = food.copy()
    if thr_is is not None:
        m |= cached(img, 'isnet-general-use', key) > thr_is
    m = m.astype(np.uint8)
    if mode == 'grow':
        hsv = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2HSV)
        light = ((hsv[:, :, 2] > 105) & (hsv[:, :, 1] < 85)).astype(np.uint8)
        light = cv2.morphologyEx(light, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        g = connected_from(m, light)
        g = cv2.morphologyEx(g, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (61, 61)))
        g = fill_holes(keep_main(g))
        # dia chu nhat: khop hinh chu nhat xoay nho nhat quanh phan sang noi voi mon
        hull = cv2.convexHull(cv2.findNonZero(g))
        per = cv2.arcLength(hull, True)
        for eps in np.arange(0.01, 0.12, 0.005):
            quad = cv2.approxPolyDP(hull, eps * per, True)
            if len(quad) <= 5: break
        print('dinh da giac dia', len(quad), quad[:, 0].tolist())
        m = np.zeros_like(g); cv2.fillConvexPoly(m, quad.astype(np.int32), 1)
        m = np.maximum(m, g)
    elif mode == 'ellipse':
        m = add_ellipse(m, food)
    m = keep_main(m)
    m = cv2.morphologyEx(m, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (25, 25)))
    m = fill_holes(m)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9)))
    m = keep_main(m)
    # lam tron nhe bien (xoa khia nho cua mat na) roi lam mem mep
    m = (cv2.GaussianBlur(m.astype(np.float32), (0, 0), 7) > 0.5).astype(np.uint8)
    # co mép 3 px (bo vien toi/vet khay o mep) roi lam mem
    m = cv2.erode(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7)))
    # bo tròn các góc cho mat na cham bien khung (them le 0 ben ngoai khung roi mo bang elip r=30)
    hh, ww = m.shape
    if m[:3].any() or m[-3:].any() or m[:, :3].any() or m[:, -3:].any():
        P = 80
        mp = cv2.copyMakeBorder(m, P, P, P, P, cv2.BORDER_CONSTANT, value=0)
        mp = cv2.morphologyEx(mp, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (61, 61)))
        m = mp[P:P + hh, P:P + ww]
        m = keep_main(m)
    a = cv2.GaussianBlur(m.astype(np.float32), (0, 0), 1.3)
    np.save(os.path.join(TMP, 'final-%s.npy' % key), a.astype(np.float16))
    # anh soat: mep hong, ngoai mat na toi
    bgr = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR).astype(np.float32)
    u8 = (a * 255).astype(np.uint8)
    edge = cv2.dilate(cv2.Canny(u8, 50, 150), np.ones((4, 4), np.uint8))
    o = np.where(u8[:, :, None] < 20, bgr * 0.55, bgr)
    o = np.where(edge[:, :, None] > 0, np.array([255, 0, 255], np.float32), o)
    out = os.path.join(TMP, 'mat-na-%s.png' % name)
    cv2.imwrite(out, o.astype(np.uint8))
    print(key, out, int(m.sum()))

if __name__ == '__main__':
    for k in (sys.argv[1:] or DISH):
        build(k)
