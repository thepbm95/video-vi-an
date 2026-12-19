# Hiệu ứng thử (thử nghiệm, chưa vào studio)

Các script dựng demo để so sánh và đánh giá hiệu ứng trước khi cân nhắc đưa vào studio. Chúng không nằm trong
quy trình dựng video của studio và không bị studio gọi tới. Gói không kèm video demo, ảnh, mặt nạ hay
trọng số model.

| Thư mục | Thử gì | Chạy |
|---|---|---|
| `hoa-tan-dai/` | So hoà tan ngắn (0,3 s) với hoà tan dài (~1 s). Hoà tan dài đã được gắn vào studio (xem README gốc) | `python hoa-tan-dai/hoa-tan-dai.py --nguon ./clip --ra ./ra --doan a.mov:1.2:3.4 --doan b.mov:4.4:3.2` |
| `nhip-nhanh/` | Dựng nhịp nhanh theo phách nhạc: cảnh ~0,2 s, một cảnh chậm 0,5x, tối dần. Gồm dò phách (`do-phach.py`) | `python nhip-nhanh/do-phach.py nhac.mp3`, rồi `python nhip-nhanh/dung-nhip-nhanh.py cau-hinh.json` |
| `mon-nho-ra/` | Đối tượng "nhô ra khỏi thẻ": tách nền, đóng băng khung cắt, hình bay thành 3 thẻ ngang bằng nhau, bố cục chốt cuối video | xem bên dưới |

Cần: Python 3.10+, ffmpeg (trên PATH, hoặc đặt biến `FFMPEG` là đường dẫn tới ffmpeg), `numpy`. Riêng
`mon-nho-ra/`: `opencv-python`, `pillow`, `onnxruntime`. Mọi đường dẫn là tham số, biến môi trường hoặc
file cấu hình JSON; không có đường dẫn riêng của máy người dùng trong mã (chỉ font hệ thống mặc định khi không đặt `FONT_CHU`).

## Thử "đối tượng nhô ra khỏi thẻ" (`mon-nho-ra/`)

1. Sao chép `cau-hinh-vi-du.json` thành `cau-hinh.json`, sửa: thư mục clip (`nguon`), font chữ (`font`, nên là
   font biến thiên có trục wght; font tĩnh vẫn chạy), 3 đối tượng (file, giây lấy, giây cắt/đóng băng, chữ trên thẻ),
   màu nhấn (`mau`, mặc định trung tính).
2. `CAU_HINH=cau-hinh.json python -I prep.py` giải mã 3 đoạn và lưu khung cắt.
3. `CAU_HINH=cau-hinh.json python -I build_masks.py` dựng mặt nạ, rồi MỞ ảnh soát `tmp/mat-na-*.png`
   (mép hồng, ngoài mặt nạ tối): mặt nạ lem hay sót thì chỉnh `mat_na` trong cấu hình rồi chạy lại.
4. `CAU_HINH=cau-hinh.json python -I compose.py` dựng `tmp/video.mp4` (chưa nhạc, ghép nhạc bằng ffmpeg).
5. Kiểm: `do-bo-cuc.py` (khe, bề ngang hình), `overlap.py` (% đối tượng bị thẻ che), `verify.py video.mp4`
   (khung đóng băng trùng khung cắt), `to-khung.py video.mp4 to-khung.jpg` (tờ khung 2 khung/giây để xem bằng mắt).

Bố cục tự giảm bề ngang hình (từ 490 px) tới khi 3 hộp bao + 2 khe >= 42 px lọt vùng 10 % -> 78 % chiều cao.
Cần đối tượng chiếm <= 2/3 khung để có chỗ cho chữ; video chưa có tiếng động.

## Model tách nền (KHÔNG kèm trong gói)

`matte.py` chạy `isnet-general-use` và `birefnet-general` bằng `onnxruntime` (CPU). Tải model ONNX riêng và đặt vào
thư mục model theo cấu trúc `<thư mục>/<tên model>/<tên model>.onnx`; thư mục lấy từ biến
`MO_HINH_TACH_NEN` (mặc định `~/.rembg/models`). Các model này thường được lấy qua thư viện `rembg` hoặc trang
phát hành của tác giả; bạn tự tải và tự kiểm giấy phép.

Giấy phép (người dùng tự kiểm trước khi dùng):
- IS-Net (isnet-general-use): MÃ nguồn Apache 2.0; giấy phép của TRỌNG SỐ `isnet-general-use` CHƯA rõ,
  nên không dùng cho video thương mại khi chưa kiểm.
- BiRefNet (birefnet-general): MIT.

## Khác

- `hoa-tan-dai.py`, `dung-nhip-nhanh.py` ghi bản chậm 4 lần (không tiếng) cạnh video để xem kỹ chỗ chuyển.
- Phách dò bằng ffmpeg + numpy chỉ ở mức vừa phải với nhạc êm ít bộ gõ: cần nghe bằng tai.