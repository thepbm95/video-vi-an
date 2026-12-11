# Tài liệu Bàn giao Giao diện Web (HANDOFF-WEB)

Giao diện Web Vị An AI Video Studio được xây dựng bằng Next.js (App Router, Static Export ra `apps/web/out`), React 19, TypeScript strict mode, Tailwind CSS và Lucide Icons.

---

## 1. Danh sách Trang & API Tương tác

| Đường dẫn (Route) | Tính năng chính | Các API Endpoint được gọi |
| :--- | :--- | :--- |
| `/` | Bảng điều khiển tổng quan (Dashboard) | `GET /api/session`<br>`GET /api/settings`<br>`GET /api/sources`<br>`GET /api/reviews?status=awaiting_human_review`<br>`GET /api/jobs` (cả `?kind=source_sync`) |
| `/sources` | Quản lý kho tư liệu thô của nhà hàng | `GET /api/sources`<br>`POST /api/sources/import`<br>`POST /api/sources/sync` |
| `/sources/[id]` | Chi tiết tư liệu & phân tích cảnh quay | `GET /api/sources/{id}`<br>`POST /api/sources/{id}/analyze` |
| `/sources/search` | Tìm kiếm ngữ nghĩa cảnh quay (Scene Search) | `GET /api/scenes/search` |
| `/ideas` | Kế hoạch ý tưởng kịch bản, Kokoro TTS & Claims | `GET /api/concepts`<br>`GET /api/voices/samples`<br>`GET /api/timelines`<br>`GET /api/timelines/{timeline_id}/claims`<br>`POST /api/timelines/{timeline_id}/claims/{index}/approve`<br>`POST /api/scripts/{script_id}/render` |
| `/reviews` | Hàng chờ duyệt video xuất bản | `GET /api/reviews` |
| `/reviews/[id]` | Chi tiết bản dựng, Storyboard, QC & duyệt xuất | `GET /api/reviews/{render_id}`<br>`POST /api/reviews/{render_id}/approve`<br>`POST /api/reviews/{render_id}/reject`<br>`POST /api/reviews/{render_id}/revise` |
| `/jobs` | Tiến trình tác vụ nền & nhật ký xử lý | `GET /api/jobs`<br>`GET /api/jobs/{job_id}/logs` |
| `/settings` | Bản quyền nhạc & Brand Diff | `GET /api/settings`<br>`GET /api/music`<br>`POST /api/music/{id}/approve`<br>`POST /api/music/{id}/retire`<br>`GET /api/brand/snapshots`<br>`GET /api/brand/snapshots/{id}`<br>`POST /api/brand/snapshots/{id}/approve`<br>`POST /api/brand/snapshots/{id}/reject` |

---

## 2. Các Luật Cứng & Cơ Chế Kiểm Soát trong Giao Diện

1. **Khóa nút Dựng Video khi còn Claim Món Ăn chưa kiểm chứng (`/ideas`)**:
   - `ConceptOut` kết nối với `TimelineSummary` qua `concept_id` và lấy danh sách `ClaimView` từ `GET /api/timelines/{timeline_id}/claims`.
   - Nếu có bất kỳ claim nào có `dish_name` hoặc `blocking=true` mà chưa được duyệt (`approved=false`), thẻ ý tưởng hiện huy hiệu đỏ **"Món chưa xác minh"** và vô hiệu hóa nút **"Dựng video"**.
   - Nhân viên nhấn **"Duyệt claim món"** (`POST /api/timelines/{id}/claims/{index}/approve`) để xác thực, sau đó nút "Dựng video" được mở khóa để gọi `POST /api/scripts/{script_id}/render`.

2. **Duyệt / Từ chối / Yêu cầu sửa Bản Dựng Video (`/reviews/[id]`)**:
   - Ba nút tác vụ ("Duyệt xuất video", "Từ chối bản dựng", "Yêu cầu sửa chữ & dựng lại") chỉ được phép thao tác khi bản dựng đang ở trạng thái `awaiting_human_review`. Ở mọi trạng thái khác, các nút đều bị vô hiệu hóa (`disabled`).
   - Thao tác Từ chối và Yêu cầu sửa bắt buộc phải nhập ghi chú rõ ràng (`notes_required`). Hook hoặc caption mới đề xuất được đính kèm vào phần ghi chú vì API không có endpoint sửa chữ trực tiếp.

3. **Kiểm duyệt Bản quyền Nhạc & Đổi Thực đơn (`/settings`)**:
   - Nút **"Kích hoạt"** nhạc chỉ khả dụng khi bản nhạc đã có ghi chú quyền tác quyền hợp pháp (`rights_note`), gọi `POST /api/music/{id}/approve`. Nút **"Ngừng dùng"** gọi `POST /api/music/{id}/retire`.
   - So sánh thực đơn (Brand Diff) tải chi tiết từ `GET /api/brand/snapshots/{id}` hiển thị danh sách món thêm (`diff.added`) và bớt (`diff.removed`), yêu cầu xác nhận 2 bước trước khi Duyệt / Từ chối.

---

## 3. Quy Trình Kiểm Thử & Biên Dịch (Verification)

Mọi lệnh chạy ở foreground, tuần tự:

```bash
# 1. Kiểm tra kiểu TypeScript (0 lỗi)
cd apps/web && npx tsc --noEmit

# 2. Chạy toàn bộ Unit / Component Tests (Vitest)
pnpm --dir apps/web test --run

# 3. Kiểm tra ESLint
pnpm --dir apps/web lint

# 4. Biên dịch tĩnh ứng dụng Next.js (ra thư mục apps/web/out)
pnpm --dir apps/web build

# 5. Kiểm thử luồng E2E duyệt video (Playwright)
pnpm --dir apps/web exec playwright test tests/e2e/review-flow.spec.ts
```
