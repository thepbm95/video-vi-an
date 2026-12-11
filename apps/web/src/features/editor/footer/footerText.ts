/** Chữ của chân màn Biên tập (task U9): gửi gom góp ý, AI đang sửa, xem AI đã đổi gì. Nhãn theo thiết kế v3 (Main.dc.html). */

export const sendAllLabel = (total: number) => (total > 0 ? `Gửi AI sửa tất cả (${total})` : "Gửi AI sửa tất cả");
export const SENDING_LABEL = "Đang gửi…";
export const sentLabel = (count: number) => `Đã gửi ${count} góp ý`;
export const SEND_OFF_HINT = "Gửi gom chưa mở ở bản này.";
export const SEND_NOTHING_HINT = "Chưa có góp ý nào để gửi.";
/** Góp ý chờ chỉ là chuyển cảnh / hiệu ứng: chúng đã áp ngay lên kịch bản, nên không có gì để gửi AI. */
export const SEND_APPLIED_ONLY_TEXT = "Chuyển cảnh, hiệu ứng đã áp ngay, không cần gửi AI.";

export const SEND_HELP_ARIA = "Giải thích nút gửi";
export const SEND_HELP = "Góp ý được gom lại; bấm gửi một lần, AI sửa tất cả rồi báo bạn xem lại.";

export const WORKING_TEXT = "AI đang sửa theo góp ý của bạn — vẫn xem được các cảnh khác.";
export const DONE_TEXT = "AI đã sửa xong.";
export const OPEN_NEW_LABEL = "Mở bản mới";
export const DONE_NO_LINK_TEXT = "AI đã sửa xong. Mở Video của tôi để xem bản mới.";
export const OPEN_NEW_HREF = (timelineId: string) => `/edit?timeline=${encodeURIComponent(timelineId)}`;

export const JOB_FAILED_FALLBACK = "AI chưa sửa xong được. Bạn bấm gửi lại để thử lần nữa.";
export const POLL_FAILED_TEXT = "Chưa biết AI đã sửa xong chưa.";
export const CHECK_AGAIN_LABEL = "Kiểm tra lại";

export const REVISE_FAILED_FALLBACK = "Chưa gửi được góp ý. Hãy thử lại.";
export const REVISE_CONFLICT_FALLBACK = "AI đang sửa kịch bản này theo góp ý trước. Chờ AI sửa xong rồi gửi thêm.";
export const REVISE_INVALID_FALLBACK = "Góp ý chưa gửi được. Hãy kiểm tra lại các góp ý rồi gửi lại.";
export const REVISE_NO_QUOTA_TEXT = "Tài khoản AI chưa đủ lượt cho việc này. Hãy thử lại sau.";
export const REVISE_EMPTY_TEXT = "Chưa có góp ý nào để gửi. Hãy ghi ít nhất một ý.";

export const DIFF_BUTTON_LABEL = "Xem AI đã đổi gì";
export const DIFF_TITLE = "AI đã đổi gì";
export const DIFF_CLOSE_LABEL = "Đóng";
export const DIFF_LOADING_TEXT = "Đang xem AI đã đổi gì…";
export const DIFF_FAILED_FALLBACK = "Chưa xem được AI đã đổi gì. Hãy thử lại.";
export const DIFF_RETRY_LABEL = "Thử lại";
export const DIFF_NO_REVISION_TEXT = "Video này chưa được AI sửa lần nào nên chưa có gì để so.";
export const DIFF_PREVIOUS_MISSING_TEXT = "Bản trước đã bị xoá nên không so được.";
export const DIFF_UNCHANGED_TEXT = "AI chưa đổi gì so với bản trước.";
export const diffTotalText = (total: number) => `AI đã đổi ${total} chỗ so với bản trước.`;
export const DIFF_RELATION_TEXT = { revision: "Bản này là bản AI sửa theo góp ý.", redo: "Bản này là bản AI làm lại." } as const;
export const DIFF_UNSAFE_LINE = "Có một chỗ đã đổi.";

export const DIFF_GROUPS = {
  scenes: "Cảnh",
  texts: "Chữ",
  transitions: "Chuyển cảnh",
  effects: "Hiệu ứng",
  fields: "Khác",
} as const;

export const COMPARE_LABEL = "So trước / sau";
export const COMPARE_BEFORE = "Trước";
export const COMPARE_AFTER = "Sau";
export const COMPARE_BEFORE_MISSING = "Bản trước chưa có video để xem lại.";
export const COMPARE_AFTER_MISSING = "Video bản này chưa có để xem.";
export const COMPARE_BEFORE_ARIA = "Video bản trước";
export const COMPARE_AFTER_ARIA = "Video bản này";
