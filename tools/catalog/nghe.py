# -*- coding: utf-8 -*-
"""nghe.py - nghe âm thanh clip bằng faster-whisper (large-v3, CPU, int8).

Đọc: khung.json (list {id, file, ...}), thong-so.json (clips: file, duration_s, audio) trong thư mục làm việc.
Ghi: một dòng JSON cho mỗi clip vào --out (mặc định ket-qua/am-thanh.jsonl), nối thêm + flush ngay.
Chạy lại: bỏ qua id đã có dòng không lỗi; dòng có "loi" của các id được chọn sẽ được làm lại.

Biến môi trường: NGUON_CLIP (clip gốc, mặc định ./source), THU_MUC_LAM_VIEC (mặc định thư mục hiện tại).
Cần: pip install faster-whisper; model large-v3 phải có sẵn trong bộ nhớ đệm (chạy offline).
Lọc câu "bịa" quen thuộc của Whisper (cảm ơn đã theo dõi, đăng ký kênh...) theo luật ở đầu file.
"""
import argparse
import json
import math
import os
import re
import subprocess
import sys
import time
import unicodedata
from datetime import datetime

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HERE = os.path.abspath(os.environ.get("THU_MUC_LAM_VIEC", os.getcwd()))
SOURCE = os.environ.get("NGUON_CLIP", "source")
LOG = os.path.join(HERE, "logs", "nghe.log")
KHUNG = os.path.join(HERE, "khung.json")
THONG = os.path.join(HERE, "thong-so.json")
DEFAULT_OUT = os.path.join(HERE, "ket-qua", "am-thanh.jsonl")
TAM = os.path.join(HERE, "am-thanh", "tam")
MODEL_NAME = "large-v3"

NSP_MAX = 0.6
LOGPROB_MIN = -1.0
CR_MAX = 2.4
CAU_BIA = [
    "hẹn gặp lại", "đăng ký kênh", "đăng kí kênh", "cảm ơn các bạn đã theo dõi",
    "cám ơn các bạn đã theo dõi", "subscribe", "like và share", "ghiền mì gõ",
    "phụ đề", "bấm chuông", "theo dõi kênh", "video tiếp theo", "la la school", "lalaschool", "chào tạm biệt quý vị", "kênh youtube", "cảm ơn các bạn cảm ơn",
]

_model = None


def chuan_hoa(s):
    s = unicodedata.normalize("NFC", s or "").lower()
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def get_model():
    global _model
    if _model is None:
        from faster_whisper import WhisperModel
        _model = WhisperModel(MODEL_NAME, device="cpu", compute_type="int8", local_files_only=True)
    return _model


def doc_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def parse_ids(spec):
    if not spec:
        return None
    out = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            a, b = int(a), int(b)
            out.update(range(min(a, b), max(a, b) + 1))
        else:
            out.add(int(part))
    return out


def chay_ffmpeg(args):
    p = subprocess.run(args, capture_output=True)
    return p.returncode, p.stderr.decode("utf-8", errors="replace")


