# Cẩm nang vận hành Vị An AI Video Studio (Operations Guide)

Tài liệu hướng dẫn chi tiết dành cho quản trị viên và người vận hành hệ thống Vị An AI Video Studio trên môi trường Windows.

---

## 1. Chỉ dùng trên chính máy này

- Studio chỉ có một cách chạy: `scripts\start-local.ps1`, nghe trên `127.0.0.1:8000`. Chỉ trình duyệt trên chính máy tính này mở được; điện thoại, tablet hay máy khác trong Wi-Fi bị từ chối (`403 local_only`).
- **Không có mã PIN.** Chế độ mạng LAN, mã PIN, khoá đăng nhập khi nhập sai và "đăng xuất tất cả" đã được bỏ. Các dòng `VIAN_LAN_MODE`, `VIAN_ACCESS_PIN`, `VIAN_SESSION_SECRET`, `VIAN_LOGIN_*` còn trong `.env` cũ bị bỏ qua: một mã PIN còn ghi ở đó **không bảo vệ gì nữa**. Nên xoá các dòng đó.
- `VIAN_HOST` phải là địa chỉ loopback (`127.0.0.1`). Đặt `0.0.0.0` hay địa chỉ mạng khác thì ứng dụng **từ chối khởi động**. Dù ai đó tự chạy uvicorn với `--host 0.0.0.0`, mọi kết nối không đến từ chính máy này vẫn bị từ chối.

### Không đặt proxy hay tunnel trước ứng dụng
- Proxy hoặc tunnel trên cùng máy (`cloudflared`, `tailscale serve`, `ngrok`, Nginx/Caddy...) kết nối tới ứng dụng từ `127.0.0.1`, nên mọi người dùng qua đó đều trông như chính máy này và **vào thẳng, không cần mật khẩu**.
- Không có chế độ nào bảo vệ trường hợp này. **Tuyệt đối không** chia sẻ studio ra ngoài qua proxy hay tunnel.

### Danh sách Host được phép (chống DNS rebinding)

Ứng dụng chỉ trả lời khi tiêu đề `Host` là một trong các tên trong `VIAN_ALLOWED_HOSTS` (mặc định `localhost`, `127.0.0.1`, `[::1]`; danh sách JSON, không kèm cổng). Host lạ (ví dụ một tên miền lạ trỏ về `127.0.0.1`) nhận `400 invalid_host`. `Origin` của mọi yêu cầu ghi phải đúng địa chỉ trang đang mở (hoặc thuộc `VIAN_CORS_ALLOWED_ORIGINS`). Hai lớp này chặn một trang web lạ đang mở trong cùng trình duyệt gửi lệnh tới studio.

### Phiên đăng nhập, đăng xuất và tên hiển thị

- Đăng nhập chỉ hỏi **tên hiển thị**. Cookie phiên là HttpOnly, SameSite=Strict, được ký bằng một khoá ngẫu nhiên tạo mới mỗi lần máy chủ khởi động; mọi yêu cầu ghi còn phải kèm mã CSRF của phiên.
- **Khởi động lại máy chủ thì mọi phiên kết thúc**: mở lại trang và nhập tên lần nữa.
- **Đăng xuất kết thúc phiên ngay** (phiên đó không dùng lại được cho đến khi máy chủ tắt; sau đó khoá mới cũng làm nó vô hiệu).
- **Tên hiển thị do người dùng tự nhập**, không được xác thực. Cột "người duyệt" và nhật ký kiểm toán (`approved_by`, audit) cho biết *tên đã nhập*, không phải bằng chứng danh tính.
- Thư mục `data/auth/` (nếu còn từ bản cũ) không còn được dùng: ứng dụng không đọc, không ghi; có thể để nguyên.

### Nhập thực đơn lần đầu (bắt buộc)

Hệ thống **không tạo nội dung, không dựng video và không tạo giọng đọc** khi chưa có thực đơn đã duyệt (nó phải biết tên món thật để không in sai). Bản cài mới luôn ở trạng thái này cho đến khi bạn nhập thực đơn:

```powershell
uv run python -m vian_studio.brand.import_menu --file "<đường dẫn>\vian-menu.json" --reviewer "<tên người duyệt>"
```

