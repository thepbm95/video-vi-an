"""Gộp thông số + kết quả xem khung (AI xem ảnh tờ khung) + lời nói (Whisper) + tiếng nền (PANNs) thành Excel tổng.

Chạy:  python lam-excel.py [--out catalog/nguon-clip.xlsx] [--sua sua-nhan.json] [--menu menu.txt] [--clips-cu clips.json]

Thư mục làm việc (biến THU_MUC_LAM_VIEC, mặc định thư mục hiện tại) chứa:
  thong-so.json, khung.json          (do-thong-so.py, khung.py)
  ket-qua/*.jsonl                    nhãn hình (A/B/C.jsonl hoặc luot2-NN.jsonl), soat-*.jsonl, am-thanh.jsonl,
                                     loi-noi-*.jsonl, tieng-nen.jsonl
Tuỳ chọn:
  --menu    file văn bản mỗi dòng "mã|Tên" để đối chiếu tên món/sản phẩm (không có thì mọi tên vào cột "khác")
  --sua     JSON người duyệt sửa/xác nhận sau cùng, đè mọi kết quả máy:
            {"da_soat": ["005"], "sua": {"097": {"mon": ["..."], "ten_file": "khop"}},
             "xac_nhan": {"111": {"mon": ["..."], "ten_file": "khop", "_note": "ghi chú"}}}
  --clips-cu  JSON catalog cũ {"clips": [...]} để nối thêm (tuỳ chọn)
Khi thử, luôn truyền --out khác với bản thật.
"""
import argparse, json, os, glob, collections, datetime, re
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

HERE = os.path.abspath(os.environ.get("THU_MUC_LAM_VIEC", os.getcwd()))
OUT_MAC_DINH = os.path.join(HERE, "catalog", "nguon-clip.xlsx")

ap = argparse.ArgumentParser(description="Dựng Excel tổng catalog nguồn clip.")
ap.add_argument("--out", default=OUT_MAC_DINH, help="đường dẫn file .xlsx ra")
ap.add_argument("--sua", default=None, help="JSON người duyệt sửa/xác nhận (xem đầu file)")
ap.add_argument("--menu", default=None, help="file văn bản mỗi dòng 'mã|Tên'")
ap.add_argument("--clips-cu", default=None, help="JSON catalog cũ để nối thêm")
ARGS = ap.parse_args()
OUT = os.path.abspath(ARGS.out)
os.makedirs(os.path.dirname(OUT), exist_ok=True)
SUA = json.load(open(ARGS.sua, encoding="utf-8")) if ARGS.sua else {}

ts = json.load(open(os.path.join(HERE, "thong-so.json"), encoding="utf-8"))
probe = {c["file"]: c for c in ts["clips"]}
khung = {x["file"]: x for x in json.load(open(os.path.join(HERE, "khung.json"), encoding="utf-8"))}
FILE_CUA_ID = {x["id"]: name for name, x in khung.items()}
KQ = os.path.join(HERE, "ket-qua")
def nid(x):
    s = str(x).strip()
    return s.zfill(3) if s.isdigit() else s
def jl(path):
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line.startswith("{"):
            r = json.loads(line)
            if "id" in r: r["id"] = nid(r["id"])
            yield r
def jl_neu_co(path):
    return jl(path) if os.path.exists(path) else iter(())
# 1) nhãn gốc từ ảnh tờ khung: A/B/C.jsonl (lượt 1) + luot2-NN.jsonl (lượt 2)
seen = {}
for f in sorted(glob.glob(os.path.join(KQ, "*.jsonl"))):
    b = os.path.basename(f)
    if b in ("A.jsonl", "B.jsonl", "C.jsonl"): tho = "AI lượt 1"
    elif re.fullmatch(r"luot2-\d+\.jsonl", b): tho = "AI lượt 2"
    else: continue
    for r in jl(f): r["_tho"] = tho; r["_soat"] = "Chưa soát"; seen[r["id"]] = r
