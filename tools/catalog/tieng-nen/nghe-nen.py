# -*- coding: utf-8 -*-
"""Nhận loại tiếng nền từng clip bằng PANNs CNN14 (CPU).
Ngưỡng + bảng nhóm: xem nhom.py (đầu file).

Chạy:
  python nghe-nen.py [--ids 001,002] [--limit N] [--out file.jsonl]
  ... --gop-lai   chỉ đọc xs/<id>.npy, gộp lại theo ngưỡng mới, GHI ĐÈ file --out (không chạy model)
Xác suất thô mỗi clip: xs/<id>.npy, shape (cửa_sổ, 527), cửa sổ 1 s bước 0.5 s.
Chạy lại: id đã có trong --out thì bỏ qua. Chỉ ĐỌC thư mục clip gốc.

Biến môi trường: NGUON_CLIP (clip gốc, mặc định ./source), THU_MUC_LAM_VIEC (có khung.json; mặc định thư mục
hiện tại), THU_MUC_MO_HINH (checkpoint PANNs + nhãn, mặc định ./model cạnh script). Xem README.md cùng thư mục.
Ghi công PANNs: Kong et al. (2020), Zenodo 3987831 (trọng số CC-BY-4.0; mã MIT).
"""
import argparse, json, os, subprocess, sys, time

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, AQUI)
HERE = os.path.abspath(os.environ.get("THU_MUC_LAM_VIEC", os.getcwd()))
SRC = os.environ.get("NGUON_CLIP", "source")
MODEL_DIR = os.path.abspath(os.environ.get("THU_MUC_MO_HINH", os.path.join(AQUI, "model")))
KHUNG = os.path.join(HERE, "khung.json")
XS = os.path.join(HERE, "tieng-nen", "xs")      # xác suất thô từng clip
TAM = os.path.join(HERE, "tieng-nen", "tam")
CKPT = os.path.join(MODEL_DIR, "Cnn14_mAP=0.431.pth")
HOME_GIA = os.path.join(MODEL_DIR, "home")                      # panns_inference đọc nhãn ở <home>/panns_data
LOG = os.path.join(HERE, "logs", "tieng-nen.log")
OUT_MAC_DINH = os.path.join(HERE, "ket-qua", "tieng-nen.jsonl")
SR = 32000
CS = SR          # 1 s
BUOC = SR // 2   # 0.5 s


for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")   # tên file/đường dẫn có tiếng Việt, tránh lỗi cp1252 khi pipe
    except Exception:
        pass


def log(msg):
    dong = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(dong, flush=True)
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(dong + "\n")


def doc_db(id_):
    import numpy as np
    p = os.path.join(XS, id_ + ".db.npy")
    return np.load(p) if os.path.exists(p) else None


def doc_xong(out):
    xong = set()
    if os.path.exists(out):
        with open(out, encoding="utf-8") as f:
            for l in f:
                l = l.strip()
                if l:
                    try:
                        xong.add(json.loads(l)["id"])
                    except Exception:
                        pass
    return xong


def cat_wav(file, id_):
    import numpy as np, soundfile as sf
    os.makedirs(TAM, exist_ok=True)
    wav = os.path.join(TAM, id_ + ".wav")
    src = os.path.join(SRC, file)
    r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", src, "-vn", "-map", "0:a:0?",
                        "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le", wav],
                       capture_output=True, text=True)
    try:
        if not os.path.exists(wav):
            return None, r.stderr.strip()[:200]
        x, sr = sf.read(wav, dtype="float32")
        return x, r.stderr.strip()[:200]
    finally:
        if os.path.exists(wav):
            os.remove(wav)


def db_cua_so(x):
    import numpy as np
    w = cua_so(x)
    return (20 * np.log10(np.sqrt((w.astype("float64") ** 2).mean(axis=1)) + 1e-9)).astype("float32")


def cua_so(x):
    import numpy as np
    if len(x) < CS:
        x = np.pad(x, (0, CS - len(x)))
    st = list(range(0, len(x) - CS + 1, BUOC))
    return np.stack([x[s:s + CS] for s in st]).astype("float32")