- `--file`: file thực đơn do chủ nhà hàng cung cấp (JSON). `--reviewer`: tên người chịu trách nhiệm duyệt (tối đa 120 ký tự). Tuỳ chọn: `--db-url`, `--data-root` (ghi đè `VIAN_DATABASE_URL`, `VIAN_DATA_ROOT`).
- Lệnh này **nhập và duyệt trong cùng một bước**; thành công sẽ in `Đã nhập menu: N món, M set ...`. Cần chạy `alembic upgrade head` trước (script `build.ps1` đã làm).
- Cách khác: khi đã đăng nhập, gửi nội dung file bằng `POST /api/brand/menu` (cũng nhập và duyệt luôn, ghi tên người đang đăng nhập). Trên web, mục "Menu món" trong Cài đặt có nút nhập tệp thực đơn cho cùng việc này.
- Thực đơn chỉ đến từ file của chủ nhà hàng: hệ thống không tự tải thực đơn từ trang web (cách đó đã được bỏ vì từng trích ra 0 món). Nhập file mới sẽ thay thực đơn đã duyệt hiện tại ngay khi xác nhận; nhập lại đúng file cũ thì không tạo bản mới.
- Bản chụp không có món nào không thể duyệt, và thực đơn đã duyệt hiện tại được giữ nguyên.

### Phân tích clip và gói Machine Learning (ML)

Khi nhân viên nhà hàng nhập video clip nguồn (từ kênh TikTok hoặc tải từ máy tính), hệ thống sẽ xếp hàng tác vụ `source_analyze` và `source_index` để tự động:
1. Cắt phát hiện cảnh quay (Scene Detection).
2. Nhận diện giọng nói bóc phụ đề (Whisper transcription qua `faster-whisper`).
3. Nhận diện chữ trên khung hình (Optical Character Recognition qua `easyocr`).
4. Trích xuất vector đặc trưng đa phương thức (Multilingual embeddings qua `open_clip_torch`).

#### Yêu cầu cài đặt gói ML
Theo mặc định, lệnh `build.ps1` chạy `uv sync --inexact` nhằm giữ môi trường cài đặt ban đầu gọn nhẹ. Khi chạy tác vụ phân tích, nếu thiếu các gói ML, hệ thống sẽ báo lỗi rõ ràng và có thể hành động được:
`Thiếu gói phân tích hình ảnh/giọng nói (<package>): chạy scripts\build.ps1 -WithMl rồi bấm Thử lại`.

Để cài đặt đầy đủ các gói ML:
```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1 -WithMl
```
(Hoặc lệnh tương đương: `uv sync --inexact --extra ml`).

- **Dung lượng**: Khoảng vài GB (bao gồm PyTorch và các phụ thuộc xử lý ảnh/âm thanh).
- **Kết nối mạng**: Cần kết nối Internet trong lần chạy đầu tiên để các mô hình tải trọng số về cache máy:
  - Transcriber: `whisper_model: "medium"`, ngôn ngữ tiếng Việt (`vi`), sử dụng VAD filter.
  - OCR Engine: `easyocr` với mô hình tiếng Việt (`vi`) và tiếng Anh (`en`).
  - Embedder: `open_clip` với mô hình `xlm-roberta-base-ViT-B-32` (trọng số `laion5b_s13b_b90k`).
- **Thiết bị tính toán (CPU vs GPU)**: Cấu hình `whisper_device`, `ocr_device`, `embedder_device` mặc định là `"auto"` trong `config.py` (tự động nhận diện NVIDIA CUDA GPU nếu khả dụng, ngược lại chạy đa luồng trên CPU). Có thể ép buộc trong `.env`:
  ```ini
  VIAN_WHISPER_DEVICE=cpu
  VIAN_OCR_DEVICE=cpu
  VIAN_EMBEDDER_DEVICE=cpu
  ```
- **Tắt hoàn toàn phân tích ML (nếu máy cấu hình quá yếu hoặc không cần)**:
  Có thể tắt từng adapter bằng cách đặt provider thành `"none"` trong `.env`:
  ```ini
  VIAN_TRANSCRIBER_PROVIDER=none
  VIAN_OCR_PROVIDER=none
  VIAN_EMBEDDER_PROVIDER=none
  ```