for i in SUA.get("da_soat", []):
    if i in seen: seen[i]["_soat"] = "Người duyệt ĐẠT"
for i, sua in SUA.get("sua", {}).items():   # người duyệt xem khung, sửa nhãn
    if i in seen: seen[i].update(sua); seen[i]["_soat"] = "Người duyệt SỬA"
# 2) soát chéo: soat-*.jsonl {"id","ket_luan","sua":{...},"kho_nhan","nghi"}
for f in sorted(glob.glob(os.path.join(KQ, "soat-*.jsonl"))):
    for s in jl(f):
        r = seen.get(s["id"])
        if not r: continue
        r.update(s.get("sua") or {})
        r["_soat"] = "Soát chéo " + ("SỬA" if s.get("ket_luan") == "SUA" else "ĐẠT")
        if s.get("kho_nhan"):
            r["_soat"] += " · khó nhận (nghi: " + ", ".join(s.get("nghi") or []) + ")"
# 3) chốt clip khó nhận: kho-nhan.jsonl, khoá giống nhãn gốc
p = os.path.join(KQ, "kho-nhan.jsonl")
if os.path.exists(p):
    for s in jl(p):
        r = seen.get(s.get("id"))
        if not r: continue
        r.update({k: v for k, v in s.items() if k in ("mon", "mon_khac", "ten_file", "chat_luong", "loi", "mo_ta")})
        r["_soat"] += " · chốt lại"
# 4) Người duyệt xác nhận — áp CUỐI, đè mọi kết quả máy
for i, sua in SUA.get("xac_nhan", {}).items():
    if i in seen:
        seen[i].update({k: v for k, v in sua.items() if not k.startswith("_")})
        seen[i]["_soat"] = "NGƯỜI DUYỆT XÁC NHẬN (" + sua.get("_note", "") + ")"
menu_names = {l.split("|", 1)[1].strip().split(" (còn gọi")[0] for l in open(ARGS.menu, encoding="utf-8") if "|" in l} if ARGS.menu else set()

# 5) Lời nói: am-thanh.jsonl (Whisper; dòng có khoá "loi" = lỗi, coi như chưa nghe) + loi-noi-*.jsonl (soát lời + hình)
AM = {}
for r in jl_neu_co(os.path.join(KQ, "am-thanh.jsonl")):
    if "loi" not in r: AM[r["id"]] = r
LN = {}
for f in sorted(glob.glob(os.path.join(KQ, "loi-noi-*.jsonl"))):
    for r in jl(f): LN[r["id"]] = r

def cau_sach(x):
    """Câu trong cau_dung_duoc: bỏ tiền tố giây '3.2-5.0s: ' nếu có; object thì lấy text."""
    if isinstance(x, dict): return str(x.get("text", ""))
    return re.sub(r"^\s*\d+(\.\d+)?\s*-\s*\d+(\.\d+)?\s*s?\s*:\s*", "", str(x))
def chuan(s):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", str(s).lower())).strip()
def trong_nhau(a, b):
    # chứa nhau nhưng câu ngắn phải dài >= 60% câu dài (tránh "có" khớp mọi câu có chữ "có")
    if not a or not b: return False
    ngan, dai = sorted((a, b), key=len)
    return ngan in dai and len(ngan) >= 0.6 * len(dai)
def trung_gio(d, c):
    """c là object có t0/t1 thì đoạn d phải chồng thời gian với c; chuỗi thì bỏ qua điều kiện này."""
    if not isinstance(c, dict) or c.get("t0") is None or c.get("t1") is None: return True
    try: return float(d.get("t0")) < float(c["t1"]) + 0.3 and float(d.get("t1")) > float(c["t0"]) - 0.3
    except (TypeError, ValueError): return True
def mo_ta_bo(b):
    if not isinstance(b, dict): return str(b)
    return f'{b.get("t0")}-{b.get("t1")}s "{b.get("text", "")}" (lý do: {b.get("ly_do", "")})'