def nap_model():
    os.environ["USERPROFILE"] = HOME_GIA   # chỉ để panns_inference tìm nhãn trong <model>/home
    os.environ["HOME"] = HOME_GIA
    import torch, functools
    # Checkpoint Zenodo là định dạng cũ (pickle, trước PyTorch 1.6) nên weights_only=True không đọc được.
    # Đã quét opcode: chỉ có collections.OrderedDict, torch.FloatStorage/LongStorage, torch._utils._rebuild_tensor_v2.
    torch.load = functools.partial(torch.load, weights_only=False)
    from panns_inference import AudioTagging
    return torch, AudioTagging(checkpoint_path=CKPT, device="cpu")


def chay_model(at, torch, x):
    import numpy as np
    w = cua_so(x)
    kq = []
    for i in range(0, len(w), 64):
        pr, _ = at.inference(w[i:i + 64])
        kq.append(pr)
    return np.concatenate(kq).astype("float32")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", help="danh sách id cách nhau dấu phẩy, vd 001,002")
    ap.add_argument("--limit", type=int, help="chỉ làm N clip đầu (sau khi lọc --ids / bỏ id đã xong)")
    ap.add_argument("--out", default=OUT_MAC_DINH)
    ap.add_argument("--gop-lai", action="store_true", help="chỉ gộp lại từ xs/*.npy, ghi đè --out")
    a = ap.parse_args()

    import numpy as np
    import nhom
    doan_loi = nhom.doc_doan_loi()   # đoạn lời Whisper đã giữ từng clip (cổng loi_noi)
    clips = json.load(open(KHUNG, encoding="utf-8"))
    if a.ids:
        want = [s.strip() for s in a.ids.split(",") if s.strip()]
        by = {c["id"]: c for c in clips}
        miss = [i for i in want if i not in by]
        if miss:
            sys.exit("id không có trong khung.json: %s" % miss)
        clips = [by[i] for i in want]
    os.makedirs(XS, exist_ok=True)
    os.makedirs(os.path.dirname(a.out), exist_ok=True)

    if a.gop_lai:
        n = 0
        with open(a.out, "w", encoding="utf-8") as f:
            for c in clips:
                p = os.path.join(XS, c["id"] + ".npy")
                if not os.path.exists(p):
                    continue
                r = {"id": c["id"], "file": c["file"]}
                r.update(nhom.gop(np.load(p), doc_db(c["id"]), doan_loi.get(c["id"])))
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
                n += 1
        log("gop-lai %d clip -> %s" % (n, a.out))
        return

    xong = doc_xong(a.out)
    todo = [c for c in clips if c["id"] not in xong]
    if a.limit:
        todo = todo[:a.limit]
    log("bat dau: %d clip can lam (%d da co trong %s)" % (len(todo), len(xong), a.out))
    if not todo:
        return
    torch, at = None, None
    t_all = time.time()
    with open(a.out, "a", encoding="utf-8") as f:
        for k, c in enumerate(todo, 1):
            t0 = time.time()
            npy = os.path.join(XS, c["id"] + ".npy")
            ghi_chu = None
            npy_db = os.path.join(XS, c["id"] + ".db.npy")
            if os.path.exists(npy) and os.path.exists(npy_db):
                p = np.load(npy)
            else:
                x, err = cat_wav(c["file"], c["id"])
                if x is None or len(x) == 0:
                    p = None
                    ghi_chu = "khong co luong am thanh" + (" (%s)" % err if err else "")
                else:
                    if os.path.exists(npy):
                        p = np.load(npy)
                    else:
                        if at is None:
                            torch, at = nap_model()
                            log("da nap model")
                        p = chay_model(at, torch, x)
                        np.save(npy, p)
                    np.save(npy_db, db_cua_so(x))
            if p is None:
                r = {"id": c["id"], "file": c["file"], "nhom_chinh": ["im"], "pct": {g: 0.0 for g in nhom.THU_TU} | {"im": 100.0, "khac": 0.0},
                     "doan": [], "top_audioset": [], "giu_tieng_goc": "tuy", "ghi_chu": ghi_chu}
            else:
                r = {"id": c["id"], "file": c["file"]}
                r.update(nhom.gop(p, doc_db(c["id"]), doan_loi.get(c["id"])))
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
            f.flush()
            log("%d/%d %s %s %.1fs nhom=%s giu=%s%s" % (k, len(todo), c["id"], c["file"], time.time() - t0,
                r["nhom_chinh"], r["giu_tieng_goc"], " [" + ghi_chu + "]" if ghi_chu else ""))
    log("xong %d clip, %.1fs (%.1fs/clip)" % (len(todo), time.time() - t_all, (time.time() - t_all) / len(todo)))


if __name__ == "__main__":
    main()
