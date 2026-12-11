/** Chữ của màn Tạo video v3 (/tao). Nhãn lấy từ dieu-phoi/giai-doan-b/nhan-B.md mục G và thiết kế YTuong.dc.html. */

export const CREATE_BRAND = "Vị An Studio";
export const CREATE_NAV_ARIA = "Mục chính";
export const CREATE_NAV_ITEMS: readonly { href: string; label: string }[] = [
  { href: "/tao", label: "Tạo video" },
  { href: "/videos", label: "Video của tôi" },
  { href: "/sources", label: "Kho clip" },
  { href: "/settings", label: "Cài đặt" },
];

export const CREATE_TITLE = "Tạo video";
export const CREATE_HELP_ARIA = "Giải thích phần tạo video";
export const CREATE_HELP_TEXT =
  "Ghi vài câu ngắn về món hay chuyện quán bạn muốn quay. Bấm Viết luôn để AI dựng kịch bản, hoặc Xem ý tưởng trước để duyệt cảnh.";
export const CREATE_IDEAS_HELP_ARIA = "Giải thích phần ý tưởng";
export const CREATE_IDEAS_HELP_TEXT =
  "Để trống ô ý tưởng hoặc bấm Lên ý tưởng khác để AI tự nghĩ giúp. Chọn một ý tưởng ở dưới để xem từng cảnh.";

export const IDEA_LABEL = "Ý tưởng của bạn";
export const IDEA_HINT = "Ghi ngắn gọn điều bạn muốn kể trong video. Để trống thì AI tự nghĩ ý tưởng.";
export const IDEA_PLACEHOLDER = "Ví dụ: giới thiệu bún chả nóng hổi cho bữa trưa";

export const FORMAT_GROUP_ARIA = "Kiểu video";

export const WRITE_NOW_LABEL = "Viết luôn";
export const WRITE_NOW_NOTE = "AI tự chọn cảnh, viết lời và lên kịch bản.";
export const SEE_IDEAS_LABEL = "Xem ý tưởng trước";
export const SEE_IDEAS_NOTE = "Xem bảng phân cảnh trước rồi mới vào biên tập.";

export const ADVANCED_LABEL = "Nâng cao";
export const ADVANCED_HINT = "Chủ đề, số phương án và nguồn clip";
export const THEME_LEGEND = "Chủ đề";
export const DRAFTS_LABEL = "Số phương án";
export const DRAFTS_WITH_IDEA_NOTE = "Ý bạn gõ chỉ lập một phương án.";

export const PREFIX_EMPTY_TEXT = "Nhập phần đầu tên tệp của đợt clip.";
export const SEND_FAILED_TEXT = "Không gửi được yêu cầu lên ý tưởng. Thử lại sau.";

export const IDEAS_HEADING = "Ý tưởng";
export const MORE_IDEAS_LABEL = "Lên ý tưởng khác";
export const IDEAS_LOADING_TEXT = "Đang tải ý tưởng…";
export const IDEAS_LOAD_FAILED_TEXT = "Không tải được danh sách ý tưởng.";
export const IDEAS_EMPTY_TEXT = "Chưa có ý tưởng nào. Gõ ý tưởng hoặc bấm Xem ý tưởng trước để AI nghĩ giúp.";
export const IDEAS_LIST_ARIA = "Danh sách ý tưởng";
export const IDEA_NO_BOARD_TEXT = "Chưa có bảng phân cảnh";
export const ideaMeta = (shots: number, seconds: number) => `${shots} cảnh · ${Math.round(seconds)} giây`;
export const IDEA_SCRIPTED_CHIP = "Đã có kịch bản";
export const IDEA_SCRIPTING_CHIP = "Đang viết kịch bản";
export const IDEA_COVERAGE_OK_CHIP = "Đủ cảnh";
export const ideaMissingChip = (missing: number) => `Thiếu ${missing} cảnh`;
export const IDEA_MISSING_UNKNOWN_CHIP = "Thiếu cảnh";
export const IDEA_BUSY_NOTE = "AI đang chỉnh";
export const IDEA_PICTURE_ALT = "Ảnh bìa của ý tưởng";