def db_so(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return round(v, 2) if math.isfinite(v) else None


def phan_loai(s):
    text = (s.text or "").strip()
    rec = {
        "t0": round(s.start, 2),
        "t1": round(s.end, 2),
        "text": text,
        "nsp": round(s.no_speech_prob, 3),
        "lp": round(s.avg_logprob, 3),
        "cr": round(s.compression_ratio, 2),
    }
    norm = chuan_hoa(text)
    ly_do = None
    if not norm:
        ly_do = "rỗng"
    elif s.no_speech_prob > NSP_MAX and s.avg_logprob < LOGPROB_MIN:
        # luật Whisper gốc: nsp là của cả cửa sổ 30 giây, chỉ bỏ khi kèm logprob thấp
        ly_do = "no_speech_prob>0.6 và avg_logprob<-1.0"
    elif s.compression_ratio > CR_MAX:
        ly_do = "compression_ratio>2.4"
    else:
        for p in CAU_BIA:
            if chuan_hoa(p) in norm:
                ly_do = "câu bịa: " + p
                break
    return rec, ly_do


def xu_ly(cid, file, meta):
    if meta is None:
        raise RuntimeError("không có trong thong-so.json")
    giay = meta.get("duration_s")
    if meta.get("audio") is False:
        obj = {
            "id": cid, "file": file, "giay": giay,
            "mean_db": None, "max_db": None, "im_lang_pct": None,
            "co_loi": False, "doan": [], "bo": [],
            "ghi_chu": "không có luồng âm thanh", "ngon_ngu": "vi",
        }
        return obj, "không có âm thanh"

    clip = os.path.join(SOURCE, file)
    if not os.path.isfile(clip):
        raise FileNotFoundError("không thấy clip: " + clip)
    os.makedirs(TAM, exist_ok=True)
    wav = os.path.join(TAM, cid + ".wav")
    try:
        rc, err = chay_ffmpeg(["ffmpeg", "-v", "error", "-y", "-i", clip, "-map", "0:a:0",
                               "-vn", "-ac", "1", "-ar", "16000", wav])
        if rc != 0:
            raise RuntimeError("ffmpeg tách âm lỗi: " + err[-300:].strip())

        rc1, err1 = chay_ffmpeg(["ffmpeg", "-hide_banner", "-nostats", "-i", wav,
                                 "-af", "volumedetect", "-f", "null", "-"])
        if rc1 != 0:
            raise RuntimeError("volumedetect lỗi: " + err1[-300:].strip())
        m_mean = re.search(r"mean_volume:\s*(\S+) dB", err1)
        m_max = re.search(r"max_volume:\s*(\S+) dB", err1)
        mean_db = db_so(m_mean.group(1)) if m_mean else None
        max_db = db_so(m_max.group(1)) if m_max else None
        m_dur = re.search(r"Duration: (\d+):(\d+):(\d+(?:\.\d+)?)", err1)
        wav_dur = (int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + float(m_dur.group(3))) if m_dur else float(giay or 0)

        rc2, err2 = chay_ffmpeg(["ffmpeg", "-hide_banner", "-nostats", "-i", wav,
                                 "-af", "silencedetect=n=-40dB:d=0.5", "-f", "null", "-"])
        if rc2 != 0:
            raise RuntimeError("silencedetect lỗi: " + err2[-300:].strip())
        total = 0.0
        open_start = None
        for kind, val, dur in re.findall(r"silence_(start|end): (-?[\d.]+)(?: \| silence_duration: (-?[\d.]+))?", err2):
            if kind == "start":
                open_start = float(val)
            else:
                total += float(dur) if dur else 0.0
                open_start = None
        if open_start is not None:
            total += max(0.0, wav_dur - open_start)
        im_lang = round(min(100.0, total / wav_dur * 100), 1) if wav_dur > 0 else None

        model = get_model()
        segments, _info = model.transcribe(
            wav, language="vi", vad_filter=True, beam_size=5,
            condition_on_previous_text=False, word_timestamps=False,
        )
        doan, bo = [], []
        for s in segments:
            rec, ly_do = phan_loai(s)
            if ly_do is None:
                doan.append(rec)
            else:
                rec["ly_do"] = ly_do
                bo.append(rec)
        for rec in doan + bo:  # Whisper đôi khi trả t1 vượt độ dài clip
            rec["t1"] = min(rec["t1"], round(wav_dur, 2))
            rec["t0"] = min(rec["t0"], rec["t1"])
    finally:
        if os.path.exists(wav):
            os.remove(wav)

    obj = {
        "id": cid, "file": file, "giay": giay,
        "mean_db": mean_db, "max_db": max_db, "im_lang_pct": im_lang,
        "co_loi": len(doan) > 0, "doan": doan, "bo": bo,
        "ngon_ngu": "vi",
    }
    msg = "giữ %d / bỏ %d | mean %s dB" % (len(doan), len(bo), mean_db)
    return obj, msg


def ghi_log(dong):
    os.makedirs(os.path.dirname(LOG), exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(dong + "\n")
    print(dong, flush=True)


def nap_out(path, chon_ids):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    xong = set()
    if not os.path.exists(path):
        return xong
    giu = []
    with open(path, encoding="utf-8") as f:
        lines = f.readlines()
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except ValueError:
            continue
        cid = obj.get("id")
        if "loi" in obj:
            if cid in chon_ids:
                continue
            giu.append(s)
            continue
        if cid in xong:
            continue
        giu.append(s)
        xong.add(cid)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(giu) + ("\n" if giu else ""))
    os.replace(tmp, path)
    return xong


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ids", default=None, help="vd 1-10,15")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--out", default=DEFAULT_OUT)
    ap.add_argument("--uu-tien-tu", type=int, default=None, help="làm trước các clip có id số >= giá trị này")
    args = ap.parse_args()

    khung = doc_json(KHUNG)
    thong = doc_json(THONG)
    meta_map = {c["file"]: c for c in thong.get("clips", [])}

    want = parse_ids(args.ids)
    chon = [k for k in khung if want is None or int(k["id"]) in want]
    tu = args.uu_tien_tu
    chon.sort(key=lambda k: (0 if (tu is not None and int(k["id"]) >= tu) else 1, int(k["id"])))
    chon_ids = {str(k["id"]) for k in chon}

    xong = nap_out(args.out, chon_ids)
    can = [k for k in chon if str(k["id"]) not in xong]
    if args.limit:
        can = can[:args.limit]
    print("Chọn %d clip, đã có %d, làm %d | out: %s" % (len(chon), len(chon) - len([k for k in chon if str(k["id"]) not in xong]), len(can), args.out), flush=True)

    for k in can:
        cid = str(k["id"])
        file = k["file"]
        t0 = time.time()
        try:
            obj, msg = xu_ly(cid, file, meta_map.get(file))
        except Exception as e:
            obj = {"id": cid, "file": file, "loi": "%s: %s" % (type(e).__name__, e)}
            msg = "LỖI: " + obj["loi"]
        s_chay = round(time.time() - t0, 1)
        obj["s_chay"] = s_chay
        with open(args.out, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")
            f.flush()
        ghi_log("%s | %s | %s | %.1fs | %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), cid, file, s_chay, msg))


if __name__ == "__main__":
    main()
