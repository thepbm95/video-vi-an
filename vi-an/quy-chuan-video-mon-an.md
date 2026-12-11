# Quy chuẩn video món ăn Vị An — bản đề xuất

Ngày 2026-11-11. Bản đề xuất gốc gửi chủ quán duyệt. Phần "Luật nhà" đã được đưa vào mã studio (xem `luat-nha.md` và `luat-nha.json` cho các con số đang chạy); các phần khác (bảng "Gu của chủ", kiểm trước khi dựng đầy đủ) chưa làm.

Bản này mượn cách đóng gói tiêu chuẩn và một số con số từ dự án mã nguồn mở Ghost Editor. Chỉ mượn ý tưởng và con số; không dùng code hay hình, tiếng của họ. Họ làm cho video người nói trước máy quay, nên mọi luật về món ăn dưới đây là viết riêng cho quán.


## Chủ đã quyết (11/11)

| Việc | Quyết định |
|---|---|
| Cảnh có chữ in sẵn | Vẫn dùng vì kho clip còn ít; hạ ưu tiên. Khi có thêm clip sạch thì siết dần. |
| Cảnh có người rõ mặt | Dùng tự do, không cần xác nhận. |
| Chuyển cảnh mạnh | Tối đa 2 mỗi video. Giữa các chỗ đó vẫn dùng đều các hiệu ứng nhẹ (chữ chạy, phóng, lia…). |
| Cỡ chữ nhỏ nhất | Nâng từ 44 lên 48 px. |
| Hai kiểu "Kể chuyện món" và "Không gian" | Áp kiểm tra như 5 kiểu còn lại. |
| Meme, sticker | Được thêm (hình, không tiếng): nhạc sẽ ghép sau trong TikTok. |
| Thứ tự làm | Máy kiểm trước, rồi hiệu ứng mới. |

---

## 1. Ba tầng luật

| Tầng | Là gì | Ai đổi được |
|---|---|---|
| **Luật nhà** | Đúng cho mọi video của quán. Có con số, có máy kiểm. | Chủ |
| **Phong cách theo kiểu video** | Mỗi kiểu (Top 3, Cận cảnh chậm, Không gian…) một bộ số riêng: nhịp cắt, hiệu ứng được dùng, lượng chữ. | Chủ, khi thêm kiểu mới |
| **Gu của chủ** | Mỗi lần chủ nói "đừng làm thế nữa" thành một luật đo được, ghi rõ ngày và câu chủ nói. | Chủ, bất cứ lúc nào |

Nguyên tắc: luật nào cũng phải đo được và được máy kiểm **trước khi dựng**. Lời dặn AI mà không có máy kiểm thì coi như chưa có luật.

---

## 2. Luật nhà

Cột "Hiện nay": **Chặn** = máy đã kiểm và chặn. **Dặn** = mới chỉ là lời dặn AI. **Chưa** = chưa có gì.

### 2.1 Ba giây đầu

| Luật | Con số | Hiện nay | Đề xuất |
|---|---|---|---|
| Chữ mở đầu có từ giây 0 | 0 giây | Chặn | Giữ |
| Chữ mở đầu ngắn | tối đa 14 từ | Chặn | Giữ |
| Cảnh đầu có chuyển động | trong 1,5 giây đầu | Chưa | Thêm: cảnh đầu phải là clip động hoặc có phóng/lia |
| Hình đầu khớp câu mở đầu | — | Chỉ được AI kiểm sau khi dựng | Thêm cảnh báo ngay ở bước Xem kịch bản khi cảnh đầu không có nhãn nào khớp chữ mở đầu |

### 2.2 Nhịp cắt

| Luật | Con số | Hiện nay | Đề xuất |
|---|---|---|---|
| Độ dài mỗi cảnh | theo kiểu video (mục 3) | Chặn ở 5 kiểu; 2 kiểu "Kể chuyện món" và "Không gian" được miễn | Bỏ miễn trừ, áp cho cả 7 kiểu |
| Chuyển cảnh mạnh (quét, phóng, vỡ ô, loé trắng…) | tối đa 2 mỗi video | Chưa | Thêm, máy chặn |
| Phần còn lại | cắt thẳng hoặc mờ chồng 0,3 giây | Dặn | Thêm, máy cảnh báo |
| Không dùng cùng một kiểu chuyển cảnh quá 2 lần liền | 2 | Dặn | Thêm, máy cảnh báo |
| Clip cuối kết bằng cắt thẳng | — | Dặn | Thêm, máy tự sửa |

