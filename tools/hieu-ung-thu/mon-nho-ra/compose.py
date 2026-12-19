"""Dựng video "thực đơn chốt video": 3 thẻ ngang bằng nhau (kính mờ kem trên nền màu nhấn), hình đối tượng to
(>= 40 % khung, "nhô ra" khỏi thẻ), zig-zag trái/phải. Khi thẻ 3 vào, nền (video đang chạy) mờ đi + phủ màu nhấn,
cả bộ trượt về bố cục cuối. Khoảng cách giữa các hộp bao (thẻ gộp hình + viền trắng) tính theo HỘP BAO, không theo
chiều cao thẻ: bề ngang hình tự giảm dần (từ 490 px) tới khi 3 hộp + 2 khe >= 42 px lọt vùng 10 % -> 78 % chiều cao.
Chạy: CAU_HINH=cau-hinh.json python -I compose.py -> tmp/video.mp4 (chưa nhạc; ghép nhạc bằng ffmpeg).
Cần đã chạy prep.py và build_masks.py."""
import os, sys, subprocess, json, itertools
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import numpy as np, cv2
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from cfg import *
sys.stdout.reconfigure(encoding='utf-8')

FREEZE_EXTRA = 5; OUTLINE_N = 5; FLIGHT = 15; FADE_END = 12; TEXT_IN = 6
# màu lấy từ cấu hình (mục "mau")
ACCENT = MAU['nhan']            # màu nhấn phủ màn kết (trên)
ACCENT2 = MAU['nhan2']          # màu nhấn dần xuống dưới
CREAM = MAU['kem']              # kính thẻ ở màn kết
DARK = MAU['toi']               # viền/bóng chữ
OVERLAY_A = 0.66                # lớp phủ màu nhấn 66 %
BLUR_SIG = 36                   # do mo nen (px)

SW = 900; SH = 280; PAD_X = 14; GAP_T = 18   # the (kinh): rong 900 (= vung an toan), cao 280, bang nhau
DW = 490                                      # bề ngang hình trong thẻ (tự giảm dần để 3 hộp bao lọt vùng 10 % -> 78 %)
TW = SW - PAD_X - DW - GAP_T - 26             # vung chu
OUT_R = 14; MARG = OUT_R + 90

def clamp01(x): return max(0.0, min(1.0, x))
def ease_out(p): return 1 - (1 - p) ** 3
def font_at(size):
    f = ImageFont.truetype(FONT, size)
    try:
        f.set_variation_by_axes([800])   # font biến thiên: đậm 800
    except Exception:
        pass                              # font tĩnh: dùng như có
    return f

def layouts(name):
    words = name.split(); out = [[name]]
    if len(words) >= 4:
        for c in range(2, len(words) - 1):
            out.append([' '.join(words[:c]), ' '.join(words[c:])])
    return out
def fits(lines, size):
    f = font_at(size); return max(f.getlength(l) for l in lines) <= TW
def best_size(name, cap=64):
    res = []
    for lines in layouts(name):
        for size in range(cap, 33, -1):
            if fits(lines, size): res.append((size, lines)); break
    one = [r for r in res if len(r[1]) == 1]
    if one and one[0][0] >= 54: return one[0][0]
    two = [r for r in res if len(r[1]) == 2]
    return max(r[0] for r in (two or res))
def pick_layout(name, size):
    c = [(len(l), abs(len(l[0]) - len(l[-1])), l) for l in layouts(name) if fits(l, size)]
    c.sort(key=lambda t: (t[0], t[1])); return c[0][2]