# 6) Tiếng nền: ket-qua/tieng-nen.jsonl (PANNs CNN14 chạy máy + cổng lời nói theo Whisper)
TN = {r["id"]: r for r in jl_neu_co(os.path.join(KQ, "tieng-nen.jsonl"))}
TEN_NHOM = {"xeo_chien": "xèo chiên", "dao_thot": "dao thớt", "soi_rot": "sôi/rót", "noi_xoong": "nồi xoong",
            "loi_noi": "lời nói", "dam_dong": "đám đông", "nhac": "nhạc", "may_quat": "máy/quạt", "im": "im", "khac": "khác"}
GIU = {"co": "Có", "khong": "Không", "tuy": "Tuỳ"}
# lớp AudioSet đứng đầu (bỏ nhóm lời nói vì lời đã lọc theo Whisper) -> tiếng Việt ngắn, dùng cho nhóm "khác"
LOP_VI = {"Vehicle": "ầm như xe/động cơ", "Train": "ầm như tàu (lửa/hút mùi?)", "Rail transport": "ầm như tàu (lửa/hút mùi?)",
          "Music": "nhạc nhỏ", "Stir": "khuấy/đảo", "Frying (food)": "chiên", "Sizzle": "xèo", "Stream": "nước chảy",
          "Water": "nước", "Liquid": "chất lỏng", "Pour": "rót", "Boiling": "sôi", "Microwave oven": "lò vi sóng",
          "Tick-tock": "tích tắc", "Vacuum cleaner": "máy hút", "Animal": "động vật", "Inside, small room": "phòng kín",
          "Dishes, pots, and pans": "nồi bát", "Cutlery, silverware": "dao dĩa", "Chopping (food)": "thái/chặt",
          "Mechanical fan": "quạt", "Air conditioning": "điều hoà", "Hum": "ù", "Engine": "động cơ", "Silence": "im",
          "Crowd": "đám đông", "Chatter": "nói chuyện ồn", "Clatter": "lách cách", "Clink": "leng keng"}
LOP_LOI = {"Speech", "Conversation", "Narration, monologue", "Male speech, man speaking", "Female speech, woman speaking"}
def lop_dau(t):
    for x in t.get("top_audioset") or []:
        lop = x.get("lop") if isinstance(x, dict) else None
        if lop and lop not in LOP_LOI: return LOP_VI.get(lop, lop)
    return None
def tieng_nen_cot(i, loai=None):
    t = TN.get(i)
    if not t: return [None, None]
    pct = t.get("pct") or {}
    bep = loai == "nau"  # PANNs hay lẫn xèo với quạt -> ở cảnh nấu gọi là ồn bếp, giữ tiếng gốc = Tuỳ
    def ten_nhom(n):
        if n == "may_quat" and bep: return "ồn bếp (xèo/hút mùi)"
        if n == "khac": return "khác: " + (lop_dau(t) or "chưa rõ")
        return TEN_NHOM.get(n, n)
    nc = t.get("nhom_chinh") or []
    ten = ", ".join(f"{ten_nhom(n)} {round(pct.get(n, 0))}%" for n in nc)
    giu = t.get("giu_tieng_goc")
    if bep and nc and nc[0] == "may_quat" and giu == "khong": giu = "tuy"
    return [ten or None, GIU.get(giu)]
def im_lang(i, a):
    """% im lặng = % cửa sổ 1 s có RMS < -40 dBFS (từ tieng-nen.jsonl). silencedetect đòi MỌI mẫu < -40 dB suốt 0.5 s nên
    gần như luôn ra 0 (tiếng ồn nền có đỉnh lẻ) -> chỉ dùng khi chưa có tiếng nền."""
    t = TN.get(i)
    if t and isinstance(t.get("pct"), dict) and "im" in t["pct"]: return t["pct"]["im"]
    return a.get("im_lang_pct")
