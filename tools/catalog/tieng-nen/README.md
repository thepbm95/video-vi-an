# Nhận loại tiếng nền (PANNs CNN14)

`nghe-nen.py` cắt âm thanh từng clip thành cửa sổ 1 s (bước 0,5 s), chạy PANNs CNN14 (527 lớp AudioSet), rồi
`nhom.py` gộp thành nhóm: xèo chiên, dao thớt, sôi/rót, nồi xoong, lời nói, đám đông, nhạc, máy/quạt, im, khác.
Kết quả mỗi clip: nhóm chính, % từng nhóm, các đoạn theo nhóm, lớp AudioSet đứng đầu và gợi ý "giữ tiếng gốc?"
(co / khong / tuy). Ngưỡng và bảng nhóm ở đầu `nhom.py`; chỉnh rồi chạy `nghe-nen.py --gop-lai` (chỉ cần numpy,
không chạy lại model).

## Cài

- Thư viện: `torch` (bản CPU), `panns-inference` 0.1.1, `librosa`, `soundfile`, `numpy`. Nên dùng môi trường ảo riêng.
- Model và nhãn KHÔNG kèm trong gói. Tải checkpoint `Cnn14_mAP=0.431.pth` (Zenodo 3987831) và
  `class_labels_indices.csv` (AudioSet), đặt vào thư mục model (`THU_MUC_MO_HINH`, mặc định `./model` cạnh script): checkpoint nằm ngay trong thư mục
  model, còn file nhãn nằm trong thư mục con `home`, rồi `panns_data` (tên file giữ nguyên).
- Checkpoint là định dạng pickle cũ (trước PyTorch 1.6): `nghe-nen.py` nạp bằng `weights_only=False`. Chỉ dùng
  với checkpoint chính chủ tải từ Zenodo (đã quét opcode: chỉ có OrderedDict và tensor).

## Chạy

```
THU_MUC_LAM_VIEC=./lam-viec NGUON_CLIP=./source python nghe-nen.py [--ids 001,002] [--limit N] [--out file.jsonl]
python nghe-nen.py --gop-lai      # gộp lại từ xs/*.npy theo ngưỡng mới, GHI ĐÈ file --out
```

## Luật đã thêm so với phiên bản gốc của PANNs

1. Cổng âm lượng: cửa sổ RMS < -40 dBFS coi là "im" (model hay nghe ra nhạc trong tiếng ồn rất nhỏ).
2. Nhóm "khác": cửa sổ đủ to nhưng không nhóm nào vượt ngưỡng (`KHAC_RIENG=False` để gộp vào "im").
3. Cổng Whisper cho "lời nói": cửa sổ chỉ tính là lời nói khi chồng thời gian với đoạn lời Whisper đã giữ
   (`ket-qua/am-thanh.jsonl`); `LOI_CHONG_WHISPER=False` để tắt.
4. Mỗi cửa sổ có thể thuộc nhiều nhóm (sigmoid từng lớp) nên tổng % có thể > 100.
5. Nhóm "máy/quạt" hay lẫn với xèo chiên và lửa bếp: ở cảnh nấu nên coi là "ồn bếp" (`lam-excel.py` làm vậy).

## Giấy phép và ghi công

| Thứ | Giấy phép |
|---|---|
| Trọng số PANNs CNN14 (Zenodo 3987831, Kong et al. 2020) | CC-BY-4.0: phải ghi công tác giả |
| Mã PANNs gốc (qiuqiangkong/audioset_tagging_cnn) và thư viện panns-inference | MIT |
| Nhãn AudioSet | dữ liệu CC BY 4.0; ontology (nhãn) CC BY-SA 4.0 |

Ghi công: Qiuqiang Kong, Yin Cao, Turab Iqbal, Yuxuan Wang, Wenwu Wang, Mark D. Plumbley (2020), "PANNs:
Large-Scale Pretrained Audio Neural Networks for Audio Pattern Recognition", IEEE/ACM TASLP.
