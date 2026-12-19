"""Đo 3 hộp bao (thẻ gộp hình + viền), khe, % bề ngang hình, khoảng cách hình-hình nhỏ nhất ở bố cục chốt.
Chạy sau compose.py: CAU_HINH=cau-hinh.json python -I do-bo-cuc.py"""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np, cv2
from cfg import *
sys.stdout.reconfigure(encoding='utf-8')
meta = json.load(open(os.path.join(TMP, 'meta.json'), encoding='utf-8'))
C = meta['cards']; sl = meta['slab']; DW = meta['DW']
dishes = []; boxes = []
for i, c in enumerate(C):
    a = (np.load(os.path.join(TMP, 'final-%s.npy' % c['key'])) > 0.5).astype(np.uint8)
    ys, xs = np.where(a > 0); c0 = ((xs.min() + xs.max() + 1) / 2.0, (ys.min() + ys.max() + 1) / 2.0)
    cy = c['cy_final']
    sc = (sl['x'] + 14 + DW / 2.0, cy) if c['side'] == 'L' else (sl['x'] + sl['w'] - 14 - DW / 2.0, cy)
    pivot = (sc[0] - c['sf'] * c['pivot_off'][0], sc[1] - c['sf'] * c['pivot_off'][1])
    R = cv2.getRotationMatrix2D(c0, c['ang'], c['sf']); R[0, 2] += pivot[0] - c0[0]; R[1, 2] += pivot[1] - c0[1]
    dish = cv2.warpAffine(a, R, (W, H), flags=cv2.INTER_LINEAR) > 0
    dish = cv2.dilate(dish.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (29, 29))) > 0   # gom vien trang 14 px
    dishes.append(dish)
    y0 = int(round(cy - sl['h'] / 2.0)); slab = (sl['x'], y0, sl['x'] + sl['w'], y0 + sl['h'])
    yy, xx = np.where(dish)
    dbx = (xx.min(), yy.min(), xx.max() + 1, yy.max() + 1)
    box = (min(slab[0], dbx[0]), min(slab[1], dbx[1]), max(slab[2], dbx[2]), max(slab[3], dbx[3]))
    boxes.append(box)
    print(c['key'], 'hop bao x', box[0], '-', box[2], ' y', box[1], '-', box[3], '(cao', box[3] - box[1], ') | the y', slab[1], '-', slab[3], '| hinh (gom vien) x', dbx[0], '-', dbx[2], 'y', dbx[1], '-', dbx[3], '| rong hinh khong vien', round(c['dish_w']), 'px =', round(c['dish_w'] / W * 100, 1), '%')
for i in range(2): print('khe hop bao', i + 1, '-', i + 2, ':', boxes[i + 1][1] - boxes[i][3], 'px')
for i, j in ((0, 1), (1, 2), (0, 2)):
    d = cv2.distanceTransform((~dishes[j]).astype(np.uint8), cv2.DIST_L2, 5)
    print('khoang cach hinh-hinh (gom vien)', C[i]['key'], '-', C[j]['key'], ':', round(float(d[dishes[i]].min()), 1), 'px')
print('vung chot', meta['boxes'][0][0], '->', round(meta['boxes'][2][1]), ' = ', round(meta['boxes'][0][0] / H * 100, 1), '% ->', round(meta['boxes'][2][1] / H * 100, 1), '% chieu cao')
print('min x hop', min(b[0] for b in boxes), 'max x hop', max(b[2] for b in boxes), '(khung 0 -', W, ')')
