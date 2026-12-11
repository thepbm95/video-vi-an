# Tài liệu chuyển giao kỹ thuật Vị An AI Video Studio (Handoff Guide)

Tài liệu kỹ thuật tổng hợp cấu trúc kiến trúc, bản đồ module, cây quyết định nghiệp vụ và danh mục cấu hình môi trường cho đội ngũ phát triển tiếp nhận hệ thống Vị An AI Video Studio.

---

## 1. Bản đồ Module & Kiến trúc Hệ thống

Mã nguồn backend nằm tại `apps/api/src/vian_studio/`, chia thành các phân hệ nghiệp vụ rõ ràng:

```text
vian_studio/
├── api/             # FastAPI endpoints, Session auth, CSRF, Security middleware
├── brand/           # Thu thập & đối soát menu, so khớp bằng chứng thực đơn (evidence)
├── domain/          # Enums (JobKind, RenderStatus, EvidenceStatus...), Data types, Errors
├── intelligence/    # Trí tuệ cục bộ: Whisper STT, EasyOCR, OpenCLIP, Vector index (NumPy)
├── jobs/            # JobRunner, cơ chế hàng đợi xử lý nền qua bảng DB `jobs`
├── media/           # PySceneDetect phân tách cảnh, FFmpeg trích xuất keyframe, yt-dlp
├── planning/        # Lập kịch bản qua Claude Code CLI (`claude -p`), tạo timeline, trích xuất claims
├── qc/              # Kiểm định kỹ thuật (Audio loudness/silence, black frames) & Biên tập (Claude)
├── rendering/       # FFmpeg video generator, transition hòa tan, chèn chữ tiếng Việt, hoà âm
├── repositories/    # Lớp trừu tượng truy cập CSDL SQLAlchemy 2.0 (Sources, Snapshots, Timelines...)
├── reviews/         # Quy trình nhân viên phê duyệt (Audit log, Lineage tracking, Export)
├── sources/         # Quản lý kho tư liệu thô, ingest video từ kênh chính thức
└── speech/          # Dịch vụ giọng đọc: manual (tự tải file), gemini (AI Studio)
```

### Luồng xử lý dữ liệu chính (Core Pipeline)
1. **Ingest & Phân tích**: `sources` nhập video -> `media` cắt cảnh qua PySceneDetect -> `intelligence` chạy Whisper bóc giọng nói, OCR đọc chữ trên đĩa, OpenCLIP tạo vector nhúng cảnh quay.
2. **Bảo chứng Thực đơn**: `brand` đồng bộ thực đơn từ web chính thức -> lưu snapshot -> nhân viên duyệt món -> tạo danh bạ món `verified`.
3. **Lập Kịch bản Grounded**: `planning` gọi Claude Code CLI (`claude -p`) -> đối chiếu kho cảnh có sẵn và menu `verified` -> tạo timeline JSON và trích xuất các claims (món ăn, hương vị, nguyên liệu).
4. **Thuyết minh & Dựng hình**: `speech` chuẩn bị audio -> `rendering` gọi FFmpeg dựng bản preview và bản review 1080x1920 (9:16).
5. **Kiểm định QC**: `qc` phân tích âm lượng, khung hình đen, Claude thẩm định biên tập kịch bản.
6. **Nhân viên Phê duyệt**: `reviews` hiển thị storyboard và lineage cho nhân viên trên giao diện web. Nhân viên có thể yêu cầu sửa chữ (revise), từ chối (reject) hoặc duyệt (approve) để chuyển video sang thư mục `data/exports/`.

---

## 2. Cây quyết định nghiệp vụ (Decision Trees)

### 2.1. Điều kiện cho phép Dựng video (Render Script Gating)
```text
Yêu cầu POST /api/scripts/{id}/render
  │
  ├── Có claim món ăn nào chưa được xác thực không?
  │     ├── Có và chưa có nhân viên duyệt bảo lãnh -> TỪ CHỐI (409 Conflict: claims_need_review)
  │     └── Không (tất cả món ăn đều là verified hoặc đã được duyệt) -> Tiếp tục
  │
  ├── Bản thảo (concept) có gắn cờ concept_human_review không?
  │     ├── Có và chưa được duyệt -> TỪ CHỐI (409 Conflict: concept_awaits_review)
  │     └── Đã được nhân viên duyệt -> Tiếp tục
  │
  └── Bản thảo đã có render nào đang chạy hoặc đã duyệt chưa?
        ├── Có -> TỪ CHỐI (409 Conflict: render_already_decided_or_active)
        └── Không -> CHẤP NHẬN: Đưa tác vụ render_preview vào hàng đợi jobs
```

