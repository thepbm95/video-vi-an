"""% đối tượng đang chạy bị thẻ (kính + hình) che, và % bề ngang hình trong khung.
Chạy sau compose.py: CAU_HINH=cau-hinh.json python -I overlap.py"""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np, cv2
from cfg import *
sys.stdout.reconfigure(encoding='utf-8')
meta = json.load(open(os.path.join(TMP, 'meta.json'), encoding='utf-8'))
K = [s['key'] for s in SEGS]
M = {k: np.load(os.path.join(TMP, 'final-%s.npy' % k)) > 0.5 for k in K}
C = meta['cards']; sl = meta['slab']; DW = meta['DW']
def card_cover(i, cy):
    c = C[i]; key = c['key']; a = M[key].astype(np.uint8)
    ys, xs = np.where(a > 0); c0 = ((xs.min() + xs.max() + 1) / 2.0, (ys.min() + ys.max() + 1) / 2.0)
    sc = (sl['x'] + 14 + DW / 2.0, cy) if c['side'] == 'L' else (sl['x'] + sl['w'] - 14 - DW / 2.0, cy)
    pivot = (sc[0] - c['sf'] * c['pivot_off'][0], sc[1] - c['sf'] * c['pivot_off'][1])
    R = cv2.getRotationMatrix2D(c0, c['ang'], c['sf']); R[0, 2] += pivot[0] - c0[0]; R[1, 2] += pivot[1] - c0[1]
    dish = cv2.warpAffine(a, R, (W, H), flags=cv2.INTER_NEAREST) > 0
    slab = np.zeros((H, W), bool); y0 = int(round(cy - sl['h'] / 2.0)); slab[y0:y0 + sl['h'], sl['x']:sl['x'] + sl['w']] = True
    return dish | slab, dish
def cov(k, parts): 
    r = np.zeros((H, W), bool)
    for p in parts: r |= p
    return round(float((M[k] & r).sum() / M[k].sum() * 100), 2)
cp = [card_cover(i, C[i]['cy_phase'])[0] for i in (0, 1)]
cf = [card_cover(i, C[i]['cy_final'])[0] for i in (0, 1, 2)]
ten = [s['name'] for s in SEGS]
out = {
 '%s đang chạy, thẻ 1 lúc tới nơi' % ten[0]: cov(K[0], [cp[0]]),
 '%s đang chạy, thẻ 1' % ten[1]: cov(K[1], [cp[0]]),
 '%s đang chạy, thẻ 2 lúc tới nơi' % ten[1]: cov(K[1], [cp[1]]),
 '%s đang chạy, thẻ 1+2 (trước khi chốt)' % ten[2]: cov(K[2], cp),
 '%s, 3 thẻ ở bố cục chốt (đã mờ + phủ màu, được phép che)' % ten[2]: cov(K[2], cf),
}
for k, v in out.items(): print(k, v, '%')
for c in C: print(c['key'], 'rong hinh', round(c['dish_w']), 'px =', round(c['dish_w'] / W * 100, 1), '% khung | cao hinh', round(c['dish_h']), '| cy pha', round(c['cy_phase'] or 0), '-> cuoi', round(c['cy_final']), '| chu', meta['size'], c['lines'])
json.dump(out, open(os.path.join(TMP, 'overlap.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