def am_thanh_cot(i, loai=None):
    """6 cột mới của sheet Clip: Có lời nói, Ai nói, Nói gì (tóm), Mục đích lời, Âm lượng TB (dB), % im lặng."""
    a = AM.get(i)
    if a is None: return ["Chưa nghe", None, None, None, None, None] + tieng_nen_cot(i, loai)
    ln = LN.get(i, {}) if a.get("co_loi") else {}  # sau lọc câu bịa không còn lời thì bỏ kết quả soát cũ
    return ["Có" if a.get("co_loi") else "Không", ln.get("ai_noi") or None, ln.get("noi_gi") or None,
            ln.get("muc_dich") or None, a.get("mean_db"), im_lang(i, a)] + tieng_nen_cot(i, loai)

LOAI = {"can_mon": "Cận món", "ca_mam": "Cả mâm", "nau": "Nấu/bếp", "ra_mon": "Ra món", "an": "Gắp/ăn",
        "khong_gian": "Không gian", "nguyen_lieu": "Nguyên liệu", "khac": "Khác"}
CD = {"tinh": "Tĩnh", "lia_cham": "Lia chậm", "rung_tay": "Rung tay", "nhanh": "Nhanh"}
TF = {"khop": "Khớp", "thieu": "Thiếu món", "sai": "SAI", "khong_ten": "(IMG chưa đặt tên)"}
NG = {"khong": "Không", "tay": "Tay", "mat": "Thấy mặt"}

def xep(q, loi, chu, dur):
    if q is None: return "Chưa xem"
    if q <= 2 or "khung đen" in (loi or "").lower() and q <= 3: return "Yếu"
    if q >= 4 and not chu and dur >= 3: return "Tốt"
    return "Được"

rows = []
EXTRA = []  # 6 cột âm thanh của mỗi dòng, chèn sau "Mô tả" khi ghi sheet Clip
for name, k in khung.items():
    p = probe[name]; r = seen.get(k["id"], {})
    nhom = ("Mới - DJI" if name.upper().startswith("DJI_")
            else "Mới - IMG" if name.upper().startswith(("IMG_", "PMR")) else "Mới - có tên")
    r["mon"] = [m.split(" (còn gọi")[0].strip() for m in r.get("mon", [])]
    mon = [m for m in r["mon"] if m in menu_names]
    mon_la = [m for m in r.get("mon", []) if m not in menu_names]
    q = r.get("chat_luong"); chu = r.get("chu_in_san", ""); loi = r.get("loi", "")
    if chu and ("áo" in chu or "tạp dề" in chu):  # logo thêu trên đồng phục: vật thật, không phải chữ chèn
        r["mo_ta"] = r.get("mo_ta", "") + f" ({chu})"; chu = ""
    rows.append([k["id"], name, nhom, p["duration_s"], f'{p["w"]}x{p["h"]}', p["fps"], p["size_mb"],
                 "; ".join(mon), "; ".join(mon_la + r.get("mon_khac", [])), TF.get(r.get("ten_file"), r.get("ten_file", "")),
                 LOAI.get(r.get("loai_canh"), r.get("loai_canh", "")), CD.get(r.get("chuyen_dong"), r.get("chuyen_dong", "")),
                 chu, NG.get(r.get("nguoi"), r.get("nguoi", "")), q, loi, r.get("khung_dep"), r.get("mo_ta", ""),
                 xep(q, loi, chu, p["duration_s"]), r.get("_tho", ""), r.get("_soat", ""), f"khung/{k['id']}.jpg"])
    EXTRA.append(am_thanh_cot(k["id"], r.get("loai_canh")))

old = json.load(open(ARGS.clips_cu, encoding="utf-8")) if ARGS.clips_cu else {"clips": []}
QMAP = {"good": 4, "ok": 3, "poor": 2}
for i, c in enumerate([c for c in old["clips"] if c["clip"] in probe]):
    p = probe[c["clip"]]
    dishes = [d["name"] if isinstance(d, dict) else d for d in c.get("dishes", [])]
    chu = "; ".join(c.get("burned_in_text") or [])
    q = QMAP.get(c.get("overall_quality"))
    rows.append([f"C{i + 1:02d}", c["clip"], "Cũ (đã có catalog trước)", p["duration_s"], f'{p["w"]}x{p["h"]}', p["fps"],
                 p["size_mb"], "; ".join(dishes), "", "", c.get("theme", ""), "", chu, "", q, "", None,
                 (c.get("summary_vi") or "")[:160], xep(q, "", chu, p["duration_s"]), "Catalog cũ", "", ""])
    EXTRA.append(["Chưa nghe", None, None, None, None, None, None, None])