### 2.2. Điều kiện kích hoạt Nhạc nền bản quyền (Music Approval Gating)
```text
Yêu cầu POST /api/music/{id}/approve
  │
  ├── Ghi chú quyền sở hữu / cấp phép (rights_note) có rỗng không?
  │     ├── Có (hoặc chỉ chứa khoảng trắng) -> TỪ CHỐI (422 Unprocessable Entity)
  │     └── Có ghi chú hợp lệ -> KÍCH HOẠT: status = 'active'
```

### 2.3. Quy trình Quyết định Duyệt video của Nhân viên (Review Flow)
```text
Nhân viên xem xét bản dựng (status = 'awaiting_human_review')
  │
  ├── Chọn DUYỆT (Approve):
  │     ├── Lưu quyết định và audit log kèm ghi chú người duyệt.
  │     ├── Đưa tác vụ `export` vào hàng đợi để xuất video thành phẩm.
  │     └── Trạng thái chuyển thành `approved`, bản dựng rời hàng chờ duyệt.
  │
  ├── Chọn TỪ CHỐI (Reject):
  │     ├── BẮT BUỘC nhập lý do từ chối (nếu rỗng -> chặn tại UI và backend trả lỗi 422).
  │     └── Trạng thái chuyển thành `rejected`.
  │
  └── Chọn YÊU CẦU SỬA (Revise):
        ├── BẮT BUỘC nhập ghi chú yêu cầu sửa rõ ràng (notes).
        ├── Nội dung Hook/Caption mới được đính kèm vào ghi chú cho Claude.
        └── Trạng thái chuyển thành `revision_requested`, hàng đợi kích hoạt tạo bản dựng mới.
```

---

## 3. Danh mục biến môi trường (`VIAN_*`)

Tất cả cấu hình được nạp từ file `.env` hoặc biến môi trường hệ điều hành:

| Tên biến | Kiểu | Mặc định | Ý nghĩa & Ràng buộc |
| :--- | :--- | :--- | :--- |
| `VIAN_DATA_ROOT` | Path | `./data` | Thư mục gốc chứa CSDL, video nguồn, bản dựng và cache |
| `VIAN_DATABASE_URL` | String | `sqlite:///./data/vian.db` | Chuỗi kết nối SQLite cơ sở dữ liệu chính |
| `VIAN_HOST` | String | `127.0.0.1` | Địa chỉ lắng nghe của API server; phải là loopback, nếu không ứng dụng từ chối khởi động |
| `VIAN_PORT` | Int | `8000` | Cổng dịch vụ web và API |
| `VIAN_COOKIE_SECURE` | String | `auto` | Cờ Secure của cookie: `auto` (chỉ bật khi HTTPS), `always` hoặc `never` |
| `VIAN_CORS_ALLOWED_ORIGINS`| JSON List| `[]` | Danh sách origin cho phép gọi API kèm credentials (ví dụ: `["http://localhost:3000"]`) |
| `VIAN_TIKTOK_CHANNEL_URL` | String | `https://www.tiktok.com/@nhahangvian` | Kênh TikTok chính thức được phép quét dữ liệu |
| `VIAN_OFFICIAL_MENU_DOMAINS`| JSON List| `["nhahangvian.com"]` | Tên miền trang web thực đơn chính thức được phép thu thập |
| `VIAN_CLAUDE_CLI_PATH` | Path | *(Trống - tìm qua PATH)* | Đường dẫn tới file thực thi `claude.exe` |
| `VIAN_CLAUDE_MODEL` | String | *(Trống - mặc định của CLI)* | Model Claude dùng lập kịch bản (ví dụ: `sonnet` hoặc `opus`) |
| `VIAN_CLAUDE_TIMEOUT_S` | Int | `300` | Thời gian chờ tối đa khi gọi Claude (giây) |
| `VIAN_TTS_PROVIDER` | Enum | `manual` | Nhà cung cấp giọng đọc: `manual`, `gemini` hoặc `none` |
| `VIAN_GEMINI_API_KEY` | String | *(Trống)* | API Key Google AI Studio nếu chọn provider `gemini` |
| `VIAN_TRANSCRIBER_PROVIDER`| Enum | `faster_whisper` | Bộ bóc băng âm thanh: `faster_whisper` hoặc `none` |
| `VIAN_OCR_PROVIDER` | Enum | `easyocr` | Bộ nhận diện chữ: `easyocr` hoặc `none` |
| `VIAN_EMBEDDER_PROVIDER` | Enum | `open_clip` | Bộ nhúng cảnh quay: `open_clip` hoặc `none` |
| `VIAN_RENDER_FPS` | Int | `30` | Tốc độ khung hình video xuất ra |
| `VIAN_RENDER_SOURCE_AUDIO` | Enum | `keep` | Chính sách âm thanh gốc: `keep` (giữ âm thanh cảnh) hoặc `mute` (tắt tiếng gốc) |
| `VIAN_RENDER_ALLOW_SILENT` | Bool | `false` | Cho phép xuất video không có âm thanh (mặc định fail QC) |
| `VIAN_BACKUP_ROOT` | Path | `<data_root>/backups` | Thư mục lưu trữ các bản sao lưu SQLite (biến dành riêng cho script `scripts/backup.ps1`, không nằm trong `config.py`) |