### 2.3 Chữ trên màn hình

| Luật | Con số | Hiện nay | Đề xuất |
|---|---|---|---|
| Thời gian đọc | chữ đứng ít nhất 0,3 giây mỗi từ, tối thiểu 1 giây | Chưa | Thêm, máy chặn |
| Mỗi lúc một lớp chữ ở cùng vị trí | 1 | Chặn ở 5 kiểu | Áp cho cả 7 kiểu |
| Cỡ chữ nhỏ nhất | 48 px (hiện chữ thân có thể co tới 44) | Chặn ở mức 44 | Nâng sàn lên 48 |
| Vùng an toàn | chừa trên 200, dưới 480, trái 60, phải 120 px | Chặn | Giữ; xem lại mép phải (TikTok che khoảng 150 px) |
| Tương phản chữ với nền | — | Chữ trắng viền đen có nền mờ sẵn | Giữ, không cần kiểm thêm |
| Không ghi giá, khuyến mãi, giải thưởng, địa chỉ, hotline trong chữ | — | Dặn | Thêm máy kiểm theo danh sách từ |

### 2.4 Chữ in sẵn trên clip nguồn

Đây là lỗ hổng lớn nhất. Nhiều clip của quán có chữ in sẵn ("Ốc chuối đậu -275", "Làm ở nhà hàng thì được ăn free những gì"). Hệ thống đã lưu toạ độ từng dòng chữ đó nhưng không dùng.

| Luật | Hiện nay | Đề xuất |
|---|---|---|
| Không đặt chữ mới đè lên vùng có chữ in sẵn | Dặn | Máy tự dời chữ mới sang vị trí trống (trên / giữa / dưới); không còn chỗ thì cảnh báo |
| Ưu tiên cảnh sạch chữ | Chưa | Cảnh có chữ in sẵn bị hạ điểm khi chọn cảnh |
| Cảnh có chữ in sẵn chiếm quá nhiều khung | Chưa | Không dùng làm cảnh mở đầu và cảnh kết |

### 2.5 Hình

| Luật | Con số | Hiện nay | Đề xuất |
|---|---|---|---|
| Cảnh mờ hoặc quá tối | tự loại | Chặn | Giữ |
| Không lặp cảnh của video vừa duyệt | — | Chặn | Giữ |
| Một clip nguồn không chiếm quá nhiều | 30% video | Cảnh báo | Giữ |
| Clip độ phân giải thấp | cạnh ngắn dưới 720 px | Chỉ gắn nhãn | Hạ điểm khi chọn cảnh |
| Đúng loại cảnh cho đúng kiểu video | xem mục 3 | Chưa | Thêm (cần kiểm trước xem nhãn cảnh hiện có phân biệt được "cận món" với "không gian" không) |
| Lộ thiết bị quay, người lạ rõ mặt | — | AI nhắc sau khi dựng | Giữ ở bước AI |

### 2.6 Tên món

Giữ nguyên: chỉ gọi tên món khi chữ hoặc lời trên chính clip đó ghi đúng tên trong menu. Chữ máy đọc sai dấu thì sửa từng cảnh sau khi nhìn hình. Đã có máy chặn ở cả bước viết lẫn bước dựng.

### 2.7 Ngân sách hiệu ứng

| Luật | Con số | Hiện nay | Đề xuất |
|---|---|---|---|
| Khoảng một phần ba số cảnh có chuyển động | 35%, ít nhất 3 cảnh | Máy tự bù khi thiếu | Thêm trần: không quá 60% |
| Hiệu ứng lớn (ghép ô, rung, đen trắng nở màu) | 1 lần mỗi 5 giây | Dặn | Máy cảnh báo |
| Rung | tối đa 2 lần mỗi video | Dặn | Máy chặn |
| Thẻ ảnh nghiêng, đen trắng nở màu | 1 lần mỗi video | Dặn | Máy chặn |
| Rọi sáng | 1 lần mỗi 10 giây | Cảnh báo | Giữ |
| Cùng một kiểu chữ chạy | không quá 3 lần liền | Dặn | Máy cảnh báo |

### 2.8 Màu, âm thanh, kết