## 2. Các nguyên tắc vận hành cốt lõi

### 2.1. Cập nhật cơ sở dữ liệu trước khi chạy (Alembic)
Mỗi lần cập nhật mã nguồn mới hoặc khởi động, cơ sở dữ liệu SQLite cần được đồng bộ cấu trúc:
```powershell
uv run alembic -c apps/api/alembic.ini upgrade head
```
*(Script `start-local.ps1` tự động chạy lệnh này trước khi bật server).*

### 2.2. Quy tắc 1 uvicorn worker
- Uvicorn chạy ở chế độ **1 tiến trình worker** (không dùng cờ `--workers > 1`; `start-local.ps1` đã làm đúng).
- Mỗi tiến trình uvicorn tự tạo khoá ký cookie riêng trong bộ nhớ. Chạy nhiều worker thì cookie do worker này cấp bị worker khác từ chối, gây văng phiên đăng nhập liên tục.

### 2.3. Vận hành Claude Code CLI qua gói Max
- Trí tuệ lập kịch bản và biên tập QC vận hành qua công cụ `claude` (Claude Code CLI) ở chế độ headless: `claude -p`.
- Xác thực dựa trên tài khoản gói Claude Pro/Max đã đăng nhập sẵn trên máy tính (`claude /login`).
- **Tuyệt đối không dùng Anthropic API key** trong hệ thống (không gán biến môi trường `ANTHROPIC_API_KEY`) để tránh phát sinh chi phí theo token ngoài dự kiến.

### 2.4. Cấu hình giọng đọc thuyết minh (Voice-over)
Biến `VIAN_TTS_PROVIDER` trong `.env` hỗ trợ các chế độ:
1. `manual` (Mặc định): Nhân viên hoặc chủ quán tự thu âm hoặc tự tạo file giọng đọc trên Google AI Studio rồi tải file MP3/WAV lên khi tạo kịch bản. Hoàn toàn không cần API key.
2. `gemini`: Sử dụng Google AI Studio API miễn phí, yêu cầu điền `VIAN_GEMINI_API_KEY`.
3. `none`: Tắt tính năng lồng tiếng (chỉ dùng nhạc nền và âm thanh hiện trường).

---

### 2.4b. Xuất không nhạc, thêm nhạc trend khi đăng
**Vì sao.** Nhạc nhúng sẵn trong file video dễ bị nền tảng tắt tiếng hoặc gỡ video trên tài khoản business (nhạc thương mại không dùng được cho tài khoản này), và nhạc nền của clip quay có thể không thuộc quyền của quán. Thư viện nhạc trend ngay trong app TikTok/Reels/Shorts do nền tảng lo giấy phép. Vì vậy video xuất ra **không có nhạc**; nhân viên chọn nhạc trend trong app lúc đăng.

**Cách bật.** Thêm hai biến vào `.env` rồi khởi động lại `start-local.ps1` (và worker):
```
VIAN_RENDER_SOURCE_AUDIO=mute
VIAN_RENDER_ALLOW_SILENT=true
```
- `VIAN_RENDER_SOURCE_AUDIO=mute`: bỏ hoàn toàn âm thanh của các clip nguồn khi dựng (mặc định `keep` là theo kế hoạch của bản nháp).
- `VIAN_RENDER_ALLOW_SILENT=true`: cho phép xuất video không có âm thanh. Biến này **chỉ có tác dụng khi bản dựng không có nhạc, không có lời đọc và âm thanh nguồn bị tắt**; chỉ cần một trong ba thứ đó còn tồn tại thì bản dựng được kiểm tra như bình thường (thiếu hoặc câm tiếng vẫn là lỗi QC). Nếu để `false`, bản dựng không có âm thanh nào sẽ bị QC kỹ thuật từ chối (`audio_missing`).
- Không đặt `VIAN_RENDER_MUSIC_ASSET_ID` (nhạc mặc định) và không cần kích hoạt nhạc nào trong thư viện nhạc: tải nhạc lên là tuỳ chọn, không phải bước bắt buộc để dựng video. Nếu kịch bản có lời đọc (giọng thu của chủ hoặc TTS), video vẫn có tiếng nói nhưng không có nhạc.
- Trang Tổng quan hiển thị hai giá trị này (chỉ đọc) lấy từ `GET /api/settings`. Muốn đổi thì sửa `.env` và khởi động lại.

