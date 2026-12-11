/** Chữ của khung màn biên tập (nhãn lấy từ dieu-phoi/giai-doan-b/nhan-B.md mục I và thiết kế v3). */

import { EDITOR_STEPS, EDITOR_STEP_HINTS } from "@/lib/labels";

export type EditorMode = "simple" | "full";

export const EDITOR_MODE_ARIA = "Chế độ hiển thị";
export const EDITOR_MODE_OPTIONS: readonly { value: EditorMode; label: string }[] = [
  { value: "simple", label: "Đơn giản" },
  { value: "full", label: "Đầy đủ" },
];

export const EDITOR_BACK_ARIA = "Về Video của tôi";
export const EDITOR_BACK_HREF = "/videos";
export const EDITOR_BRAND = "Vị An Studio";
export const UNTITLED_VIDEO = "Video chưa đặt tên";

export const NO_VIDEO_TEXT = "Chưa chọn video để biên tập.";
export const NO_VIDEO_HINT = "Mở từ danh sách Video của tôi hoặc từ bước xem kịch bản.";
export const BACK_TO_CREATE_LABEL = "Về Tạo video";
export const LOADING_VIDEO_TEXT = "Đang mở video…";
export const LOAD_FAILED_TEXT = "Chưa mở được video này. Hãy tải lại trang hoặc chọn video khác.";

export const GUIDE_ARIA = "Các bước";
export const GUIDE_SHOW_ARIA = "Hiện hướng dẫn";
export const GUIDE_HIDE_ARIA = "Ẩn hướng dẫn";
export const GUIDE_HIDE_LABEL = "Ẩn hướng dẫn";
export const guideLabel = (step: number, total: number) => `Hướng dẫn · bước ${Math.min(step, total)}/${total}`;

export interface GuideStep {
  label: string;
  hint: string;
}

/** Ba bước ở thanh trên lấy từ một nguồn: EDITOR_STEPS / EDITOR_STEP_HINTS trong lib/labels.ts (H3). */
export const GUIDE_STEPS: readonly GuideStep[] = EDITOR_STEPS.map((label, index) => ({ label, hint: EDITOR_STEP_HINTS[index] }));

/** Thẻ "Hướng dẫn bước n/3" hiện một lần ở lần đầu vào màn biên tập (chữ Hydrogen viết, Opus duyệt). */
export const GUIDE_SEEN_KEY = "vian.editor.guide.seen";
/** Đọc cờ "đã xem" từ localStorage; trình duyệt chặn bộ nhớ thì coi như chưa xem (thẻ vẫn đóng được trong phiên). */
export function guideSeen(): boolean {
  try {
    return window.localStorage.getItem(GUIDE_SEEN_KEY) === "1";
  } catch {
    return false;
  }
}
/** Ghi cờ "đã xem"; không ghi được thì lần sau thẻ hiện lại, không sao. */
export function markGuideSeen(): void {
  try {
    window.localStorage.setItem(GUIDE_SEEN_KEY, "1");
  } catch {
    /* không ghi được thì lần sau thẻ hiện lại, không sao */
  }
}
export const GUIDE_CARD_ARIA = "Hướng dẫn lần đầu";
export const guideCardStep = (step: number, total: number) => `Bước ${step}/${total}`;
export const GUIDE_NEXT_LABEL = "Tiếp";
export const GUIDE_NEXT_ARIA = "Tiếp tục hướng dẫn";
export const GUIDE_DONE_LABEL = "Xong";
export const GUIDE_DONE_ARIA = "Xong hướng dẫn";
export const GUIDE_SKIP_LABEL = "Bỏ qua";
export const GUIDE_SKIP_ARIA = "Bỏ qua hướng dẫn";

export const BODY_ARIA = "Nội dung màn con";
export const LEFT_COLUMN_ARIA = "Cột trái";
export const STAGE_ARIA = "Khung xem video";
export const RIGHT_COLUMN_ARIA = "Cột phải";

export const COST_CONFIRM_TITLE = "Xác nhận tốn lượt";
export const COST_CONFIRM_QUESTION = "Việc này tốn lượt tạo cảnh AI, bạn đồng ý chứ?";
export const costConfirmYes = (cost: number) => `Đồng ý, dùng ${cost} lượt`;
export const COST_CONFIRM_NO = "Thôi";

export const PENDING_FOOTER_ARIA = "Góp ý đang chờ";
export const pendingFooterText = (total: number) => `${total} góp ý đang chờ`;

export const PLACEHOLDER_STAGE_TEXT = "Khung xem video sẽ hiện ở đây.";
export const PLACEHOLDER_LEFT_TITLE = "Kế hoạch hình ảnh";
export const PLACEHOLDER_RIGHT_TITLE = "Góp ý";
export const PLACEHOLDER_NOTE = "Phần này sẽ có ở bản sau.";
export const PLACEHOLDER_RIGHT_HELP = "Chỗ này sẽ gom mọi góp ý của bạn để gửi AI sửa một lượt.";
export const PLACEHOLDER_HELP_ARIA = "Giải thích phần góp ý";