---

## 4. Các điểm mở rộng an toàn (Safe Extension Points)

Khi cần phát triển tiếp hệ thống trong tương lai, đội ngũ kỹ thuật nên mở rộng tại các điểm sau mà không làm vỡ kiến trúc:

1. **Thêm kênh thu thập video mới (ngoài TikTok)**:
   - Hiện tại hệ thống dùng `yt-dlp` trong `sources/` với liên kết kênh cố định. Để hỗ trợ thêm YouTube Shorts hoặc Facebook Reels của Vị An, thêm cấu hình domain trong `Settings` và mở rộng `SourceIngestService`.
2. **Thay đổi mô hình nhận diện giọng nói hoặc thị giác máy tính**:
   - Các adapter ML trong `vian_studio/intelligence/` được import lười (lazy-loading) thông qua factory function. Khi máy chủ có GPU mạnh hơn (RTX 3060/4070 trở lên), có thể nâng `VIAN_WHISPER_MODEL=large-v3` hoặc chuyển `VIAN_WHISPER_DEVICE=cuda` mà không cần sửa code.
3. **Mở rộng nhà cung cấp giọng đọc AI (TTS)**:
   - Để tích hợp thêm các dịch vụ TTS tiếng Việt thương mại (FPT AI, Viettel AI, ElevenLabs...), triển khai lớp kế thừa từ `BaseTtsService` trong `vian_studio/speech/` và đăng ký provider trong `Settings`.

## Kiểu video (phần 2)

- Danh mục duy nhất: `apps/api/src/vian_studio/planning/formats.py` (`FORMATS`). Mỗi kiểu khai báo trụ cột, chuỗi beat (`Step`), số clip theo vai, độ dài shot, tổng thời lượng, chuyển cảnh, vị trí chữ và luật riêng (top3: 3 món có bằng chứng; slow_closeup: ít chữ; guest_pov: không trích lời khách).
- Kiểu của bản nháp lưu ở `timelines.validation_report["format"]` và `concepts.data["format"]` (không có cột mới). Bản nháp cũ không có kiểu được đọc là `story`/`space` theo trụ cột.
- Thêm một kiểu: thêm `VideoFormat` vào `FORMATS` và `PILLAR_FORMATS`, thêm khoá vào `FormatKey`, thêm kế hoạch mẫu vào `tests/helpers/planning.py::FORMAT_PLANS`, thêm tên/mô tả vào `apps/web/src/lib/labels.ts` (pytest `test_format_labels_match_web.py` kiểm), rồi sinh lại `openapi.json` + `generated.ts`.
- Nguồn clip: job `concept_generate` nhận `source_scope` (`all`/`new`/`mixed`/`pick`); "đã xử lý xong" = `indexed`/`eligible` và có cảnh.