**Quy trình đăng.**
1. Duyệt bản nháp ở trang xem lại như thường lệ.
2. Với bản đã duyệt (`approved`), bấm **Tải video (MP4)**; có thể tải thêm **Tải caption** (chữ và hashtag) và **Tải ảnh bìa** nếu có.
3. Mở app TikTok/Reels/Shorts trên điện thoại, tải video lên, chọn nhạc trend trong thư viện nhạc của app, dán caption rồi đăng.

---

### 2.5. Cập nhật và dựng lại (`scripts\build.ps1`)
Sau mỗi lần cập nhật mã nguồn, chạy `scripts\build.ps1`: cài thư viện Python (`uv sync --inexact`), nâng cấp CSDL (Alembic) rồi cài giao diện bằng `pnpm install --frozen-lockfile` (đúng phiên bản trong `pnpm-lock.yaml`) và build.

- Gói tuỳ chọn (`ml` cho phiên âm/OCR/tìm cảnh) **không tự mất** khi dựng lại, vì lệnh dùng `--inexact`. Muốn cài hoặc giữ chúng, nêu rõ: `scripts\build.ps1 -Extras ml`.
- Tự gõ `uv sync` (không có `--inexact`) sẽ **gỡ** mọi gói tuỳ chọn không nằm trong `--extra` đã nêu: luôn thêm `--inexact` hoặc liệt kê đủ `--extra`.
- Xem trước các lệnh mà không chạy: `scripts\build.ps1 -DryRun`.
- Gói `ml` ghim `av<16` vì faster-whisper 1.2.1 lỗi với `av` 19; đừng nâng `av` khi chưa có bản faster-whisper sửa lỗi.

### 2.6. Kiểu video, nguồn clip và chống lặp (tuỳ chọn)
Không bắt buộc; mặc định đã dùng được.

| Biến môi trường | Mặc định | Ý nghĩa |
|---|---|---|
| `VIAN_PLANNING_FORMAT_CANDIDATES` | `3` | Số kiểu video "Để AI chọn" đưa cho Claude chọn |
| `VIAN_PLANNING_SOURCE_CAP` | `6` | N cảnh tốt nhất của mỗi clip nguồn được xếp đầu danh sách cảnh |
| `VIAN_PLANNING_TIE_EPSILON` | `0.02` | Các cảnh có điểm chênh nhau dưới mức này được xáo trộn theo từng bản nháp |
| `VIAN_PLANNING_FRESH_BOOST` | `0.1` | "Mới + cũ": điểm cộng cho cảnh của clip mới |
| `VIAN_PLANNING_FRESH_SHARE` | `0.4` | "Mới + cũ": tỉ lệ tối thiểu cảnh clip mới trong danh sách |
| `VIAN_PLANNING_RECENT_TIMELINES` | `8` | Số bản nháp gần nhất cho Claude xem để tránh lặp |
| `VIAN_PLANNING_OVERLAP_WINDOW` | `5` | Số bản nháp gần nhất dùng để so trùng cảnh |
| `VIAN_PLANNING_OVERLAP_MAX` | `0.5` | Tỉ lệ cảnh trùng tối đa với một bản nháp gần đây |
| `VIAN_SEARCH_WEIGHT_PLANNED_USE` | `0.5` | Trọng số một lần dùng cảnh trong kịch bản chưa dựng (so với 1.0 khi đã dựng) |
| `VIAN_SEARCH_PLANNED_SCAN_LIMIT` | `50` | Số bản nháp chưa dựng gần nhất được đọc để tính lần dùng dự kiến |

## 3. Sao lưu và Khôi phục (Backup & Restore)

### 3.1. Sao lưu an toàn
Chạy script sao lưu:
```powershell
powershell -ExecutionPolicy Bypass -File scripts\backup.ps1
```
*(Hoặc xem trước với cờ `-DryRun`).*

