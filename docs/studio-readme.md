# Vị An AI Video Studio

Hệ thống AI Video Studio tự động hóa quy trình sản xuất video ngắn (TikTok, Reels, Shorts) cục bộ cho Nhà hàng Vị An (Hà Nội). Hệ thống vận hành độc lập trên máy trạm Windows, tôn trọng bản quyền âm nhạc, kiểm chứng thực đơn thương hiệu và đảm bảo nhân viên nhà hàng trực tiếp kiểm soát, duyệt bản dựng trước khi xuất bản.

---

## 1. Điều kiện cần (Prerequisites)

Để vận hành hệ thống trơn tru trên Windows, môi trường cần chuẩn bị:

1. **Hệ điều hành & Shell**:
   - Windows 10 hoặc Windows 11 (64-bit).
   - Windows PowerShell 5.1 (tích hợp sẵn trong Windows, không yêu cầu cài thêm `pwsh`).
2. **Công cụ lập trình & Runtime**:
   - **Python**: Phiên bản 3.12 (`>=3.12,<3.13`).
   - **uv**: Trình quản lý gói & môi trường Python siêu tốc ([Tải uv](https://docs.astral.sh/uv/getting-started/installation/)).
   - **Node.js**: Phiên bản LTS (v20.x hoặc v22.x).
   - **pnpm**: Trình quản lý gói frontend (`npm install -g pnpm`).
3. **Công cụ xử lý đa phương tiện**:
   - **FFmpeg & FFprobe**: Đã cài đặt và có trong biến môi trường `PATH` hệ thống (kiểm tra bằng `ffmpeg -version`).
4. **Claude Code CLI**:
   - Cài đặt `claude` CLI và đăng nhập tài khoản trả phí (gói Claude Max / Pro) bằng lệnh `claude` rồi `/login`.
   - **Lưu ý quan trọng**: Hệ thống gọi Claude qua chế độ headless `claude -p` dùng subscription auth đã đăng nhập sẵn trên máy, **KHÔNG sử dụng ANTHROPIC_API_KEY**.

---

## 2. Khởi động nhanh (Quick Start)

### Bước 1: Thiết lập cấu hình môi trường
Sao chép file mẫu `.env.example` thành `.env`:
```powershell
Copy-Item .env.example .env
```
Mở file `.env` và kiểm tra các thông số. Studio chỉ phục vụ trình duyệt trên chính máy này, nên không cần mã PIN hay mã bí mật nào; giữ `VIAN_HOST=127.0.0.1`.

Video xuất ra không có nhạc; nhân viên thêm nhạc trend ngay trong app TikTok/Reels khi đăng. Để bật, đặt `VIAN_RENDER_SOURCE_AUDIO=mute` và `VIAN_RENDER_ALLOW_SILENT=true` trong `.env` (xem `docs/operations.md`, mục 2.4b).

### Bước 2: Xây dựng hệ thống (Build)
Chạy script tự động cài đặt thư viện Python, cập nhật cơ sở dữ liệu và build giao diện web Next.js:
```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
```
*(Có thể thêm tham số `-DryRun` để xem trước các lệnh mà không thực thi).*

#### Phân tích clip cần gói ML (Tuỳ chọn nhưng khuyến nghị)
Mặc định `build.ps1` chỉ cài các gói tiêu chuẩn cơ bản. Để kích hoạt tính năng phân tích video nguồn (nhận diện giọng nói bóc băng phụ đề, nhận diện chữ trên màn hình OCR, trích xuất đặc trưng vector để tìm kiếm cảnh), cần cài thêm gói ML (`[project.optional-dependencies] ml` trong `pyproject.toml`):
```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1 -WithMl
```
*(Hoặc chạy lệnh thủ công: `uv sync --extra ml`).*
- **Các gói ML bao gồm**: `torch>=2.4`, `faster-whisper>=1.1`, `easyocr>=1.7.2`, `open_clip_torch>=2.29`, `av<16`.
- **Dung lượng**: Khoảng vài GB (bao gồm PyTorch và các thư viện xử lý tensor).
- **Mạng Internet lần đầu**: Khi phân tích video đầu tiên, các mô hình (`faster-whisper` bản `medium`, `open_clip` model `xlm-roberta-base-ViT-B-32`, model ngôn ngữ tiếng Việt/tiếng Anh của `easyocr`) sẽ tự động tải trọng số từ mạng Internet và lưu vào bộ nhớ đệm cục bộ.
- **Phần cứng suy luận (CPU / GPU)**: Mặc định cấu hình `whisper_device`, `ocr_device`, `embedder_device` đều đặt là `"auto"`, hệ thống tự phát hiện và sử dụng GPU CUDA nếu máy có card đồ họa NVIDIA tương thích, hoặc tự chuyển về chạy trên CPU nếu không có GPU.

### Bước 3: Khởi động dịch vụ

Chỉ trình duyệt trên chính máy tính này truy cập được (`127.0.0.1:8000`); điện thoại hay máy khác trong mạng bị từ chối:
```powershell
powershell -ExecutionPolicy Bypass -File scripts\start-local.ps1
```
Mở `http://127.0.0.1:8000` và nhập tên hiển thị (không có mã PIN). Không đặt proxy hay tunnel trước ứng dụng (xem `docs/operations.md`, mục 1).

Nhấn `Ctrl+C` tại terminal để dừng an toàn cả API server và background worker.

### Bước 4: Nhập thực đơn lần đầu (BẮT BUỘC)
Khi chưa có thực đơn đã duyệt, hệ thống **từ chối** tạo nội dung, dựng video và tạo giọng đọc (để không bao giờ in sai tên món). Nhập file thực đơn do chủ nhà hàng cung cấp (`vian-menu.json`); lệnh này nhập và duyệt luôn:
```powershell
uv run python -m vian_studio.brand.import_menu --file "<đường dẫn>\vian-menu.json" --reviewer "<tên người duyệt>"
```
Hoặc gửi nội dung file bằng `POST /api/brand/menu` khi đã đăng nhập. Hệ thống không tự tải thực đơn từ trang web; thực đơn chỉ đến từ file này (hoặc nút nhập tệp trong Cài đặt > Menu món). Chi tiết và xử lý lỗi: `docs/operations.md`, mục "Nhập thực đơn lần đầu".

---

## 3. Cấu trúc mã nguồn

- `apps/api/`: Backend FastAPI, SQLAlchemy 2.0, Alembic migrations, background worker và AI engines.
- `apps/web/`: Giao diện nhân viên Next.js App Router (Tailwind CSS, TypeScript strict), xuất tĩnh thành thư mục `out/`.
- `scripts/`:
  - `build.ps1`: Tự động sync dependencies, migrate DB và build frontend.
  - `start-local.ps1`: Khởi động API và worker, chỉ nghe trên `127.0.0.1`.
  - `backup.ps1`: Sao lưu online cơ sở dữ liệu SQLite an toàn.
- `docs/`:
  - `operations.md`: Hướng dẫn vận hành, bảo trì, xử lý sự cố.
  - `handoff.md`: Tài liệu kỹ thuật, sơ đồ module và điểm mở rộng an toàn.

---

## 4. Lệnh bảo trì (`quet-lai-kho`)

Quét lại OCR dày (nhiều khung/cảnh từ file gốc/proxy, ngưỡng 0.2) và dò vùng (`regions`) cho toàn bộ kho cảnh đang có; dừng giữa chừng và chạy tiếp được:

```powershell
uv run python -m vian_studio.intelligence.rescan_library --dry-run
uv run python -m vian_studio.intelligence.rescan_library
```

Tuỳ chọn chính: `--only ocr|regions`, `--source <id>`, `--limit N`, `--ocr-min-confidence 0.2`, `--no-only-missing`. Tiến trình ghi ra stdout và `<data_root>/logs/`.
