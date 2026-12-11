/** Chữ của popover chuyển cảnh (nhãn từng chuyển cảnh: lib/labels.ts, nhan-B.md mục C). */

export const popoverTitle = (from: number): string => `Chuyển từ cảnh ${from} sang cảnh ${from + 1}`;
export const currentLine = (name: string): string => `Đang dùng: ${name}`;
export const CLOSE_ARIA = "Đóng";
export const CANCEL_LABEL = "Huỷ";
export const APPLY_LABEL = "Áp dụng";
export const APPLYING_LABEL = "Đang áp dụng…";
export const OPTIONS_ARIA = "Các kiểu chuyển cảnh";
export const LIGHT_GROUP_TITLE = "Chuyển cảnh nhẹ";
export const strongGroupTitle = (max: number): string => (max > 0 ? `Chuyển cảnh mạnh (tối đa ${max})` : "Chuyển cảnh mạnh");

export const strongCounter = (used: number, max: number): string => `Chuyển cảnh mạnh: ${used}/${max}`;
export const REPLACES_HINT = " (đổi cái này sẽ thay cái khác)";

/** Cảnh báo hoán đổi: áp mục đang chọn sẽ hạ các chuyển cảnh mạnh khác xuống nhẹ. */
export function swapWarning(softened: readonly { scene: number; name: string }[], lowerName: string): string {
  const parts = softened.map((item) => `“${item.name}” ở cảnh ${item.scene}→${item.scene + 1}`);
  return `Sẽ đổi ${parts.join(" và ")} thành ${lowerName}.`;
}

export const PREVIEW_NOTE = "Hình xem trước chỉ gần đúng; video thật có thể khác một chút.";
export const LOADING_TEXT = "Đang tải các kiểu chuyển cảnh…";
export const LOAD_FAILED_TEXT = "Chưa tải được các kiểu chuyển cảnh. Bấm thử lại.";
export const NO_FORMAT_TEXT = "Video này chưa có danh sách kiểu chuyển cảnh để chọn.";
export const RETRY_LABEL = "Thử lại";
export const APPLY_FAILED_TEXT = "Chưa đổi được chuyển cảnh. Bấm thử lại.";
export const UNDO_FAILED_TEXT = "Chưa hoàn tác được. Bấm thử lại.";

export const changedNotice = (from: number, before: string, after: string): string =>
  `Đã đổi chuyển cảnh từ cảnh ${from} sang cảnh ${from + 1}: ${before} → ${after}.`;
export const UNDO_LABEL = "Hoàn tác";
export const UNDOING_LABEL = "Đang hoàn tác…";
export const UNDONE_NOTICE = "Đã trả lại chuyển cảnh cũ.";
export const NOTICE_ARIA = "Thay đổi chuyển cảnh";
export const NOTICE_DISMISS_ARIA = "Ẩn thông báo";
