# Quy tắc sản phẩm của Vị An Studio

Các quy tắc vận hành và nội dung đã được chủ quán chốt, viết thành quy tắc (không kèm lịch sử trao đổi). Chỗ nào chưa có nguồn thì ghi "Thiếu ở nguồn". Các con số đang chạy nằm ở `luat-nha.md`.

## 1. Cách dùng
- Studio chỉ dùng trên **một máy tính, bằng trình duyệt ngay trên máy đó** (127.0.0.1). Không có giao diện điện thoại, không có mã PIN, không đặt proxy hay tunnel trước ứng dụng.
- Chỉ dùng **gói đăng ký**, không dùng khoá API trả phí. Kịch bản viết qua Claude Code đã đăng nhập; giọng đọc là ghi âm tay hoặc Gemini miễn phí (tuỳ chọn).
- Model viết kịch bản mặc định của quán: **opus** (`VIAN_CLAUDE_MODEL=opus`), ưu tiên chất lượng hơn tốc độ.
- Clip, cơ sở dữ liệu và thực đơn thật không đưa lên mạng; gói này chỉ mang kiến thức đã lọc.

## 2. Thực đơn và tên món
- Thực đơn lấy từ **ảnh thực đơn của quán, chép ra `menu/vian-menu.json`**: 111 món + 5 set, giá tính theo nghìn đồng, chưa gồm VAT.
- Chưa có thực đơn đã duyệt thì studio **từ chối** viết kịch bản hoặc dựng video, để không in sai tên món.
- **Tên món chỉ hiện khi có bằng chứng**: chữ hoặc lời trong chính clip, hoặc đã "Xác nhận món" cho cảnh đó. Tên chỉ suy từ hình thì để "chưa rõ món" và không hiện lên video.
- Món mới **Chả cá lăng** có ở cả hai cơ sở; mẻ clip 96 đến 136 (`clip-096` đến `clip-136`) là món này. Niêu đất kho ở nền các clip đó chưa xác nhận là món gì.
- "Báo sai" của nhân viên (Sai món, Cắt ghép sai, Ý tưởng không hợp, Khác) thành **bài học** cho lần viết sau, đồng thời hạ hoặc đổi nhãn đúng cảnh bị báo; bài học thu hồi được.

## 3. Thông tin quán và cơ sở
- Quán có **hai cơ sở**: 145 Hoàng Cầu và 37 Quang Trung. Mỗi nội dung phải ghi đúng cơ sở của cảnh quay; cảnh không có biển hay số nhà thì không ghi cơ sở.
- Tên, địa chỉ, hotline và lời mời "Đặt Bàn" hiện trên thẻ kết video lấy từ `restaurant.json`.

## 4. Hình ảnh và quyền dùng clip
- Được dùng **mọi clip** và **mọi cảnh có khách, nhân viên, người review**, không cần xác nhận từng cảnh. Cảnh cận tên riêng của khách đặt tiệc thì nên che.
- Cúp, tấm Michelin (cả tấm đời cũ lẫn tấm 2026) trong clip là của Vị An, dùng được.
- Clip trùng hệt nhau thì giữ một bản. Clip mở đầu bằng hoạt hình khoa học là cố ý, dùng làm hook được.
- Cảnh có **chữ in sẵn** vẫn dùng nhưng **hạ ưu tiên**. Logo CapCut và khung đen cuối clip nên cắt.
- Nội dung của người khác hay thương hiệu khác (khung bình luận, tên tài khoản bên thứ ba) không phải tuyên bố của quán: che hoặc cắt nếu dùng lại.

## 5. Âm thanh
- Video xuất ra **không có nhạc nền**; nhân viên chọn nhạc xu hướng khi đăng TikTok hoặc Reels. Âm thanh gốc của clip có thể là nhạc có bản quyền nên chế độ tắt tiếng gốc được dùng.
- Meme và sticker (chỉ hình, không tiếng) được thêm.

## 6. Hiệu ứng và kiểu chữ
- Mỗi video tối đa **2 chuyển cảnh mạnh**, còn lại là hiệu ứng nhẹ; cỡ chữ nhỏ nhất **48 px**; phóng cận tối thiểu 15%.
- Bảy kiểu video: Kể chuyện món, Top 3 món, Cận cảnh chậm, Hậu trường bếp, Góc nhìn khách, Không gian nhà hàng, Nhanh dồn dập (`planning/formats.py`). Kể chuyện món và Không gian chịu cùng kiểm tra như năm kiểu còn lại.
- Bộ chữ chính của quán là **Baloo 2 + Be Vietnam Pro**, kèm 9 bộ phụ (`fonts/README.md`).
- Các hiệu ứng 3D, cảnh hoạt hoạ, kiểu chữ mở rộng và một số kiểu chuyển cảnh/hiệu ứng khác thuộc phần mở rộng của studio, có thể chưa nằm trong bản mã của gói. Hiệu ứng không đạt (nhiễu hình kiểu glitch, gợn nước, xoáy khi trộn, kiểu chữ ruy băng cũ) đã bị loại.

## 7. Cảnh AI và hiệu ứng 3D theo từng kịch bản
- Cảnh AI (Flow) và hiệu ứng Three.js **chỉ dùng trên kịch bản đã được duyệt**. Trình tự: kịch bản được duyệt, AI đọc cả kịch bản và đề xuất từng chỗ dùng (ví dụ đảo chảo, khuấy, bày món), người phụ trách đồng ý rồi mới làm.
- Cảnh AI chỉ dùng khung đầu và khung cuối **thật** của quán, không bịa món; video có cảnh AI phải bật nhãn "Nội dung do AI tạo" khi đăng. Mỗi cảnh Flow tốn lượt nên luôn hỏi xác nhận trước.
- Khói nồi có vung chỉ bốc sau khi vung rời miệng nồi; tia lửa chỉ ở cảnh có lửa thật.

## 8. Quy trình duyệt
- Ý tưởng, kịch bản, xác nhận món, dựng, xem thử, rồi duyệt hoặc yêu cầu sửa. Yêu cầu sửa có ghi chú và kịch bản được viết lại **cùng ý tưởng** theo ghi chú. Sau đó xuất.
- "Video của tôi" hiện 200 kịch bản mới nhất; kịch bản cũ vẫn lưu. Có kho để cất kịch bản chưa dựng.
- Hiệu ứng mới: **dựng video mẫu để người phụ trách xem và duyệt rồi mới gắn vào studio**.
