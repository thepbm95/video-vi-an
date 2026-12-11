# Font của Vị An

Nguồn: thư mục `rendering/fonts/` của nhánh giai đoạn B của studio (chưa có trong bản mã hiện tại của gói này). Tất cả đều là **SIL Open Font License 1.1** (OFL): dùng, nhúng vào video, đóng gói và phân phối lại được, kể cả thương mại; không được bán riêng font như một sản phẩm, và font bị sửa không được dùng "Tên Font Dành Riêng". Bản OFL đầy đủ của từng họ font nằm cạnh file: `OFL-<họ>.txt`.

## Cách đã kiểm giấy phép
Mỗi file `.ttf` được đọc bảng `name` (mã 0 bản quyền, 13 mô tả giấy phép, 14 địa chỉ giấy phép): cả 18 file đều ghi "SIL Open Font License, Version 1.1" kèm dòng bản quyền bên dưới. 16 file `OFL-*.txt` tương ứng 16 họ font (khớp 1-1 với tên họ). Không kiểm được từ nguồn gốc trực tuyến trong lần đóng gói này (không tải lại); mọi thứ ghi dưới đây lấy từ chính file trong gói.

| Họ font | Tệp | Bản quyền (nguyên văn trong file) | Giấy phép |
|---|---|---|---|
| Baloo 2 | `Baloo2[wght].ttf` | Copyright 2019 The Baloo 2 Project Authors (https://github.com/EkType/Baloo2) | OFL 1.1 (ghi trong chính file font) |
| Barlow Condensed | `BarlowCondensed-Bold.ttf` | Copyright 2017 The Barlow Project Authors (https://github.com/jpt/barlow) | OFL 1.1 (ghi trong chính file font) |
| Be Vietnam Pro | `BeVietnamPro-Bold.ttf` | Copyright 2021 The Be Vietnam Pro Project Authors (https://github.com/bettergui/BeVietnamPro) | OFL 1.1 (ghi trong chính file font) |
| Be Vietnam Pro Light | `BeVietnamPro-Light.ttf` | Copyright 2021 The Be Vietnam Pro Project Authors (https://github.com/bettergui/BeVietnamPro) | OFL 1.1 (ghi trong chính file font) |
| Be Vietnam Pro SemiBold | `BeVietnamPro-SemiBold.ttf` | Copyright 2021 The Be Vietnam Pro Project Authors (https://github.com/bettergui/BeVietnamPro) | OFL 1.1 (ghi trong chính file font) |
| Bricolage Grotesque 96pt ExtraBold | `BricolageGrotesque[opsz,wdth,wght].ttf` | Copyright 2022 The Bricolage Grotesque Project Authors (https://github.com/ateliertriay/bricolage) | OFL 1.1 (ghi trong chính file font) |
| Chonburi | `Chonburi-Regular.ttf` | Copyright (c) 2015, Cadson Demak (info@cadsondemak.com) | OFL 1.1 (ghi trong chính file font) |
| Fraunces | `Fraunces[SOFT,WONK,opsz,wght].ttf` | Copyright 2020 The Fraunces Project Authors (github.com/undercasetype/Fraunces) | OFL 1.1 (ghi trong chính file font) |
| Inter | `Inter[opsz,wght].ttf` | Copyright 2016 The Inter Project Authors (https://github.com/rsms/inter) | OFL 1.1 (ghi trong chính file font) |
| Lora | `Lora[wght].ttf` | Copyright 2011 The Lora Project Authors (https://github.com/cyrealtype/Lora-Cyrillic), with Reserved Font Name "Lora". | OFL 1.1 (ghi trong chính file font) |
| Newsreader 16pt | `Newsreader[opsz,wght].ttf` | Copyright 2020 The Newsreader Project Authors (http://github.com/productiontype/Newsreader) | OFL 1.1 (ghi trong chính file font) |
| Nunito ExtraLight | `Nunito[wght].ttf` | Copyright 2014 The Nunito Project Authors (https://github.com/googlefonts/nunito) | OFL 1.1 (ghi trong chính file font) |
| Paytone One | `PaytoneOne-Regular.ttf` | Copyright 2011 The Paytone Project Authors (https://github.com/googlefonts/paytoneFont) | OFL 1.1 (ghi trong chính file font) |
| Phudu Light | `Phudu[wght].ttf` | Copyright 2022 The Phudu Project Authors (https://github.com/duongtrtype/DTPhudu) | OFL 1.1 (ghi trong chính file font) |
| Playfair Display | `PlayfairDisplay[wght].ttf` | Copyright 2017 The Playfair Display Project Authors (https://github.com/clauseggers/Playfair-Display), with Reserved Font Name "Playfair Display". | OFL 1.1 (ghi trong chính file font) |
| Playwrite VN | `PlaywriteVN[wght].ttf` | Copyright 2023 The Playwrite Project Authors (https://github.com/TypeTogether/Playwrite) | OFL 1.1 (ghi trong chính file font) |
| Plus Jakarta Sans | `PlusJakartaSans[wght].ttf` | Copyright 2020 The Plus Jakarta Sans Project Authors (https://github.com/tokotype/PlusJakartaSans) | OFL 1.1 (ghi trong chính file font) |
| Sigmar One | `SigmarOne-Regular.ttf` | Copyright 2011 The Sigmar One Project Authors (contact@sansoxygen.com) | OFL 1.1 (ghi trong chính file font) |

Hai file giấy phép có địa chỉ thư của tác giả font (Chonburi: Cadson Demak; Sigmar One: Sans Oxygen). Đó là dòng bản quyền của tác giả, OFL bắt buộc giữ nguyên, không phải thông tin cá nhân của quán.

## Bộ chữ
`font-packs.json`: **bộ chính "Vị An"** (Baloo 2 ExtraBold cho tiêu đề + Be Vietnam Pro cho dòng phụ) và 9 bộ p1-p9 chủ quán đã xem duyệt:

| Bộ | Phong cách | Tiêu đề | Phụ |
|---|---|---|---|
| vi_an | Bộ chính Vị An | Baloo 2 (ExtraBold 800) | Be Vietnam Pro (SemiBold; thêm Bold) |
| p1 | Sang trọng ấm cúng | Playfair Display (700) | Be Vietnam Pro Light |
| p2 | Hiện đại tối giản | Bricolage Grotesque (800) | Plus Jakarta Sans (600) |
| p3 | Trẻ trung vui nhộn | Paytone One | Nunito (800) |
| p4 | Viết tay nghệ thuật | Playwrite VN (400) | Lora (600) |
| p5 | Truyền thống Việt, hoài niệm Hà Nội | Fraunces (800) | Lora (600) |
| p6 | Đường phố, nhịp bếp | Phudu (800) | Barlow Condensed Bold |
| p7 | Bistro | Chonburi | Inter (600) |
| p8 | Cổ điển retro | Sigmar One | Nunito (800) |
| p9 | Thanh lịch tối giản | Newsreader (400) | Inter (500) |

## Chưa chắc
- Dấu tiếng Việt chồng (ẩ ễ ộ ừ ữ ỡ ặ) ở cỡ 48 px: **CHƯA KIỂM bằng mắt** trong gói này. Playwrite VN: nguồn Google Fonts chỉ liệt kê subset `menu`, tên "Playwrite Việt Nam" gợi ý đủ dấu nhưng cần xem glyph; độ đậm tối đa 400 (mảnh).
- Mã studio trong gói này chưa đọc thư mục font này; bộ chữ chỉ được dùng khi gắn mã giai đoạn B.