| Luật | Hiện nay | Đề xuất |
|---|---|---|
| Màu ấm / rực chỉ cho cận món, không phủ cả video | Dặn | Máy cảnh báo khi quá nửa số cảnh có lớp màu |
| Xuất không nhạc (nhạc thêm trong TikTok) | Đang chạy theo cài đặt của quán | Ghi thành luật nhà; sửa chỗ tài liệu trong code đang nói khác |
| Thẻ kết 2,5 giây, chỉ lấy thông tin quán đã lưu | Chặn | Giữ |
| Câu kết là câu hỏi hoặc dư vị, không ép đặt bàn | Dặn + AI kiểm | Giữ |

---

## 3. Phong cách theo kiểu video

Số "độ dài cảnh" và "tổng thời lượng" là số đang chạy. Hai cột cuối là đề xuất mới.

| Kiểu | Độ dài cảnh | Tổng | Chuyển cảnh mạnh tối đa | Loại cảnh nên có |
|---|---|---|---|---|
| Top 3 món | 0,8–2,5 giây | 15–35 giây | 2 | Mỗi món ít nhất một cảnh cận rõ món |
| Cận cảnh chậm | 1,5–4 giây | 15–35 giây | 0 | Từ 80% là cận món |
| Hậu trường bếp | 0,8–2,5 giây | 15–35 giây | 2 | Từ 50% là cảnh đang nấu |
| Góc nhìn khách | 1–3 giây | 15–35 giây | 1 | Có cảnh tới quán, cảnh bàn, cảnh món |
| Nhanh dồn dập | 0,4–1 giây | 15–20 giây | 2 | Toàn cảnh món, không lặp món liền nhau |
| Kể chuyện món | 0,6–2,5 giây (đang được miễn) | 15–60 giây → đề xuất 15–35 | 1 | Có cảnh chuẩn bị và cảnh món |
| Không gian nhà hàng | 0,6–2,5 giây (đang được miễn) | 15–60 giây → đề xuất 15–35 | 0 | Từ 60% là cảnh không gian, bàn, lối vào; cận món không quá 40% |

Dòng cuối chặn đúng lỗi sáng 11/11: video "Không gian" mà 10 trên 11 cảnh là cận món.

---

## 4. Chuyển động và hiệu ứng nên thêm

Ghost Editor dựng bằng trang web chạy ẩn, Vị An dựng bằng FFmpeg. Kiểu nào chỉ là chữ hoặc khối màu di chuyển, phóng, mờ, đổi màu thì viết lại được. Kiểu 3D, kiểu tách món khỏi nền thì bỏ.

Vị An đã có: chữ bật, gõ chữ, mờ dần, tô từ khoá, nhấp nhô, rơi nảy, trượt vào, rung chữ, đổi màu, karaoke; phóng, đẩy, lia, nghiêng, rung, rọi sáng; màu ấm, rực, đen trắng nở màu, màu đậm dần; khoảng 20 kiểu chuyển cảnh; 6 kiểu ghép ô.

### Nên thêm (làm lại được bằng FFmpeg)