assert len(EXTRA) == len(rows)

HEAD = ["ID", "Tên file", "Nhóm", "Giây", "Độ phân giải", "FPS", "MB", "Món (đúng tên menu)", "Món/đồ khác",
        "Tên file khớp hình?", "Loại cảnh", "Chuyển động", "Chữ/logo in sẵn", "Người", "Chất lượng (1-5)", "Lỗi",
        "Khung đẹp (giây)", "Mô tả", "Xếp loại", "Người xem", "Soát", "Ảnh 8 khung"]
WID = [6, 34, 16, 7, 11, 7, 7, 34, 26, 16, 12, 11, 24, 10, 10, 24, 10, 60, 10, 11, 30, 32]
i_mo_ta = HEAD.index("Mô tả") + 1  # chèn 6 cột âm thanh ngay sau "Mô tả"
HEAD_CLIP = HEAD[:i_mo_ta] + ["Có lời nói", "Ai nói", "Nói gì (tóm)", "Mục đích lời", "Âm lượng TB (dB)", "% im lặng", "Tiếng nền", "Giữ tiếng gốc?"] + HEAD[i_mo_ta:]
WID_CLIP = WID[:i_mo_ta] + [10, 12, 40, 16, 11, 10, 30, 12] + WID[i_mo_ta:]
clip_rows = [r[:i_mo_ta] + e + r[i_mo_ta:] for r, e in zip(rows, EXTRA)]

wb = Workbook()
bold = Font(bold=True, color="FFFFFF"); fill = PatternFill("solid", fgColor="7A2E1F")
COL = {"Tốt": "D9EAD3", "Được": "FFF2CC", "Yếu": "F4CCCC", "Chưa xem": "EEEEEE"}

def sheet(ws, head, data, widths):
    ws.append(head)
    for c in ws[1]: c.font = bold; c.fill = fill; c.alignment = Alignment(wrap_text=True, vertical="center")
    for r in data: ws.append(r)
    for i, w in enumerate(widths, 1): ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "C2"; ws.auto_filter.ref = ws.dimensions

ws = wb.active; ws.title = "Clip"
sheet(ws, HEAD_CLIP, clip_rows, WID_CLIP)
xl = HEAD_CLIP.index("Xếp loại") + 1
for r in ws.iter_rows(min_row=2):
    c = r[xl - 1]; c.fill = PatternFill("solid", fgColor=COL.get(c.value, "FFFFFF"))
    r[HEAD_CLIP.index("Mô tả")].alignment = Alignment(wrap_text=True, vertical="top")

# Lời nói: mỗi đoạn Whisper một dòng; "Dùng làm phụ đề được?" = Có nếu đoạn khớp một câu trong cau_dung_duoc
LOI = []
for i in sorted(AM):
    ln = LN.get(i, {})
    cau = [(c, chuan(cau_sach(c))) for c in ln.get("cau_dung_duoc") or []]
    for d in AM[i].get("doan") or []:
        seg = chuan(d.get("text", ""))
        # có giây (object t0/t1): chứa nhau + chồng giờ là đủ (câu cắt từ đoạn dài); không có giây: thêm luật >=60% độ dài
        khop = [c for c, s in cau if (trong_nhau(seg, s) or (isinstance(c, dict) and c.get("t0") is not None and seg and s and (s in seg or seg in s)))
                and trung_gio(d, c)]
        dung = bool(khop)
        canh = next((c.get("canh") for c in khop if isinstance(c, dict) and c.get("canh")), None)
        LOI.append([i, FILE_CUA_ID.get(i, AM[i].get("file")), d.get("t0"), d.get("t1"), d.get("text"),
                    "Có" if dung else None, canh, ln.get("tin_cay") or None])