- Script sử dụng hàm API online backup của SQLite (`src.backup(dst)`), đảm bảo sao chép an toàn dữ liệu ngay cả khi ứng dụng đang chạy ghi chép mà không gây lock hay hỏng cơ sở dữ liệu.
- Thư mục sao lưu được tạo tự động theo định dạng ngày giờ: `<nơi sao lưu>\backup-YYYYMMDD-HHMMSS\` (`vian.db`, `manifest.txt` và thư mục `files\`).
- **Biến môi trường sao lưu**: `VIAN_BACKUP_ROOT` là biến môi trường cấu hình đường dẫn thư mục sao lưu dành riêng cho script `scripts\backup.ps1` (mặc định `%USERPROFILE%\VianBackups`, tức NGOÀI `data/`; chỉ khi không có thư mục người dùng mới dùng `<data_root>\backups`), không nằm trong `config.py` của backend.
- **Chính sách bảo mật**: Script tuyệt đối **không** sao chép file `.env`, mã bí mật hay cookie đăng nhập vào bản backup.
- **Phạm vi:** cơ sở dữ liệu (`vian.db`) CỘNG các thư mục sau trong `data/`, chép vào `files\` (giữ nguyên cấu trúc): `exports/approved` (video đã duyệt), `music`, `tts`, `inbox/voice` (mẫu giọng), `inbox/voiceover` (bản thu của chủ), `brand` (ảnh chụp/bản duyệt thực đơn). `manifest.txt` ghi số tệp và SHA-256 của CSDL. Script bỏ qua liên kết/junction.
- **KHÔNG sao lưu:** `.env`, `auth/` (khoá/phiên đăng nhập), `renders/`, `temp/`, `handoff/` (tạo lại được), và video gốc `raw/`, `originals/` (rất lớn - hãy sao chép riêng).
- **Đặt nơi sao lưu ở ổ đĩa khác.** Mặc định bản sao lưu nằm ngoài `data/` (`%USERPROFILE%\VianBackups`) nhưng thường vẫn cùng ổ đĩa: ổ cứng hỏng là mất cả hai, script sẽ nhắc. Đặt `VIAN_BACKUP_ROOT` sang ổ khác (ví dụ `D:\VianBackups`) trong `.env`.
- Đường dẫn được truyền cho Python qua tham số dòng lệnh (không ghép vào mã), nên đường dẫn có dấu nháy, khoảng trắng hoặc chữ tiếng Việt vẫn an toàn. Biến `VIAN_BACKUP_PYTHON` (tuỳ chọn) chỉ định `python.exe` thay cho `uv run python`.

### 3.2. Quy trình khôi phục
1. Tắt toàn bộ dịch vụ đang chạy (`Ctrl+C` tại cửa sổ PowerShell).
2. Tìm bản backup gần nhất trong nơi sao lưu (mặc định `%USERPROFILE%\VianBackups`; bản cũ có thể ở `data/backups/`).
3. Copy file `vian.db` từ thư mục backup đè vào `data/vian.db`:
   ```powershell
   Copy-Item $env:USERPROFILE\VianBackups\backup-20261029-XXXXXX\vian.db data\vian.db -Force
   ```
   Muốn khôi phục cả tệp: chép nội dung `files\` của bản sao lưu vào `data\` (giữ nguyên thư mục con).
4. Chạy migration kiểm tra tính toàn vẹn:
   ```powershell
   uv run alembic -c apps/api/alembic.ini upgrade head
   ```
5. Khởi động lại dịch vụ bằng `start-local.ps1`.

---

## 4. Quản lý và Dọn dẹp dung lượng (Storage Cleanup)

Dữ liệu lưu trữ tập trung tại thư mục `data/`:
- `data/sources/`: Video gốc đã tải hoặc nhập vào (cần lưu trữ lâu dài).
- `data/exports/`: Video thành phẩm đã được nhân viên duyệt xuất bản (cần giữ lại).
- `data/temp/`: Các file trung gian trong quá trình cắt ghép, bóc tách audio, tạo keyframe tạm thời.
- `data/renders/`: Các video preview và bản nháp chưa được duyệt hoặc bị từ chối (`rejected`).

**Khuyến nghị định kỳ**:
- Xoá các file rác trong `data/temp/` sau khi hoàn tất các đợt render.
- Xoá các bản dựng có trạng thái `rejected` hoặc `failed` trong cơ sở dữ liệu.
- Tuyệt đối không xoá nhầm các file trong `data/sources/` vì các video đã xuất bản phụ thuộc vào nguồn này để truy xuất nguồn gốc (lineage).

### 4.1. Dọn dẹp an toàn bằng công cụ có sẵn

Thay vì xoá tay, hãy dùng công cụ dọn dẹp. Nó **chỉ** xoá các file dẫn xuất (có thể tạo lại) nằm trong `data/` và đã quá thời hạn lưu giữ:
- file proxy phân tích (`proxies/`) của nguồn đã xử lý xong và không còn cảnh nào chờ lập chỉ mục lại với mô hình embedding hiện tại (mặc định 14 ngày; đổi `VIAN_EMBEDDER_VERSION` hoặc mô hình thì proxy được giữ lại cho đến khi lập chỉ mục xong);
- file của bản render bị `rejected` (`renders/<id>/`, mặc định 30 ngày);
- file tạm do thao tác ghi bị gián đoạn (mặc định 24 giờ) và file tải lên trong `inbox/` mà chưa job nào từng dùng (mặc định 7 ngày; thư mục `inbox/voiceover/` chứa bản ghi âm giọng đọc của chủ quán **không bao giờ** bị xoá);
- dòng embedding mồ côi (cảnh đã bị xoá) và file vector `.npy` không còn dòng nào trỏ tới (sau 24 giờ).

Công cụ **không bao giờ** xoá: video gốc (`raw/`, `originals/`), video đã duyệt xuất bản (`exports/`), file của job hoặc bản render đang chạy (kể cả `approved`), file nhạc/giọng đã đăng ký, bất kỳ đường dẫn nào nằm ngoài `data/` (kể cả qua symlink hoặc junction).

Xem trước danh sách chính xác, không xoá gì cả:
```powershell
uv run python -m vian_studio.jobs.maintenance --dry-run
```
Khi đã hài lòng với danh sách, xoá thật bằng `--apply`. Thời hạn lưu giữ chỉnh trong `.env`: `VIAN_RETENTION_PROXY_DAYS`, `VIAN_RETENTION_TEMP_HOURS`, `VIAN_RETENTION_REJECTED_RENDER_DAYS`, `VIAN_RETENTION_INBOX_DAYS`, `VIAN_RETENTION_ORPHAN_HOURS`.

---

## 5. Xử lý sự cố thường gặp (Troubleshooting)

### Lỗi 1: `ConfigurationError: VIAN_HOST='...' is reachable from other computers ...`
- **Nguyên nhân**: `VIAN_HOST` trong `.env` (hoặc biến môi trường) không phải địa chỉ loopback, ví dụ `0.0.0.0`. Studio chỉ phục vụ chính máy này và không có mã PIN, nên từ chối khởi động.
- **Khắc phục**: Đặt `VIAN_HOST=127.0.0.1` trong `.env` rồi chạy lại `start-local.ps1`.

### Lỗi 0: "Chưa có thực đơn đã duyệt ..." (`brand_menu_missing`, `MenuNotApprovedError`)
- **Nguyên nhân**: chưa nhập/duyệt thực đơn nên mọi lần tạo nội dung, dựng video hoặc tạo giọng đọc bị chặn.
- **Khắc phục**: làm theo mục "Nhập thực đơn lần đầu" ở trên, rồi chạy lại việc bị lỗi (nút tạo lại trên web).

### Lỗi 2: Điện thoại hay máy khác không mở được studio (`403 local_only`)
- **Đây là thiết kế**: studio chỉ phục vụ trình duyệt trên chính máy chạy nó. Hãy mở `http://127.0.0.1:8000` trên máy đó. Không mở tường lửa, không dùng proxy hay tunnel để vào từ máy khác (xem mục 1).

