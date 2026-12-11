/** Chữ của khối "Gợi ý hiệu ứng 3D" (task J3-web). Mọi chữ hiển thị đều là tiếng Việt, đã qua lọc từ cấm (test U12). */

export const S3D_TITLE = "Gợi ý hiệu ứng 3D";
export const S3D_HELP_ARIA = "Giải thích gợi ý hiệu ứng 3D";
export const S3D_HELP =
  "AI xem video và chỉ ra tối đa 3 chỗ hợp dùng hiệu ứng 3D. Bấm Dùng sẽ tạo một bản mới có hiệu ứng, bản đã duyệt giữ nguyên. Hiệu ứng chạy ngay trên máy này nên không tốn lượt AI.";
export const S3D_LIST_ARIA = "Danh sách gợi ý hiệu ứng 3D";

export const S3D_ASK = "Xin gợi ý";
export const S3D_ASKING = "Đang hỏi AI…";
export const S3D_INTRO = "AI sẽ xem video này và chỉ ra chỗ hợp dùng hiệu ứng 3D.";
export const S3D_APPROVE = "Kịch bản này ổn — xem gợi ý 3D";
export const S3D_APPROVING = "Đang ghi nhận…";
export const S3D_APPROVE_NOTE = "Khi bạn thấy kịch bản ổn, bấm nút này để AI gợi ý chỗ dùng hiệu ứng 3D miễn phí.";
export const S3D_APPROVE_FAILED = "Chưa ghi nhận được. Hãy thử lại sau ít phút.";
export const S3D_FREE = "Miễn phí, chạy tại máy";
export const S3D_EMPTY = "AI không thấy chỗ nào hợp dùng hiệu ứng 3D cho video này.";

export const S3D_KIND_TRANSITION = "Chuyển cảnh 3D";
export const S3D_KIND_OVERLAY = "Hiệu ứng phủ lên cảnh";
export const s3dScene = (n: number) => `Cảnh ${n}`;

export const S3D_USE = "Dùng";
export const S3D_SKIP = "Bỏ qua";
export const S3D_USED = "Đã dùng";
/** Gợi ý đã Dùng: nút này gỡ hiệu ứng ra (máy chủ gỡ khi "bỏ qua" sau một lần Dùng). */
export const S3D_REMOVE = "Gỡ ra";
export const S3D_USED_TICK = "✓";
export const S3D_SKIPPED = "Đã bỏ qua";

export const S3D_COPY_MADE = "Đã tạo bản mới có hiệu ứng 3D, bản đã duyệt giữ nguyên.";
export const S3D_OPEN_COPY = "Mở bản mới";
export const S3D_SAME_VIDEO = "Đã thêm hiệu ứng 3D, cần dựng lại để xem.";
export const S3D_TAKEN_OFF = "Đã gỡ hiệu ứng 3D khỏi video, cần dựng lại để xem.";
export const S3D_TAKEN_OFF_COPY = "Đã gỡ hiệu ứng 3D khỏi bản mới, cần dựng lại bản đó để xem.";
export const S3D_OLD_BUILDS = "Bản dựng cũ đã chuyển sang chờ sửa.";
export const S3D_SKIP_NOTE = "Đã ghi lại lựa chọn Bỏ qua.";

export const S3D_ASK_FAILED = "Chưa hỏi được AI. Hãy thử lại sau ít phút.";
export const S3D_DECIDE_FAILED = "Chưa lưu được lựa chọn này. Hãy thử lại sau ít phút.";