| # | Hiệu ứng | Trông ra sao | Con số tham khảo | Hợp với |
|---|---|---|---|---|
| 1 | **Số lớn** | Số 1, 2, 3 chiếm nửa màn hình, co lại rồi nhường chỗ cho món | co từ 148% về 100% trong 0,9 giây | Top 3 |
| 2 | **Chữ dập** | Từng cụm 2–3 từ đập xuống, hơi nảy | từ 130% về 100% trong 0,13 giây | Mở đầu, Nhanh dồn dập |
| 3 | **Khối màu quét sau từ khoá** | Một khối vàng quét từ trái sang phải phía sau từ quan trọng | quét trong 0,12–0,3 giây | Tên món, câu kết |
| 4 | **Gạch chân chạy** | Vạch chân kéo dài dưới từ khoá | 0,4 giây | Cận cảnh chậm, Không gian |
| 5 | **Chữ từ mờ thành rõ** | Từng từ hiện ra từ mờ, trôi nhẹ lên | 0,26 giây mỗi từ | Cận cảnh chậm, Góc nhìn khách |
| 6 | **Mở đầu phóng mạnh** | Chữ mở đầu phóng từ rất to về vừa, hình giật nhẹ theo | chữ 270% về 100% trong 0,6 giây; hình 124% về 100% | Mọi kiểu trừ Cận cảnh chậm |
| 7 | **Đếm số** | Con số chạy từ 0 lên | 0,6 giây | "3 món", "5 bước" |
| 8 | **Đóng dấu** | Tem nghiêng đập xuống như con dấu | từ 260% về 100% trong 0,1–0,2 giây | "Món mới", "Phải thử" |
| 9 | **Đứng hình rồi phóng** | Dừng ở khoảnh khắc đẹp nhất, phóng nhẹ vào | đứng 1,4 giây, phóng 130% | Cảnh món hoàn chỉnh |
| 10 | **Tua nhanh** | Đoạn nấu chạy nhanh | 2–3 lần | Hậu trường bếp |
| 11 | **Chuyển cảnh quất** | Hình quất ngang rất nhanh, hơi vượt đà | 0,35 giây | Nhanh dồn dập, Top 3 |
| 12 | **Hạt phim và viền tối** | Lớp hạt mịn, bốn góc tối nhẹ | hạt 7%, viền tối 45% | Cận cảnh chậm, Không gian |
| 13 | **Danh sách gạch dần** | Các dòng trượt vào lần lượt, gạch từng dòng | mỗi dòng 0,28 giây | Top 3, Hậu trường bếp |
| 14 | **Sticker và meme bật** | Một hình nhỏ (mặt thèm ăn, tim, lửa, hoặc ảnh meme của quán) bật lên cạnh món, lắc nhẹ rồi biến mất | bật trong 0,3–0,4 giây, nghiêng khoảng 4°, đứng 1,8 giây; 1–3 lần mỗi phút; đặt ngay sau khoảnh khắc đáng chú ý, không đặt trước | Top 3, Nhanh dồn dập, Góc nhìn khách |

Về nguồn hình cho số 14: bộ biểu tượng cảm xúc mã nguồn mở thì dùng tự do. Ảnh meme lấy trên mạng là hình của người khác; muốn dùng thì chủ tự chọn và bỏ vào một thư mục riêng của quán, hệ thống chỉ lấy từ thư mục đó.

### Không làm

- Chữ xoay trên trống 3D, chữ lật như thẻ, chữ rơi từng chữ cái: cần trình duyệt, tốn công, dễ rối mắt trên hình món ăn.
- Chữ nằm sau món, sticker cắt từ hình: phải tách món khỏi nền, máy quán không có GPU.
- Giao diện giả điện thoại / máy tính, bản đồ vẽ tay, biểu đồ: không hợp nội dung của quán.
- Tiếng động: quán xuất không tiếng, nhạc ghép sau trong TikTok.

---

## 5. Gu của chủ

Hiện "Báo sai" và ghi chú duyệt chỉ là chữ tự do gửi cho AI đọc; AI có thể quên. Đề xuất thêm một bảng luật do chủ đặt, mỗi dòng gồm: câu chủ nói, cái máy đo, giới hạn, mức (chặn hoặc cảnh báo), ngày.

Những dòng có thể ghi ngay từ các quyết định chủ đã đưa ra:

| Chủ đã nói | Thành luật |
|---|---|
| Phóng 10% khó thấy | Phóng tối thiểu 15% |
| Hiệu ứng đã duyệt | Giữ các mức mạnh hiện tại làm mặc định |
| Xuất không nhạc | Không chèn nhạc nền |
| Giữ luật tên món, cứu từng cảnh sau khi nhìn hình | Không tính tên món khớp một phần |
| Giữ model mạnh nhất viết kịch bản | `VIAN_CLAUDE_MODEL=opus` |

---

## 6. Kiểm tra tự động

| Lúc | Hiện nay | Đề xuất thêm |
|---|---|---|
| **Trước khi dựng**, ở bước Xem kịch bản | Dải khung hình (đang nâng cấp), khoá nút Dựng khi món chưa xác thực | Một ô "Kiểm trước khi dựng" liệt kê luật nào chặn, luật nào cảnh báo, kèm số đo: số cảnh, cảnh ngắn nhất, số chuyển cảnh mạnh, phần trăm cận món, chữ nào đứng quá ngắn, chữ nào đè chữ in sẵn |
| **Sau khi dựng** | Kiểm kỹ thuật (kích thước, độ dài, khung đen, chữ tràn) và AI xem lại | Giữ |