### Lỗi 3: Lỗi `claude: command not found` hoặc Claude không phản hồi
- **Nguyên nhân**: Công cụ `claude` chưa được cài đặt trong PATH hoặc chưa đăng nhập.
- **Khắc phục**: Chạy lệnh `claude` trên PowerShell, gõ lệnh `/login` để hoàn tất đăng nhập bằng trình duyệt. Kiểm tra lại bằng lệnh `claude --version`.

### Lỗi 4: Render video báo lỗi FFmpeg
- **Nguyên nhân**: Chưa cài đặt FFmpeg hoặc FFmpeg không nằm trong PATH hệ thống.
- **Khắc phục**: Tải bản FFmpeg cho Windows, giải nén và thêm thư mục `bin` vào biến môi trường `PATH`. Kiểm tra bằng lệnh:
  ```powershell
  ffmpeg -version
  ```


### Lỗi 4b: Một video nguồn bị chặn nhầm (`blocked`) và không phân tích lại được
- **Nguyên nhân**: nguồn bị chặn (trùng nội dung, chất lượng dưới ngưỡng, tạm thời "source has no file"...) thì phân tích lại không bao giờ nâng nó về trạng thái cũ, và nút "phân tích lại" không áp dụng cho nguồn `blocked`.
- **Khắc phục (chỉ khi chắc chắn bị chặn nhầm)**: tắt dịch vụ, đưa nguồn về `downloaded`, bật lại rồi bấm phân tích lại (hoặc `POST /api/sources/{id}/analyze`):
  ```powershell
  @'
  import sqlite3, sys
  db = sqlite3.connect(sys.argv[1])
  db.execute("update source_videos set import_status = 'downloaded' where id = ? and import_status = 'blocked'", (sys.argv[2],))
  db.commit()
  '@ | uv run python - data\vian.db <mã-nguồn-32-ký-tự-hex>
  ```
  Sao lưu cơ sở dữ liệu trước (mục 3.1). Mã nguồn lấy từ trang Nguồn hoặc `GET /api/sources`.