ws_loi = wb.create_sheet("Lời nói", 1)
sheet(ws_loi, ["ID", "File", "Giây bắt đầu", "Giây kết thúc", "Lời nguyên văn", "Dùng làm phụ đề được?", "Cảnh lúc nói", "Độ tin cậy"],
      LOI, [8, 34, 13, 13, 70, 18, 40, 12])
LUAT_LOI = "Quy tắc: lời nói gắn với ĐÚNG cảnh đã quay nó — kịch bản dùng câu nào phải đặt trên chính clip đó, đúng giây đó; không ghép lời clip này lên hình clip khác. Ngoại lệ: ý tưởng cố tình cho lời một kiểu, hình khác củng cố ý đó — kịch bản phải ghi rõ \"lệch có chủ đích: <lý do>\" để người duyệt xem."
ws_loi.insert_rows(1)  # dòng đầu: quy tắc; bảng bắt đầu từ dòng 2
ws_loi["A1"] = LUAT_LOI; ws_loi["A1"].font = bold; ws_loi["A1"].alignment = Alignment(wrap_text=True, vertical="center")
ws_loi.merge_cells(start_row=1, start_column=1, end_row=1, end_column=8); ws_loi.row_dimensions[1].height = 48
ws_loi.freeze_panes = "C3"; ws_loi.auto_filter.ref = f"A2:H{ws_loi.max_row}"

# Món
NHAC = collections.defaultdict(set)  # tên món trong menu -> id clip có lời nhắc món đó
for i, r in LN.items():
    for m in r.get("mon_nhac_den") or []:
        NHAC[str(m).split(" (còn gọi")[0].strip()].add(i)
agg = collections.defaultdict(lambda: {"n": 0, "tot": 0, "giay": 0.0, "ids": []})
for r in rows:
    for m in filter(None, (r[7] or "").split("; ")):
        a = agg[m]; a["n"] += 1; a["giay"] += r[3]; a["ids"].append(r[0]); a["tot"] += r[18] == "Tốt"
mon_rows = sorted(([m, a["n"], a["tot"], round(a["giay"]), ", ".join(a["ids"]), ", ".join(sorted(NHAC.get(m, ())))]
                   for m, a in agg.items()), key=lambda x: (-x[1], x[0]))
ws2 = wb.create_sheet("Món")
sheet(ws2, ["Món", "Số clip", "Số clip Tốt", "Tổng giây", "ID clip", "Clip có lời nhắc món"], mon_rows, [30, 9, 11, 10, 90, 34])
khong_co = sorted(menu_names - set(agg))
ws2.append([]); ws2.append(["Món trong menu CHƯA có clip nào (" + str(len(khong_co)) + "):"]); ws2[ws2.max_row][0].font = Font(bold=True)
for m in khong_co: ws2.append([m])

# Lọc
loc = []
zips = collections.defaultdict(lambda: [0, 0, 0])
for z in ts["zip"]:
    a = zips[z["zip"]]; a[0] += 1; a[1] += z["extracted_same_size"]; a[2] += z["size"]
for zname, (n, same, size) in sorted(zips.items()):
    loc.append(["File zip trùng", zname, f"{n} clip, {same}/{n} đã giải nén đúng cỡ trong source, {size / 2**30:.1f} GB", "Có thể xoá zip (người dùng tự xoá)"])
for r in rows:
    if r[18] == "Yếu": loc.append(["Clip yếu", r[1], f"chất lượng {r[14]}; {r[15]}", "Hạn chế dùng"])
    if r[9] in ("SAI", "Thiếu món"): loc.append(["Tên file lệch hình", r[1], f"{r[9]}; hình thấy: {r[7] or r[8]}", "Xem lại tên file"])
    if r[12]: loc.append(["Có chữ/logo in sẵn", r[1], r[12], "Che/cắt khi dùng"])
    if r[3] < 3: loc.append(["Quá ngắn (<3 giây)", r[1], f"{r[3]} giây", "Chỉ làm cảnh chèn"])
    if "khó nhận" in (r[20] or "") or "chưa chắc" in (r[20] or ""): loc.append(["Món khó nhận", r[1], r[20], "Người duyệt chốt"])
    if r[18] == "Chưa xem": loc.append(["Chưa xem", r[1], "chưa có kết quả xem khung", "Xem bổ sung"])
