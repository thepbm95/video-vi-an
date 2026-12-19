# Vị An AI Video Studio (`video-vi-an`)

## 1. Công cụ này làm gì?

**Vị An AI Video Studio** là phần mềm làm video món ăn dạng dọc (9:16, để đăng TikTok, Reels, Shorts) chạy ngay trên máy tính Windows của quán. Gói này đã nạp sẵn **kiến thức riêng của Nhà hàng Vị An** (đã lọc bỏ thông tin cá nhân):

- **Phần mềm dựng video**: mở bằng trình duyệt web ngay trên máy tính. AI lên ý tưởng, chọn cảnh từ kho clip của quán, ghép chữ và hiệu ứng, dựng video; nhân viên kiểm duyệt trước khi tải về đăng.
- **Kiến thức Vị An có sẵn (`vi-an\`)**: thực đơn đã duyệt (111 món và 5 set), thông tin 2 cơ sở và hotline của quán, mô tả cảnh của 136 clip, 703 nhãn tên món đã xác nhận, 3 bài học "Báo sai", 23 luật dựng video, bộ chữ (font) và nhãn dán (sticker) có giấy phép.

**Hai lưu ý trước khi bắt đầu:**
1. Gói này (khoảng 14 MB) **không chứa các tệp video clip**. Bạn cần có sẵn thư mục clip đã lọc của quán trên máy để nối vào phần mềm (Bước 1 hoặc Bước 3).
2. Phần mềm trong gói đã cập nhật lên **giai đoạn B** (giao diện Biên tập mới, bảng phân cảnh, hiệu ứng 3D, Flow...). Tài liệu hướng dẫn chi tiết ở `vi-an\huong-dan\HUONG-DAN-giai-doan-B.md`. Một số tính năng dựng nâng cao của giai đoạn B tắt mặc định trong `.env.example` (xem mục **Giai đoạn B** bên dưới để bật).

---

## 2. Cần chuẩn bị gì?

- **Máy tính**: Windows 10 hoặc Windows 11 (64-bit).
- **Ổ đĩa**: còn trống nhiều GB (bộ nhận diện giọng nói, chữ và cảnh quay nặng vài GB, chưa kể clip và video dựng).
- **Mạng Internet**: cần khi cài đặt, khi tải bộ nhận diện lần đầu và khi nhờ AI viết kịch bản.
- **Tài khoản AI**: tài khoản **Claude gói Pro hoặc Max**. Studio dùng gói đăng ký có sẵn, **không** dùng khoá API trả phí theo lượt.
- **Thư mục clip của quán**: các tệp `.mp4` đã lọc (nối lúc cài hoặc nối sau).

---

## 3. Bước 1: Cài đặt trên Windows

### Mở cửa sổ lệnh (PowerShell) đúng thư mục
1. Giải nén gói `video-vi-an` vào một thư mục ngắn gọn, **không nằm trong OneDrive** (ví dụ `C:\video-vi-an`).
2. Mở thư mục `video-vi-an` đó.
3. Bấm vào **thanh địa chỉ** phía trên cùng của cửa sổ thư mục, gõ `powershell` rồi nhấn **Enter**. (Trên Windows 11 có thể bấm chuột phải vào vùng trống rồi chọn **Open in Terminal**.)

### Chạy lệnh cài đặt
Dán lệnh sau vào cửa sổ PowerShell rồi nhấn **Enter**:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\cai-dat.ps1
```

- Nếu máy thiếu công cụ (Python 3.12, `uv`, Node.js, `pnpm`, FFmpeg), máy hỏi **cài ngay không `[c/k]`**: gõ `c` rồi **Enter**. Nếu Windows hiện bảng xin quyền cài, bấm **Yes**. Muốn máy tự đồng ý hết, thêm `-DongY` vào cuối lệnh.
- Bước cài bộ nhận diện thông minh (nghe lời nói, đọc chữ trên hình, tìm cảnh theo nội dung) tải vài GB nên nhanh hay chậm tuỳ mạng.
- Ở bước cuối, máy hỏi **đường dẫn thư mục clip của quán**. Chưa có thì **để trống rồi nhấn Enter** để nối sau ở Bước 3. Nếu nhập ngay, máy nhập và phân tích toàn bộ clip, có thể mất **nhiều giờ** tuỳ số clip và máy (tiến độ báo mỗi 10 giây).
- **Chạy lại an toàn**: nếu bị ngắt giữa chừng, chạy lại đúng lệnh trên; bước nào xong rồi máy tự bỏ qua.
- Nếu vừa cài xong công cụ mà PowerShell vẫn báo thiếu, đóng cửa sổ, mở cửa sổ PowerShell **mới** và chạy lại.

<details>
<summary>Các tuỳ chọn nâng cao của <code>scripts\cai-dat.ps1</code> (không bắt buộc)</summary>

| Tuỳ chọn | Khi nào dùng |
|---|---|
| `-DongY` | Tự đồng ý cài mọi phần mềm còn thiếu, không hỏi `[c/k]`. |
| `-ThuKho` | Chạy thử: chỉ kiểm tra máy thiếu gì và in kế hoạch, không cài hay ghi gì. |
| `-KhoClip "D:\Clip-Vi-An"` | Truyền sẵn đường dẫn thư mục clip để nối luôn. |
| `-BoQuaKhoClip` | Bỏ qua việc hỏi nối kho clip (nối sau bằng `scripts\noi-kho-clip.ps1`). |
| `-KhongML` | Không cài bộ nhận diện thông minh (nhẹ hơn vài GB, nhưng máy không tự nghe lời nói, không đọc chữ trên clip và không tìm cảnh theo ý nghĩa). |
| `-BoQuaCaiPhanMem` | Không cài thêm phần mềm hệ thống, chỉ dùng những gì đã có. |

</details>

### Chỉnh cài đặt xuất video không nhạc (làm một lần sau khi cài)
Theo quy định của quán, video xuất ra **không ghép nhạc nền và tắt tiếng gốc của clip** (nhân viên tự thêm nhạc xu hướng khi đăng). Tệp `.env` mới tạo mặc định vẫn giữ tiếng gốc, nên mở `.env` trong thư mục gói bằng **Notepad**, sửa hoặc thêm hai dòng rồi lưu:

```ini
VIAN_RENDER_SOURCE_AUDIO=mute
VIAN_RENDER_ALLOW_SILENT=true
```

(Tuỳ chọn: thêm `VIAN_CLAUDE_MODEL=opus` nếu muốn dùng model viết kịch bản mạnh nhất như quán đang dùng.) Sau khi sửa `.env`, khởi động lại studio (Bước 4).

---

## 4. Bước 2: Cài và đăng nhập Claude (AI viết kịch bản)

`cai-dat.ps1` chưa tự cài công cụ `claude` (Claude Code). Nếu máy chưa có, mở cửa sổ PowerShell **mới** (để nhận `npm` vừa cài) và chạy:

```powershell
npm install -g @anthropic-ai/claude-code
```

Sau đó đăng nhập bằng gói **Claude Pro / Max** (không dùng khoá API):
1. Gõ `claude` rồi nhấn **Enter**.
2. Gõ `/login` rồi nhấn **Enter**.
3. Chọn đăng nhập bằng tài khoản gói và hoàn tất trên trình duyệt vừa mở.
4. Gõ `claude --version` để kiểm tra (hiện số phiên bản là xong).

---

## 5. Bước 3: Nối kho clip của quán (nếu chưa nối ở Bước 1 hoặc có clip mới)

Mở PowerShell trong thư mục gói và chạy:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\noi-kho-clip.ps1 -KhoClip "D:\Duong-dan\Thu-muc-clip"
```

Mẹo lấy đường dẫn không cần gõ tay: bấm chuột phải vào thư mục clip, chọn **Copy as path**, hoặc kéo thả thư mục vào cửa sổ PowerShell. Đường dẫn có dấu cách phải nằm trong dấu ngoặc kép.

- **Chạy thử**: thêm `-ThuKho` để chỉ xem danh sách clip sẽ nhập; thêm `-Gioi 5` để thử 5 clip đầu.
- **Chỉ xếp hàng nhập**: thêm `-KhongPhanTich` (việc phân tích chạy sau, khi bật studio).
- **Clip gốc an toàn**: studio chỉ **đọc** clip gốc rồi lưu bản làm việc riêng trong `data\`, không sửa hay xoá tệp gốc. Chạy lại nhiều lần không nhập trùng.
- **Tự khớp nhãn món đã duyệt**: sau khi phân tích xong, máy nạp lại 703 nhãn tên món, 3 bài học Báo sai và mô tả cảnh. Máy nhận đúng từng clip theo nội dung tệp (đổi tên tệp trên máy vẫn khớp); nếu nội dung khác thì đối chiếu theo tên tệp.

---

## 6. Bước 4: Mở, khởi động lại và dừng studio

```powershell
# Mở studio và tự mở trình duyệt
powershell -ExecutionPolicy Bypass -File scripts\chay.ps1

# Khởi động lại (sau khi sửa .env)
powershell -ExecutionPolicy Bypass -File scripts\chay.ps1 -KhoiDongLai

# Tắt hẳn studio
powershell -ExecutionPolicy Bypass -File scripts\chay.ps1 -Dung
```

- Studio chạy **ngầm ở nền**: đóng cửa sổ PowerShell thì trang web vẫn chạy. Muốn tắt hẳn mới chạy `-Dung`.
- Nếu studio đang chạy mà chạy lại `chay.ps1`, máy chỉ mở lại trang web.
- Tuỳ chọn: `-KhongMoTrinhDuyet` (không tự mở trình duyệt), `-Port 8080` (đổi cổng nếu cổng 8000 đang bận).

---

## 7. Làm một video từ đầu tới lúc đăng

1. **Mở studio**: chạy `scripts\chay.ps1`; trình duyệt mở `http://127.0.0.1:8000` (chỉ mở được trên chính máy này). Nhập **tên hiển thị** của bạn (không có mật khẩu hay mã PIN).
2. **Tạo video**: ở mục **Tạo video**, chọn kiểu video hoặc gõ ý tưởng (để trống thì AI tự gợi ý), rồi bấm **Viết kịch bản**. AI chọn cảnh trong kho và viết kịch bản dựa trên thực đơn đã duyệt, **không bịa tên món**.
3. **Xác nhận món**: món nào chưa xác nhận sẽ **không hiện tên trên video**. Kiểm lại chữ trên hình (tối thiểu 48 px), đúng địa chỉ cơ sở (**145 Hoàng Cầu** hoặc **37 Quang Trung**; cảnh không rõ cơ sở thì không ghi).
4. **Dựng video**: bấm **Dựng video**, chờ xong rồi xem bản thử.
5. **Duyệt hoặc sửa**: chưa ổn thì bấm **Yêu cầu sửa** (ghi rõ chỗ cần sửa để AI viết lại cùng ý tưởng) hoặc **Báo sai** (cảnh sai món hoặc cắt ghép xấu, để máy rút kinh nghiệm). Đạt thì bấm **Duyệt**, rồi **Tải về** video, chú thích và ảnh bìa (video dài khoảng 13,5 đến 61,5 giây).
6. **Đăng**: tải lên TikTok, Reels hoặc Shorts, tự chọn nhạc xu hướng trong ứng dụng, dán chú thích rồi đăng. Video có cảnh do AI tạo thì bật nhãn "Nội dung do AI tạo".

> Hướng dẫn thao tác màn Biên tập mới (giai đoạn B) xem ở `vi-an\huong-dan\HUONG-DAN-giai-doan-B.md`. Tài liệu `docs\operations.md` mô tả thêm việc vận hành và bảo trì.

---

## 7b. Giai đoạn B: cờ bật trong `.env` và lệnh bảo trì kho

Các màn giao diện mới của giai đoạn B bật sẵn. Riêng các bước dựng chữ kiểu mới, dò vùng món/nồi, hiệu ứng 3D Three.js tắt mặc định trong `.env.example` để an toàn; muốn bật đủ giai đoạn B:

1. **Cài thư viện Three.js** *(chỉ cần khi bật hiệu ứng 3D)*:
   ```powershell
   npm --prefix tools\threejs ci
   ```
   *(Cần Node.js; dùng `VIAN_THREEJS_MODE=auto` hoặc `software` nếu máy không có GPU rời.)*

2. **Bật cờ trong `.env`** (mở `.env` bằng Notepad, sửa hoặc thêm các dòng sau rồi chạy `scripts\chay.ps1 -KhoiDongLai`):
   ```ini
   VIAN_RENDER_TEXT_LOOKS=true
   VIAN_RENDER_SOLID_LOOK_TOP=true
   VIAN_RENDER_REGION_FOCUS=true
   VIAN_RENDER_THREEJS=true
   VIAN_IMPORT_REGIONS=true
   ```
   - `VIAN_RENDER_TEXT_LOOKS` / `VIAN_RENDER_SOLID_LOOK_TOP`: bật vẽ chữ kiểu mới (ảnh PNG) và đặt thẻ đặc ở mép trên khi chưa rõ món.
   - `VIAN_RENDER_REGION_FOCUS`: dùng vùng món/nồi đã dò để định tâm zoom/spotlight và vị trí khói nóng.
   - `VIAN_RENDER_THREEJS`: bật hiệu ứng 3D Three.js (`VIAN_THREEJS_MODE=auto`).
   - `VIAN_IMPORT_REGIONS`: bật dò vùng món/nồi/lửa/vung khi nhập clip mới (tải model ~600 MB lần đầu). Nếu muốn hiện thêm nút đặt mốc mở vung trên giao diện web, build lại web với `NEXT_PUBLIC_STEAM_LID=1`.

3. **Lệnh bảo trì kho (`quet-lai-kho`) sau khi nối kho clip**:
   Sau khi đã nối kho clip (`scripts\noi-kho-clip.ps1`), chạy lệnh bảo trì để quét lại OCR dày (ngưỡng `0.2`) và dò vùng (`regions`) cho toàn bộ cảnh đã nhập. Luôn chạy thử `--dry-run` trước rồi mới chạy thật:
   ```powershell
   uv run python -m vian_studio.intelligence.rescan_library --dry-run
   uv run python -m vian_studio.intelligence.rescan_library
   ```
   - Có thể chạy từng phần hoặc thử ít trước: `--only ocr`, `--only regions`, `--limit 20`, `--source <id>`.
   - Nếu ngắt giữa chừng (`Ctrl+C`), chạy lại đúng lệnh trên sẽ làm tiếp từ chỗ dừng; tiến độ lưu ở `<data_root>\logs\`.

4. **Bản cắt ghép mới (tháng 12/2026): cập nhật từ bản cũ**:
   Bản này giúp AI và máy chọn điểm cắt hợp hơn. AI xem dải 4 khung của mỗi cảnh và đoạn "đang có động tác". Máy không kết thúc cảnh giữa động tác, dời cảnh ra khỏi đoạn tối ở đầu và cuối file, và không để chuyển cảnh âm thầm biến thành cắt thẳng. Các tính năng này bật sẵn, không cần cờ mới.
   Khi cập nhật từ bản cũ: tắt studio, chạy `powershell -ExecutionPolicy Bypass -File scripts\build.ps1` (có `alembic upgrade head` tới `0011`), rồi đo lại kho cũ theo đúng thứ tự:
   ```powershell
   uv run python -m vian_studio.intelligence.rescan_library --only edge-dark
   uv run python -m vian_studio.intelligence.rescan_library --only cut-profile
   ```
   Clip nhập mới sau khi cập nhật được đo tự động, không cần chạy lại hai lệnh trên.

5. **Cập nhật nhỏ: hoà tan dài, bỏ hiệu ứng hơi nóng/khói**:
   Chuyển cảnh hoà tan (dissolve) giờ dài ~1 s (chồng tối đa 1/3 clip ngắn hơn trong hai clip; clip quá ngắn dùng chồng thường), AI chỉ đặt khi hai cảnh cùng tông. Hiệu ứng hơi nóng/khói (2D và 3D) đã bỏ: không còn đề xuất; bản nháp cũ còn hiệu ứng này vẫn dựng được, chỉ bỏ hiệu ứng và ghi cảnh báo. **Không cần migration**: tắt studio, cập nhật mã, mở lại.
   Thêm tài liệu và công cụ phụ (không nằm trong quy trình dựng): `docs\so-hieu-ung.md` (sổ hiệu ứng: nên dùng khi nào, tránh khi nào, trần mỗi video), `vi-an\catalog\nguon-clip.xlsx` (catalog 227 clip nguồn: thông số, món, chất lượng, lời nói, tiếng nền), `tools\hieu-ung-thu\` (script thử hiệu ứng, thử nghiệm, chưa vào studio) và `tools\catalog\` (công cụ lập catalog kho clip ra Excel).

---

## 8. Sao lưu dữ liệu

Chạy định kỳ (chạy được cả khi studio đang mở):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\backup.ps1
```

- Sao lưu sang ổ khác (nên làm, để hỏng ổ C không mất bản sao): `scripts\backup.ps1 -Destination "D:\VianBackups"`, hoặc đặt `VIAN_BACKUP_ROOT=D:\VianBackups` trong `.env`. Thêm `-DryRun` để chỉ xem trước.
- Mặc định bản sao nằm ở `VianBackups\backup-NămThángNgày-GiờPhútGiây\` trong thư mục người dùng Windows của bạn.
- **Có sao lưu**: cơ sở dữ liệu `vian.db`, video đã duyệt, giọng đọc, nhạc, thực đơn. **Không** sao lưu `.env` và **không** sao lưu clip gốc (rất nặng): tự sao lưu thư mục clip sang ổ rời hoặc đám mây.

---

## 9. Nguồn AI khác (Codex, Antigravity)

Mặc định studio dùng **Claude** (`VIAN_AI_PROVIDER=claude`). Giai đoạn B có thêm lựa chọn thử nghiệm **Codex** (`codex`, tài khoản ChatGPT) và **Antigravity** (`agy`, tài khoản Google) trong **Cài đặt → Nguồn AI viết kịch bản**, nhưng **chưa khuyến nghị dùng thay Claude**: Codex còn gợi nhầm tên món ở bước lên ý tưởng, Antigravity dựng kịch bản rất chậm.

---

## 10. Lỗi thường gặp

- **Điện thoại hoặc máy khác không vào được (`403 local_only`)**: đúng thiết kế, studio chỉ mở trên chính máy đang cài, tại `http://127.0.0.1:8000`.
- **Gõ `claude` báo không tìm thấy lệnh**: chưa cài Claude Code hoặc chưa mở PowerShell mới. Chạy `npm install -g @anthropic-ai/claude-code`, mở PowerShell mới rồi gõ `claude` và `/login`.
- **Báo chưa đăng nhập Claude**: gõ `claude`, rồi `/login`.
- **Báo chờ hạn mức AI**: tài khoản tạm hết lượt; đợi máy tự thử lại hoặc đổi tài khoản rồi bấm thử lại.
- **Báo chưa có thực đơn đã duyệt (`brand_menu_missing`)**: chạy `uv run python -m vian_studio.tools.import_vian_knowledge --stage base`.
- **Báo thiếu bộ nhận diện (ML) hoặc lỗi phân tích lặp lại**: chạy lại `scripts\cai-dat.ps1 -BoQuaKhoClip`, rồi `scripts\chay.ps1 -KhoiDongLai`.
- **Studio không lên được**: thử `scripts\chay.ps1 -Port 8080` (rồi mở `http://127.0.0.1:8080`); kiểm tra `.env` còn dòng `VIAN_HOST=127.0.0.1`; xem tệp `.err.log` mới nhất trong `data\logs\` để gửi người phụ trách kỹ thuật.

---

## 11. Riêng tư và an toàn dữ liệu

- Gói đã được quét bằng `scripts\quet-rieng-tu.py`: không chứa thông tin cá nhân của khách hay nhân viên, tên tài khoản máy, khoá API hay video gốc; chỉ giữ thông tin công khai của quán (tên, địa chỉ, hotline, thực đơn, giá). Chạy lại bộ quét trước mỗi lần đăng gói.
- **Không đưa lên mạng** các thứ sinh ra trên máy quán: tệp `.env`, thư mục `data\` (cơ sở dữ liệu, video dựng, nhật ký) và kho clip gốc.
- **Không** dùng công cụ mở studio ra ngoài mạng (`ngrok`, `cloudflared`, `tailscale serve`, proxy ngược) trỏ vào `127.0.0.1:8000`: người truy cập qua đó vào thẳng studio mà không cần mật khẩu.

---

## 12. Giấy phép

- **Font (`vi-an\fonts\`)**: SIL Open Font License 1.1 cho cả 18 tệp (16 họ font, kèm `OFL-*.txt`); dùng và nhúng vào video được kể cả thương mại, không bán riêng tệp font.
- **Sticker (`vi-an\stickers\`)**: Apache 2.0 (`LICENSE-APACHE-2.0.txt`), 8 hình Noto Emoji.
- **Mã nguồn studio**: **Thiếu ở nguồn** (chưa chọn giấy phép; chủ dự án quyết định trước khi phát hành công khai).

Tài liệu cũ của studio: `docs/studio-readme.md`, `docs/operations.md`, `docs/handoff.md`.