def text_layer(lines, size):
    f = font_at(size); lh = int(size * 1.14); th = lh * len(lines) + 12
    base = Image.new('RGBA', (TW, th), (0, 0, 0, 0)); sh = Image.new('RGBA', (TW, th), (0, 0, 0, 0))
    d = ImageDraw.Draw(base); ds = ImageDraw.Draw(sh)
    for i, l in enumerate(lines):
        x = (TW - f.getlength(l)) / 2; y = 4 + i * lh
        ds.text((x + 2, y + 4), l, font=f, fill=DARK + (230,), stroke_width=4, stroke_fill=DARK + (230,))
        d.text((x, y), l, font=f, fill=(255, 255, 255, 255))
    out = Image.alpha_composite(sh.filter(ImageFilter.GaussianBlur(3)), base)
    arr = np.asarray(out).astype(np.float32) / 255.0
    arr[:, :, :3] *= arr[:, :, 3:4]
    return arr, th

def rot_mat(center, ang, s): return cv2.getRotationMatrix2D(center, ang, s)

class Cutout:
    def __init__(self, key, rotate=False):
        fr = np.array(Image.open(os.path.join(TMP, 'frz-%s.png' % key)).convert('RGB'))
        a = np.load(os.path.join(TMP, 'final-%s.npy' % key)).astype(np.float32)
        self.a = a
        ys, xs = np.where(a > 0.5)
        self.bx0, self.bx1, self.by0, self.by1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
        self.c0 = ((self.bx0 + self.bx1) / 2.0, (self.by0 + self.by1) / 2.0)
        self.ang = 0.0
        if rotate:
            pts = np.stack([xs, ys], 1).astype(np.float32)[::7]
            mean = pts.mean(0); u, s_, vt = np.linalg.svd(pts - mean, full_matrices=False)
            phi = float(np.degrees(np.arctan2(vt[0][1], vt[0][0])))
            while phi > 45: phi -= 180
            while phi <= -45: phi += 180
            self.ang = phi
        cs, _ = cv2.findContours((a > 0.5).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cpts = max(cs, key=len)[:, 0, :].astype(np.float32)
        M = rot_mat(self.c0, self.ang, 1.0)
        rp = cpts @ M[:, :2].T + M[:, 2]
        self.rx0, self.rx1, self.ry0, self.ry1 = rp[:, 0].min(), rp[:, 0].max(), rp[:, 1].min(), rp[:, 1].max()
        self.bw, self.bh = self.rx1 - self.rx0, self.ry1 - self.ry0
        self.off = ((self.rx0 + self.rx1) / 2.0 - self.c0[0], (self.ry0 + self.ry1) / 2.0 - self.c0[1])
        x0, y0, x1, y1 = self.bx0 - MARG, self.by0 - MARG, self.bx1 + MARG, self.by1 + MARG
        cw, ch = x1 - x0, y1 - y0
        def crop(arr2):
            out = np.zeros((ch, cw) + arr2.shape[2:], arr2.dtype)
            sx0, sy0, sx1, sy1 = max(x0, 0), max(y0, 0), min(x1, W), min(y1, H)
            out[sy0 - y0:sy1 - y0, sx0 - x0:sx1 - x0] = arr2[sy0:sy1, sx0:sx1]
            return out
        ac = crop(a); fc = crop(fr).astype(np.float32)
        self.dish = np.dstack([fc * ac[:, :, None], ac]).astype(np.float32)
        binm = (ac > 0.5).astype(np.uint8)
        # vien trang DEU quanh hinh (ke ca doc canh cham bien khung: vung ngoai khung duoc coi la nen trong)
        dil = cv2.dilate(binm, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * OUT_R + 1, 2 * OUT_R + 1)))
        outline = cv2.GaussianBlur(dil.astype(np.float32), (0, 0), 1.2)
        sh = cv2.GaussianBlur(dil.astype(np.float32), (0, 0), 16.0)
        shadow = cv2.warpAffine(sh, np.float32([[1, 0, 0], [0, 1, 16]]), (cw, ch))
        self.stack_a = self.dish
        self.stack_b = np.dstack([outline, shadow]).astype(np.float32)
        self.cw, self.ch = cw, ch
        self.cc = (self.c0[0] - x0, self.c0[1] - y0)
        self.sf = DW / self.bw
        self.dw, self.dh = self.bw * self.sf, self.bh * self.sf

    def render(self, s, ang, px, py, fade):
        nw, nh = max(2, int(round(self.cw * s))), max(2, int(round(self.ch * s)))
        if abs(s - 1.0) < 1e-6: da, db = self.stack_a, self.stack_b
        else:
            interp = cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR
            da = cv2.resize(self.stack_a, (nw, nh), interpolation=interp)
            db = cv2.resize(self.stack_b, (nw, nh), interpolation=interp)
        ccx, ccy = self.cc[0] * s, self.cc[1] * s
        if abs(ang) < 1e-6:
            x = int(round(px - ccx)); y = int(round(py - ccy))
        else:
            Dg = int(np.ceil(np.hypot(nw, nh))) + 4
            M = rot_mat((ccx, ccy), ang, 1.0); M[0, 2] += Dg / 2.0 - ccx; M[1, 2] += Dg / 2.0 - ccy
            da = cv2.warpAffine(da, M, (Dg, Dg), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
            db = cv2.warpAffine(db, M, (Dg, Dg), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
            x = int(round(px - Dg / 2.0)); y = int(round(py - Dg / 2.0))
        ao = db[:, :, 0] * fade; asd = db[:, :, 1] * 0.55 * fade
        C = 255.0 * ao[:, :, None] * np.ones((1, 1, 3), np.float32)
        A = ao + asd * (1 - ao)
        ad = da[:, :, 3]
        C = da[:, :, :3] + C * (1 - ad[:, :, None]); A = ad + A * (1 - ad)
        return C, A, x, y

def over(frame, C, A, x, y):
    h, w = A.shape
    x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, W), min(y + h, H)
    if x1 <= x0 or y1 <= y0: return
    c = C[y0 - y:y1 - y, x0 - x:x1 - x]; a = A[y0 - y:y1 - y, x0 - x:x1 - x]
    reg = frame[y0:y1, x0:x1].astype(np.float32)
    frame[y0:y1, x0:x1] = np.clip(reg * (1 - a[:, :, None]) + c + 0.5, 0, 255).astype(np.uint8)

SLAB_X = SAFE['left']
_R = 40
_m = Image.new('L', (SW * 4, SH * 4), 0)
ImageDraw.Draw(_m).rounded_rectangle((0, 0, SW * 4 - 1, SH * 4 - 1), radius=_R * 4, fill=255)
SLAB_MASK = np.asarray(_m.resize((SW, SH), Image.LANCZOS)).astype(np.float32) / 255.0
SLAB_RING = np.clip(SLAB_MASK - cv2.erode(SLAB_MASK, np.ones((5, 5), np.uint8)), 0, 1)
_SM = 44
_sm = np.zeros((SH + 2 * _SM, SW + 2 * _SM), np.float32); _sm[_SM:_SM + SH, _SM:_SM + SW] = SLAB_MASK
_sm = cv2.GaussianBlur(_sm, (0, 0), 14)
SLAB_SHADOW = cv2.warpAffine(_sm, np.float32([[1, 0, 0], [0, 1, 12]]), (_sm.shape[1], _sm.shape[0]))
SLAB_LIGHT = np.broadcast_to(np.linspace(0.16, 0.04, SH, dtype=np.float32)[:, None, None], (SH, SW, 1)).copy()

class Card:
    def __init__(self, seg, cut, side, size):
        self.seg = seg; self.cut = cut; self.side = side
        self.sf, self.dw, self.dh = cut.sf, cut.dw, cut.dh
        self.lines = pick_layout(seg['name'], size); self.size = size
        self.text, self.th = text_layer(self.lines, size)
        self.cy = 0.0
    def iy(self): return int(round(self.cy - SH / 2.0))
    def slot_center(self):
        cx = SLAB_X + PAD_X + DW / 2.0 if self.side == 'L' else SLAB_X + SW - PAD_X - DW / 2.0
        return (cx, self.cy)
    def final_pivot(self):
        sc = self.slot_center()
        return (sc[0] - self.sf * self.cut.off[0], sc[1] - self.sf * self.cut.off[1])
    def text_origin(self):
        tx = SLAB_X + (PAD_X + DW + GAP_T if self.side == 'L' else 26)
        return tx, self.cy - self.th / 2.0
    def draw(self, frame, ca, kt):
        y0c = self.iy(); x = SLAB_X
        sx0, sy0 = x - _SM, y0c - _SM
        x0, y0, x1, y1 = max(sx0, 0), max(sy0, 0), min(sx0 + SLAB_SHADOW.shape[1], W), min(sy0 + SLAB_SHADOW.shape[0], H)
        reg = frame[y0:y1, x0:x1].astype(np.float32)
        reg *= (1 - 0.38 * ca * SLAB_SHADOW[y0 - sy0:y1 - sy0, x0 - sx0:x1 - sx0])[:, :, None]
        frame[y0:y1, x0:x1] = np.clip(reg + 0.5, 0, 255).astype(np.uint8)
        pad = 40
        cx0, cy0, cx1, cy1 = x - pad, y0c - pad, x + SW + pad, y0c + SH + pad
        crop = cv2.copyMakeBorder(frame[max(cy0, 0):min(cy1, H), max(cx0, 0):min(cx1, W)],
                                  max(0 - cy0, 0), max(cy1 - H, 0), max(0 - cx0, 0), max(cx1 - W, 0), cv2.BORDER_REFLECT)
        bl = cv2.GaussianBlur(crop, (0, 0), 20)[pad:pad + SH, pad:pad + SW].astype(np.float32)
        gray = bl.mean(axis=2, keepdims=True); bl = bl * 0.55 + gray * 0.45
        dark = np.array([22, 24, 30], np.float32); cream = np.array(CREAM, np.float32)
        tint = dark * (1 - kt) + cream * kt                      # nen toi -> kem nhat khi vao man ket
        w = 0.32 * (1 - kt) + 0.24 * kt
        glass = bl * (1 - w) + tint * w
        lt = SLAB_LIGHT * (1 - 0.5 * kt)
        glass = glass * (1 - lt) + 255.0 * lt
        m = (SLAB_MASK * ca)[:, :, None]
        reg = frame[y0c:y0c + SH, x:x + SW].astype(np.float32)
        reg = reg * (1 - m) + glass * m
        rc = np.array((255, 255, 255), np.float32) * (1 - kt) + np.array((255, 246, 226), np.float32) * kt   # vien kem manh
        ring = (SLAB_RING * (0.38 + 0.3 * kt) * ca)[:, :, None]
        reg = reg * (1 - ring) + rc * ring
        frame[y0c:y0c + SH, x:x + SW] = np.clip(reg + 0.5, 0, 255).astype(np.uint8)
    def draw_text(self, frame, t):
        if t <= 0: return
        al = clamp01(t); off = int(round((1 - ease_out(al)) * 10))
        tx, ty = self.text_origin()
        arr = self.text
        over(frame, arr[:, :, :3] * 255.0 * al, arr[:, :, 3] * al, int(round(tx)), int(round(ty)) + off)

class Seg:
    def __init__(self, cfg, S):
        self.cfg = cfg; self.S = S; self.k = cfg['k']; self.n = cfg['n']
        self.mm = np.memmap(os.path.join(RAW, cfg['key'] + '.u8'), np.uint8, 'r', shape=(self.n, H, W, 3))
        self.len = self.n + FREEZE_EXTRA; self.E = S + self.k
    def base(self, g):
        m = g - self.S
        idx = m if m <= self.k else (self.k if m <= self.k + FREEZE_EXTRA else m - FREEZE_EXTRA)
        return np.array(self.mm[min(idx, self.n - 1)])

_gy = np.linspace(0, 1, H, dtype=np.float32)[:, None, None]
OVER_COL = (np.array(ACCENT, np.float32) * (1 - _gy * 0.5) + np.array(ACCENT2, np.float32) * (_gy * 0.5))   # màu nhấn -> màu nhấn 2 dần xuống dưới
OVER_COL = np.broadcast_to(OVER_COL, (H, W, 3)).astype(np.float32)

def brown_blur(frame, k):
    """Nền mờ + phủ màu nhấn với độ mạnh k (0..1)."""
    sm = cv2.resize(frame, (W // 4, H // 4), interpolation=cv2.INTER_AREA)
    sm = cv2.GaussianBlur(sm, (0, 0), BLUR_SIG / 4.0, borderType=cv2.BORDER_REFLECT)
    bl = cv2.resize(sm, (W, H), interpolation=cv2.INTER_CUBIC).astype(np.float32)
    tgt = bl * (1 - OVERLAY_A) + OVER_COL * OVERLAY_A
    return np.clip(frame.astype(np.float32) * (1 - k) + tgt * k + 0.5, 0, 255).astype(np.uint8)

ZONE_TOP, ZONE_BOT = int(0.10 * H), int(0.78 * H)   # 192 -> 1497: vung chot (tranh dai chu TikTok duoi cung)
MIN_GAP = 42; OUTLINE_PAD = 14

def box_heights(cuts, dw):
    out = []
    for s in SEGS:
        c = cuts[s['key']]; out.append(max(SH, c.bh * dw / c.bw + 2 * OUTLINE_PAD))   # hop bao = the U hinh (ke ca vien trang)
    return out

def main(out_path, meta_path):
    global DW, TW
    cuts = {s['key']: Cutout(s['key'], rotate=bool(s.get('xoay'))) for s in SEGS}
    # chon be ngang hinh lon nhat (<= 490) sao cho 3 hop bao + 2 khe >= 40 px lot vung chot
    dw = 490
    while sum(box_heights(cuts, dw)) + 2 * MIN_GAP > ZONE_BOT - ZONE_TOP: dw -= 2
    DW = dw; TW = SW - PAD_X - DW - GAP_T - 26
    for c in cuts.values(): c.sf = DW / c.bw; c.dw = c.bw * c.sf; c.dh = c.bh * c.sf
    sides = ['L', 'R', 'L']
    size = 60                                     # cỡ chữ
    cards = [Card(s, cuts[s['key']], sd, size) for s, sd in zip(SEGS, sides)]
    d = [c.dh for c in cards]
    # bo cuc cuoi: 3 hop bao (the U hinh) cach deu, trai tu 10 % den 78 % chieu cao
    top, bot = SAFE['top'], H - SAFE['bottom']
    hb = box_heights(cuts, DW)
    gap = (ZONE_BOT - ZONE_TOP - sum(hb)) / 2.0
    t1 = ZONE_TOP; t2 = t1 + hb[0] + gap; t3 = t2 + hb[1] + gap
    cyf = [t1 + hb[0] / 2.0, t2 + hb[1] / 2.0, t3 + hb[2] / 2.0]
    boxes = [(t1, t1 + hb[0]), (t2, t2 + hb[1]), (t3, t3 + hb[2])]
    # giai đoạn 1-2: thẻ ở trên cùng, không che đối tượng đang chạy (dau_y = y px của mép trên đối tượng đang chạy)
    cy1a = top + d[0] / 2.0
    cy2a = min(SEGS[1].get('dau_y', 935) - d[1] / 2.0, cy1a + 330)
    cya = [cy1a, cy2a, None]
    for i, c in enumerate(cards):
        assert ZONE_TOP - 1e-6 <= cyf[i] - d[i] / 2.0 and cyf[i] + d[i] / 2.0 <= ZONE_BOT + 1e-6, (i, cyf[i], d[i])
        assert c.slot_center()[0] - DW / 2.0 >= SAFE['left'] - 1 and c.slot_center()[0] + DW / 2.0 <= W - SAFE['right'] + 1
    print('cỡ chữ', size, [c.lines for c in cards], 'cao hinh', [round(x) for x in d], 'rong hinh', DW, '=', round(DW / W * 100, 1), '% khung', 'cy a', cya, 'cy cuoi', cyf, 'hop bao', boxes, 'khe', gap, flush=True)
    segs = []; S = 0
    for cfg in SEGS:
        sg = Seg(cfg, S); segs.append(sg); S += sg.len
    T = S; E3 = segs[2].E; slide0 = E3 + FREEZE_EXTRA
    meta = dict(boxes=boxes, gap=gap, T=T, S=[s.S for s in segs], E=[s.E for s in segs], k=[s.k for s in segs], n=[s.n for s in segs], slide0=slide0,
                arrive=[s.E + FREEZE_EXTRA + FLIGHT for s in segs], slab=dict(x=SLAB_X, w=SW, h=SH), DW=DW, size=size,
                cards=[dict(key=c.seg['key'], side=c.side, lines=c.lines, cy_phase=cya[i], cy_final=cyf[i], dish_w=c.dw, dish_h=c.dh, sf=c.sf, ang=c.cut.ang, pivot_off=list(c.cut.off)) for i, c in enumerate(cards)])
    json.dump(meta, open(meta_path, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print('tong khung', T, 'giay', T / FPS, meta['E'], meta['arrive'], flush=True)
    enc = subprocess.Popen(['ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', '%dx%d' % (W, H),
                            '-r', str(FPS), '-i', '-', '-vf', 'scale=out_color_matrix=bt709:out_range=tv,format=yuv420p',
                            '-c:v', 'libx264', '-preset', 'slow', '-crf', '16', '-colorspace', 'bt709', '-color_primaries', 'bt709',
                            '-color_trc', 'bt709', '-color_range', 'tv', '-movflags', '+faststart', out_path], stdin=subprocess.PIPE)
    endcol = np.array(MAU['cuoi'], np.float32)
    for g in range(T):
        si = max(i for i, s in enumerate(segs) if s.S <= g)
        frame = segs[si].base(g)
        kt = ease_out(clamp01((g - slide0) / float(FLIGHT)))        # nhip chung: nen mo + nau, bo cuc truot
        if g > slide0: frame = brown_blur(frame, kt)
        cards[0].cy = cya[0] + (cyf[0] - cya[0]) * kt
        cards[1].cy = cya[1] + (cyf[1] - cya[1]) * kt
        cards[2].cy = cyf[2]
        flying = []
        for i, (sg, c) in enumerate(zip(segs, cards)):
            j = g - sg.E
            if j < 0: continue
            cut = c.cut
            if j < FREEZE_EXTRA + 1:
                flying.append((cut, 1.0, 0.0, cut.c0[0], cut.c0[1], clamp01((j + 1) / float(OUTLINE_N)))); continue
            f = j - FREEZE_EXTRA; p = clamp01(f / float(FLIGHT)); pe = ease_out(p)
            ca = clamp01((p - 0.5) / 0.5)
            if ca > 0: c.draw(frame, ca, kt)
            fp = c.final_pivot()
            s = 1 + (c.sf - 1) * pe; ang = cut.ang * pe
            flying.append((cut, s, ang, cut.c0[0] + (fp[0] - cut.c0[0]) * pe, cut.c0[1] + (fp[1] - cut.c0[1]) * pe, 1.0))
            tt = (f - FLIGHT) / float(TEXT_IN)
            if tt > 0: c.draw_text(frame, tt)
        for cut, s, ang, px, py, fade in flying:
            C, A, x, y = cut.render(s, ang, px, py, fade)
            over(frame, C, A, x, y)
        if g >= T - FADE_END:
            f = (T - 1 - g) / float(FADE_END)
            frame = np.clip(frame.astype(np.float32) * f + endcol * (1 - f) + 0.5, 0, 255).astype(np.uint8)
        enc.stdin.write(np.ascontiguousarray(frame).tobytes())
        if g % 60 == 0: print('khung', g, flush=True)
    enc.stdin.close(); enc.wait()
    print('xong', T)

if __name__ == '__main__':
    main(os.path.join(TMP, 'video.mp4'), os.path.join(TMP, 'meta.json'))