for i in sorted(AM):
    bo = AM[i].get("bo") or []
    if bo:
        loc.append(["Whisper bỏ câu bịa", FILE_CUA_ID.get(i, AM[i].get("file")), " | ".join(mo_ta_bo(b) for b in bo), "Người duyệt soát; không dùng làm lời"])
for i in sorted(LN):
    ln = LN[i]
    if ln.get("tin_cay") == "thap":
        chi = f"nói: {ln.get('noi_gi', '')}" + (f"; ghi chú: {ln['ghi_chu']}" if ln.get("ghi_chu") else "")
        loc.append(["Lời khó nghe (tin_cay thấp)", FILE_CUA_ID.get(i, ""), chi, "Soát lại trước khi dùng lời"])
ws3 = wb.create_sheet("Lọc"); sheet(ws3, ["Loại", "File", "Chi tiết", "Gợi ý"], loc, [24, 40, 70, 24])

# Ghi chú
ws4 = wb.create_sheet("Ghi chú")
for line in [
    f"Tạo: {datetime.date.today()} bằng lam-excel.py. Nguồn: thư mục clip gốc (chỉ đọc, không sửa clip).",
    "Cách làm: ffprobe đo thông số; mỗi clip trích 8 khung đều nhau ghép 1 ảnh (cột 'Ảnh 8 khung'); AI xem ảnh ghi cảnh/chất lượng.",
    "Tên món/sản phẩm chỉ ghi vào cột chính khi khớp danh sách --menu. Thấy mà không có trong danh sách nằm ở cột 'Món/đồ khác'.",
    "Xếp loại: Tốt = chất lượng ≥4, không chữ in sẵn, ≥3 giây; Yếu = chất lượng ≤2 (hoặc ≤3 có khung đen); còn lại Được.",
    "Lấy mẫu 8 khung/clip nên có thể sót chi tiết giữa các khung; tên do máy nhận từ hình, người duyệt nên soát sheet 'Lọc'.",
    "Lời nói: Whisper large-v3 nghe trên máy (CPU), lọc câu bịa; có thể soát thêm lời + hình bằng AI.",
    LUAT_LOI,
    "Tiếng nền: PANNs CNN14 (Cnn14_mAP=0.431; trọng số CC-BY-4.0 — ghi công: Kong, Cao, Iqbal, Wang, Wang, Plumbley (2020), PANNs: Large-Scale Pretrained Audio Neural Networks for Audio Pattern Recognition, Zenodo 3987831; mã MIT) chạy trên máy, cửa sổ 1 s; 'lời nói' chỉ tính khi Whisper cũng nghe thấy lời. Máy nhận theo mẫu âm thanh nên có thể nhầm (xèo chiên hay bị nghe thành máy/quạt). 'Giữ tiếng gốc?': Có = tiếng ngon ≥ 40% và nhạc/đám đông/máy < 20%; Không = nhạc hoặc đám đông hoặc máy ≥ 40%; còn lại Tuỳ. Cảnh nấu (loai_canh=nau) mà ra máy/quạt thì ghi 'ồn bếp (xèo/hút mùi)' và Tuỳ (máy hay lẫn xèo với quạt); 'khác: …' = lớp AudioSet đứng đầu của clip.",
]: ws4.append([line])
ws4.column_dimensions["A"].width = 140
wb.save(OUT)
print("saved", OUT, len(rows), "rows;", sum(r[18] == "Chưa xem" for r in rows), "chua xem;", len(LOI), "dong loi noi;", len(AM), "clip am-thanh")
