# -*- coding: utf-8 -*-
"""Gộp xác suất AudioSet (527 lớp, mỗi cửa sổ 1 s) thành nhóm tiếng Việt.
Chỉ cần numpy, KHÔNG cần torch: chạy lại sau khi chỉnh ngưỡng mà không phải chạy model.
"""
import csv, json, os
import numpy as np

AQUI = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.path.abspath(os.environ.get("THU_MUC_MO_HINH", os.path.join(AQUI, "model")))
NHAN_CSV = os.path.join(MODEL_DIR, "home", "panns_data", "class_labels_indices.csv")

BUOC = 0.5   # bước giữa hai cửa sổ (s)
CUA_SO = 1.0  # độ dài cửa sổ (s)

# ===================== NGƯỠNG (chỉnh ở đây, rồi chạy nghe-nen.py --gop-lai) =====================
# Một cửa sổ thuộc nhóm khi điểm nhóm (= xác suất lớn nhất trong các lớp thành viên) >= ngưỡng nhóm.
# PANNs trả sigmoid riêng từng lớp nên xác suất thường thấp (0.1-0.4 đã là rõ).
NGUONG = {
    "xeo_chien": 0.15,
    "dao_thot":  0.15,
    "soi_rot":   0.20,
    "noi_xoong": 0.15,
    "loi_noi":   0.30,
    "dam_dong":  0.25,
    "nhac":      0.30,
    "may_quat":  0.25,
}
# Cổng âm lượng: cửa sổ có RMS < IM_DB (dBFS) coi là "im" dù model đoán gì (model hay nghe ra "nhạc/hát" trong
# tiếng ồn rất nhỏ, vd cảnh phòng vắng -43 dB). Cửa sổ đủ to nhưng không nhóm nào vượt ngưỡng -> "khac"
# (tiếng khác, chưa nhận ra: vd lửa bếp gầm bị nghe thành "Train"). Đặt KHAC_RIENG=False để gộp "khac" vào "im" như đề gốc.
IM_DB = -40.0
# Cổng Whisper cho loi_noi: PANNs hay báo "Speech" ở tiếng nền xì xào/máy hút, trong khi Whisper
# (ket-qua/am-thanh.jsonl, trường doan = đoạn lời ĐÃ GIỮ) mới là bằng chứng có lời thật. Cửa sổ loi_noi chỉ giữ nếu
# chồng thời gian với một đoạn Whisper (nới mỗi đầu LOI_BIEN giây). Không thì loi_noi của cửa sổ đó bị bỏ và cửa sổ
# xét tiếp nhóm cao kế tiếp vượt ngưỡng; không có thì khac / im theo luật cũ. LOI_CHONG_WHISPER=False để tắt.
LOI_CHONG_WHISPER = True
LOI_BIEN = 0.5
AM_THANH = os.path.join(os.path.abspath(os.environ.get("THU_MUC_LAM_VIEC", os.getcwd())), "ket-qua", "am-thanh.jsonl")
KHAC_RIENG = True
# Giữ tiếng gốc (theo đề):
NGON = ("xeo_chien", "dao_thot", "soi_rot", "noi_xoong")   # tiếng ngon
XAU = ("nhac", "dam_dong", "may_quat")                      # tiếng phá
NGON_CO = 40.0    # co: tiếng ngon chiếm >= 40% thời lượng ...
XAU_CO_MAX = 20.0  # ... và nhac+dam_dong+may_quat < 20%
XAU_KHONG = 40.0  # khong: nhac HOẶC dam_dong HOẶC may_quat >= 40%
# =================================================================================================

# Lớp AudioSet (tên đúng trong class_labels_indices.csv) của từng nhóm. 'Knife' và 'Bubbling' KHÔNG có trong AudioSet.
THANH_VIEN = {
    "xeo_chien": ["Sizzle", "Frying (food)"],
    "dao_thot":  ["Chopping (food)", "Chop"],
    "soi_rot":   ["Boiling", "Pour", "Liquid", "Water", "Drip", "Splash, splatter", "Fill (with liquid)"],
    "noi_xoong": ["Dishes, pots, and pans", "Cutlery, silverware", "Clang", "Chink, clink", "Clatter"],
    "loi_noi":   ["Speech", "Male speech, man speaking", "Female speech, woman speaking",
                  "Child speech, kid speaking", "Conversation", "Narration, monologue"],
    "dam_dong":  ["Chatter", "Crowd", "Hubbub, speech noise, speech babble"],
    "may_quat":  ["Mechanical fan", "Air conditioning", "Hum", "Mains hum", "Engine", "Light engine (high frequency)",
                  "Medium engine (mid frequency)", "Heavy engine (low frequency)", "Idling", "Vehicle",
                  "Motor vehicle (road)", "Car", "Traffic noise, roadway noise"],
}
THU_TU = ["xeo_chien", "dao_thot", "soi_rot", "noi_xoong", "loi_noi", "dam_dong", "nhac", "may_quat"]
TAT_CA = THU_TU + ["im", "khac"]


