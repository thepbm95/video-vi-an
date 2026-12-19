# Công cụ lập catalog kho clip

Các script đo, xem khung và nghe âm thanh cho một kho clip lớn, rồi gộp thành một file Excel tổng
(`lam-excel.py`). Chúng chạy riêng, không nằm trong quy trình của studio. Gói không kèm clip, khung ảnh,
kết quả thô (`*.jsonl`), môi trường ảo hay model.

Cần: Python 3.10+, ffmpeg + ffprobe (trên PATH), `pillow`, `openpyxl`. Nghe lời: `faster-whisper` (model large-v3
phải có sẵn trong bộ nhớ đệm, chạy CPU). Tiếng nền: xem `tieng-nen/README.md`.

Hai biến môi trường dùng chung: `NGUON_CLIP` (thư mục clip gốc, chỉ đọc; mặc định `./source`) và
`THU_MUC_LAM_VIEC` (nơi ghi `thong-so.json`, `khung.json`, `khung/`, `ket-qua/`; mặc định thư mục hiện tại).
Nhãn chữ trên tờ khung dùng font `FONT_CHU` (mặc định thử Arial Bold của Windows, rồi DejaVu Sans Bold).

## Thứ tự làm

1. `do-thong-so.py`: ffprobe mọi clip -> `thong-so.json` (độ dài, độ phân giải, fps, xoay, HDR, có tiếng, ngày quay;
   cả file zip trùng với clip đã giải nén).
2. `khung.py`: 8 khung đều nhau mỗi clip -> `khung/<id>.jpg` (tờ lưới có ghi giây) + `khung.json` (id, file, hash khung).
   Có clip mới: chạy lại `do-thong-so.py`, rồi `khung-them.py --dry` (xem trước), `khung-them.py` (id nối tiếp,
   không đụng khung cũ).
3. Xem các tờ khung (người hoặc AI xem ảnh) và ghi nhãn từng clip vào `ket-qua/*.jsonl` (mỗi dòng
   `{"id", "mon": [...], "chat_luong": 1-5, "loai_canh", "mo_ta", ...}`).
4. `nghe.py`: Whisper nghe lời từng clip -> `ket-qua/am-thanh.jsonl` (có lọc câu "bịa" quen thuộc của Whisper).
   `loc-lai.py` lọc lại file đó theo luật mới mà không chạy lại Whisper.
5. `tieng-nen/nghe-nen.py`: loại tiếng nền (xèo, dao thớt, nhạc, máy...) bằng PANNs -> `ket-qua/tieng-nen.jsonl`.
6. `lam-excel.py`: gộp tất cả thành `catalog/nguon-clip.xlsx` (sheet Clip, Lời nói, Món, Lọc, Ghi chú). Tuỳ chọn
   `--menu` (danh sách "mã|Tên" để đối chiếu tên), `--sua` (JSON người duyệt sửa/xác nhận sau cùng, đè kết quả máy),
   `--clips-cu` (catalog cũ nối thêm). Khi thử, luôn truyền `--out` khác bản thật.

## Lưu ý riêng tư

Excel và `ket-qua/*.jsonl` chứa lời nói nguyên văn trong clip và ghi chú về người trong hình. Đọc lại trước khi
chia sẻ ra ngoài.

## Ghi công

Tiếng nền dùng PANNs CNN14: Kong, Cao, Iqbal, Wang, Wang, Plumbley (2020), "PANNs: Large-Scale Pretrained Audio
Neural Networks for Audio Pattern Recognition", Zenodo 3987831. Trọng số CC-BY-4.0; mã MIT. Nhãn AudioSet: dữ liệu CC BY 4.0,
ontology CC BY-SA 4.0.