export const WRITING_TITLE = "AI đang viết kịch bản…";
export const WRITING_NOTE =
  "Xong sẽ mở màn Biên tập video để bạn duyệt từng cảnh. Bạn có thể làm việc khác trong lúc chờ.";
export const IDEAS_WAIT_TITLE = "AI đang lên ý tưởng…";
export const IDEAS_WAIT_NOTE = "Trang tự cập nhật, bạn không cần bấm gì.";
export const REVISE_WAIT_TITLE = "AI đang chỉnh ý tưởng…";
export const REVISE_WAIT_NOTE = "Xong sẽ mở lại bảng phân cảnh đã chỉnh. Trang tự cập nhật, bạn không cần bấm gì.";
export const REVISE_IDEA_WAIT_TITLE = "AI đang chỉnh lại ý tưởng…";
export const REVISE_IDEA_WAIT_NOTE =
  "AI giữ nguyên ý tưởng này và chỉ sửa theo góp ý của bạn. Xong sẽ mở lại ý tưởng đã chỉnh. Trang tự cập nhật, bạn không cần bấm gì.";
export const IDEA_REVISED_TEXT = "AI đã chỉnh lại ý tưởng theo góp ý của bạn.";
export const IDEA_REVISED_BOARD_TEXT = "AI đã chỉnh lại ý tưởng theo góp ý của bạn và lập bảng phân cảnh để bạn duyệt.";
export const IDEA_REVISED_MISSING_TEXT =
  "AI đã chỉnh lại ý tưởng theo góp ý của bạn. Kho clip còn thiếu một số cảnh: chọn một cách bổ sung ở bên dưới.";
export const BOARD_WAIT_TITLE = "AI đang lập bảng phân cảnh…";
export const WRITE_DONE_TITLE = "AI đã viết xong kịch bản.";
export const OPEN_EDITOR_LABEL = "Mở màn biên tập";
export const OPEN_EDITOR_WAIT_LABEL = "Chờ AI viết xong";
export const STOP_WAIT_LABEL = "Thôi, xem ý tưởng trước";
export const STOP_WAIT_NOTE = "Việc AI đang làm vẫn chạy tiếp; xem tiến độ ở mục Tiến độ tác vụ.";
export const WRITE_NO_SCRIPT_TEXT =
  "Chưa viết được kịch bản ngay: ý tưởng cần bạn duyệt bảng phân cảnh trước. Mời bạn xem bên dưới.";
export const JOB_FAILED_TEXT = "AI chưa làm xong việc này. Bấm “Thử lại”.";
export const RETRY_LABEL = "Thử lại";
export const RETRY_FAILED_TEXT = "Chưa thử lại được. Thử lại sau ít phút.";
export const POLL_FAILED_TEXT = "Mất kết nối khi hỏi tiến độ.";
export const POLL_AGAIN_LABEL = "Hỏi lại";
export const WRITE_STOPPED_BY_COVERAGE_TEXT =
  "Kho clip chưa đủ cảnh cho ý tưởng này nên chưa viết kịch bản. Chọn một cách bổ sung cảnh ở bên dưới.";
export const JOB_DONE_TEXT = "AI đã làm xong. Đang mở ý tưởng…";
export const JOB_NO_IDEA_TEXT = "Lượt này chưa có ý tưởng mới.";
export const waitedFor = (text: string) => `Đã chờ ${text}. `;

export const EMPTY_DETAIL_TITLE = "Chọn một ý tưởng";
export const EMPTY_DETAIL_TEXT =
  "Bấm một ý tưởng ở bên trái để xem từng cảnh, hoặc gõ ý tưởng của bạn rồi bấm Xem ý tưởng trước.";

export const GUIDE_CREATE_STEPS: readonly { label: string; hint: string }[] = [
  { label: "Mô tả video", hint: "Gõ vài chữ về video bạn muốn." },
  { label: "Duyệt cảnh của ý tưởng", hint: "Xem từng cảnh, bấm Hợp hoặc Đổi, góp ý nếu cần." },
  { label: "Chuyển sang biên tập", hint: "Bấm OK, chuyển sang biên tập khi đã ưng." },
];