def doc_nhan():
    with open(NHAN_CSV, encoding="utf-8") as f:
        r = list(csv.reader(f))[1:]
    return [row[2] for row in r]


NHAN = doc_nhan()
_CHI_SO = {n: i for i, n in enumerate(NHAN)}


def _idx():
    d = {}
    for g, ten in THANH_VIEN.items():
        miss = [t for t in ten if t not in _CHI_SO]
        if miss:
            raise SystemExit("Thiếu nhãn AudioSet: %s" % miss)
        d[g] = [_CHI_SO[t] for t in ten]
    # nhạc: mọi lớp có chữ 'music' trong tên + 'Musical instrument'
    d["nhac"] = [i for i, n in enumerate(NHAN) if "music" in n.lower() or n == "Musical instrument"]
    return d


CHI_SO_NHOM = _idx()


def doc_doan_loi():
    """{id: [(t0, t1), ...]} đoạn Whisper đã giữ (am-thanh.jsonl, trường doan). Thiếu file -> {} (cổng tắt)."""
    d = {}
    if not os.path.exists(AM_THANH):
        return d
    with open(AM_THANH, encoding="utf-8") as f:
        for l in f:
            l = l.strip()
            if l:
                r = json.loads(l)
                d[r["id"]] = [(float(x["t0"]), float(x["t1"])) for x in r.get("doan", [])]
    return d


def gop(p, db=None, doan_loi=None):
    """p: (n_cua_so, 527); db: (n_cua_so,) RMS dBFS từng cửa sổ hoặc None.
    doan_loi: danh sách (t0, t1) đoạn lời Whisper đã giữ của clip; None = không áp cổng Whisper.
    Trả về dict kết quả (không gồm id/file)."""
    p = np.asarray(p, dtype=np.float32)
    n = p.shape[0]
    nho = np.zeros(n, dtype=bool)
    if db is not None and len(db) == n:
        nho = np.asarray(db) < IM_DB
        p = np.where(nho[:, None], 0.0, p).astype(np.float32)
    diem = np.stack([p[:, CHI_SO_NHOM[g]].max(axis=1) for g in THU_TU], axis=1)  # (n, 8)
    thr = np.array([NGUONG[g] for g in THU_TU], dtype=np.float32)
    vuot = diem >= thr
    if LOI_CHONG_WHISPER and doan_loi is not None:
        k = THU_TU.index("loi_noi")
        a = BUOC * np.arange(n)          # cửa sổ i phủ [a, a + CUA_SO]
        co_loi = np.zeros(n, dtype=bool)
        for t0, t1 in doan_loi:
            co_loi |= (a < t1 + LOI_BIEN) & (a + CUA_SO > t0 - LOI_BIEN)
        vuot[:, k] &= co_loi
    khong_nhom = ~vuot.any(axis=1)
    if KHAC_RIENG:
        im = nho
        khac = khong_nhom & ~nho
    else:
        im = khong_nhom
        khac = np.zeros(n, dtype=bool)
    pct = {g: round(100.0 * float(vuot[:, k].mean()), 1) for k, g in enumerate(THU_TU)}
    pct["im"] = round(100.0 * float(im.mean()), 1)
    pct["khac"] = round(100.0 * float(khac.mean()), 1)
    xep = sorted(TAT_CA, key=lambda g: -pct[g])
    nhom_chinh = [g for g in xep if pct[g] > 0][:3]
    # nhóm chủ đạo từng cửa sổ: điểm/ngưỡng lớn nhất trong các nhóm vượt ngưỡng
    ty = np.where(vuot, diem / thr, -1.0)
    chu = ty.argmax(axis=1)
    ten = ["im" if im[i] else "khac" if khac[i] else THU_TU[chu[i]] for i in range(n)]
    doan = []
    for i, g in enumerate(ten):
        a = 0.0 if i == 0 else BUOC * i + BUOC / 2
        b = BUOC * i + CUA_SO if i == n - 1 else BUOC * i + 1.5 * BUOC
        if doan and doan[-1]["nhom"] == g:
            doan[-1]["t1"] = round(b, 2)
        else:
            doan.append({"t0": round(a, 2), "t1": round(b, 2), "nhom": g})
    tb = p.mean(axis=0)
    top = np.argsort(-tb)[:5]
    top_audioset = [{"lop": NHAN[j], "diem": round(float(tb[j]), 3)} for j in top]
    ngon = 100.0 * float(vuot[:, [THU_TU.index(g) for g in NGON]].any(axis=1).mean())
    xau = 100.0 * float(vuot[:, [THU_TU.index(g) for g in XAU]].any(axis=1).mean())
    if ngon >= NGON_CO and xau < XAU_CO_MAX:
        giu = "co"
    elif max(pct[g] for g in XAU) >= XAU_KHONG:
        giu = "khong"
    else:
        giu = "tuy"
    return {"nhom_chinh": nhom_chinh, "pct": pct, "doan": doan,
            "top_audioset": top_audioset, "giu_tieng_goc": giu}
