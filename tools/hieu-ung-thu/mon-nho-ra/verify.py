"""Kiểm khung đóng băng trùng khung cắt (số điểm ảnh lệch trung bình 0-255, nền xa đối tượng).
Chạy: CAU_HINH=cau-hinh.json python -I verify.py video.mp4 (video dựng bởi compose.py)"""
import os, sys, json, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np, cv2
from cfg import *
sys.stdout.reconfigure(encoding='utf-8')
v = sys.argv[1]
meta = json.load(open(os.path.join(TMP, 'meta.json'), encoding='utf-8'))
def get(n):
    b = subprocess.run([os.environ.get('FFMPEG', 'ffmpeg'), '-v', 'error', '-i', v, '-vf', 'select=eq(n\\,%d)' % n, '-frames:v', '1', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], capture_output=True).stdout
    return np.frombuffer(b, np.uint8).reshape(H, W, 3).astype(np.float32)
for i, s in enumerate(SEGS):
    E = meta['E'][i]; k = meta['k'][i]; n = meta['n'][i]
    mm = np.memmap(os.path.join(RAW, s['key'] + '.u8'), np.uint8, 'r', shape=(n, H, W, 3))
    a = np.load(os.path.join(TMP, 'final-%s.npy' % s['key'])) > 0.5
    far = ~cv2.dilate(a.astype(np.uint8), np.ones((181, 181), np.uint8)).astype(bool)
    for j in range(i):   # the da hien (giai doan 2): loai vung the
        cy = meta['cards'][j]['cy_phase']
        far[max(int(cy - 300), 0):int(cy + 300), :] = False
    inner = cv2.erode(a.astype(np.uint8), np.ones((51, 51), np.uint8)).astype(bool)
    F = {d: get(E + d) for d in (-1, 0, 5, 6)}
    ref = {d: mm[k + d].astype(np.float32) for d in (-1, 0, 1)}
    md = lambda x, y, m: round(float(np.abs(x - y)[m].mean()), 2)
    print(s['name'], 'E', E, 'giay nguon', round(s['a'] + k / 30.0, 3))
    print('  E vs E+5 (dong bang) nen xa mon', md(F[0], F[5], far), '| trong long mon', md(F[0], F[5], inner))
    print('  buoc thuong E-1 -> E', md(F[-1], F[0], far), '| nhap lai E+5 -> E+6', md(F[5], F[6], far))
    print('  E vs nguon', md(F[0], ref[0], far), '| E+5 vs nguon khung cat', md(F[5], ref[0], far), '| E-1 vs nguon k-1', md(F[-1], ref[-1], far), '| E+6 vs nguon k+1', md(F[6], ref[1], far))
    cv2.imwrite(os.path.join(TMP, 'ver-%s.jpg' % s['key']), cv2.cvtColor(np.concatenate([F[-1], F[0], F[5], F[6]], 1)[::3, ::3].astype(np.uint8), cv2.COLOR_RGB2BGR))