### Lỗi 5: Phiên âm (transcriber) báo lỗi dựng và cứ lặp lại dù đã cài xong gói ML
- **Nguyên nhân**: Lần dựng transcriber thất bại (thiếu gói `ml`, thiếu model...) được ghi nhớ **cho đến khi worker khởi động lại**; các job sau đó báo cùng lỗi mà không thử dựng lại.
- **Khắc phục**: Sau khi cài `uv sync --inexact --extra ml` (hoặc sửa cấu hình), tắt worker bằng Ctrl+C và chạy lại `start-local.ps1`.

## Gắn mô tả danh mục clip vào tìm cảnh

Phân tích tự động chỉ đọc được lời nói và chữ cháy trên hình, nên cảnh "thái rau" không có từ nào nói vậy và tìm cảnh bằng chữ rất lỏng. Danh mục clip viết tay (`vi-an\catalog\clips.json`) mô tả từng cảnh bằng tiếng Việt (nội dung, món, cách nấu, cỡ cảnh). Lệnh sau chép các từ đó vào cảnh dưới dạng thẻ để tìm cảnh sát hơn:

```powershell
uv run python -m vian_studio.intelligence.import_catalog --file vi-an\catalog\clips.json --dry-run
uv run python -m vian_studio.intelligence.import_catalog --file vi-an\catalog\clips.json
```

- Một nguồn khớp danh mục khi `caption` của nó là tên file bỏ đuôi (giao diện nhập clip đặt tên như vậy: `35.mp4` -> `35`). Mỗi cảnh nhận mô tả của các cảnh danh mục chồng lên nó theo thời gian.
- Lệnh chỉ thêm thẻ (`source_model = catalog`); không đổi điểm số, cảnh hay embedding, và không cần khởi động lại server. Chạy lại sẽ thay thế thẻ danh mục cũ, nên làm lại an toàn sau khi danh mục có thêm clip hoặc một clip được phân tích lại.
- Trong gói `video-vi-an`, `scripts\cai-dat.ps1` và `scripts\noi-kho-clip.ps1` đã làm việc này (cùng với khớp nhãn món và bài học Báo sai, xem `python -m vian_studio.tools.import_vian_knowledge`); lệnh trên chỉ cần khi muốn chạy tay.
- `--dry-run` chỉ đếm. Clip chưa có trong app hoặc trùng tên với nhiều nguồn được liệt kê và bỏ qua.
