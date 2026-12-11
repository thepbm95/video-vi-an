/** Chữ của màn duyệt bảng phân cảnh và khối kiểm kho cảnh (nhãn: nhan-B.md mục F, G; thiết kế YTuong.dc.html và kiem-kho/index.html). */

export const BOARD_LOADING_TEXT = "Đang mở bảng phân cảnh…";
export const BOARD_LOAD_FAILED_TEXT = "Chưa mở được bảng phân cảnh. Thử lại sau ít phút.";
export const BOARD_RELOAD_LABEL = "Tải lại";

export const BOARD_HELP_ARIA = "Giải thích phần duyệt cảnh";
export const BOARD_HELP_TEXT =
  "Xem trước các cảnh theo thứ tự, bấm Hợp hoặc Đổi rồi ghi góp ý. Nếu thiếu cảnh, chọn cách bù ở trên rồi mới sang biên tập.";
export const BOARD_ABOUT_LABEL = "Tóm tắt ý tưởng";
export const UNTITLED_IDEA = "Ý tưởng chưa đặt tên";
export const COVER_ALT = "Ảnh bìa của ý tưởng";

export const CHIP_DURATION = "Thời lượng";
export const CHIP_FORMAT = "Kiểu";
export const CHIP_FONT = "Bộ chữ";
export const CHIP_SHOTS = "Số cảnh";
export const CHIP_STRONG = "Chuyển cảnh mạnh";
export const secondsText = (seconds: number) => `${seconds} giây`;

export const ROW_WHAT = "Nội dung cảnh";
export const ROW_TEXT = "Chữ trên hình";
export const ROW_EFFECT = "Hiệu ứng";
export const ROW_TRANSITION = "Chuyển sang cảnh sau";
export const NO_TEXT = "Không có chữ";
export const NO_EFFECT = "Không có";
export const END_OF_VIDEO = "Hết video";
export const TRANSITION_DEFAULT = "Theo mặc định";
export const VERDICT_KEEP = "Hợp";
export const VERDICT_CHANGE = "Đổi";
export const shotNoteLabel = (n: number) => `Góp ý cho cảnh ${n}`;
export const SHOT_NOTE_PLACEHOLDER = "Góp ý cho cảnh này (không bắt buộc)";
export const shotListAria = "Các cảnh của ý tưởng";

export const countsText = (keep: number, change: number, left: number) => ({
  keep: `${keep} hợp`,
  change: `${change} cần đổi`,
  left: `${left} chưa xem`,
});
export const haveCountText = (n: number) => `${n} cảnh đã có`;
export const missingCountText = (n: number) => `${n} cảnh thiếu`;
export const WHOLE_NOTE_LABEL = "Góp ý cả ý tưởng";
export const WHOLE_NOTE_PLACEHOLDER = "Góp ý chung cho cả ý tưởng…";
export const SEND_AI_LABEL = "Gửi AI chỉnh ý tưởng";
export const SENDING_LABEL = "Đang gửi…";
export const APPROVE_LABEL = "OK, chuyển sang biên tập";
export const APPROVE_LOCKED_LABEL = "Chưa thể chuyển sang biên tập";
export const OPEN_EDITOR_LABEL = "Mở màn biên tập";
export const SEND_NEEDS_NOTE_TEXT = "Đánh dấu Đổi ở một cảnh hoặc viết góp ý rồi mới gửi được.";
export const SEND_NO_BOARD_NOTE = "Chưa có bảng phân cảnh: AI sẽ chỉnh chính ý tưởng này theo góp ý của bạn, không tạo ý tưởng mới.";
export const SAVE_FAILED_TEXT = "Chưa lưu được bản duyệt. Thử lại sau ít phút.";
export const SEND_FAILED_TEXT = "Chưa gửi được cho AI. Thử lại sau ít phút.";
export const APPROVE_FAILED_TEXT = "Chưa chuyển sang biên tập được. Thử lại sau ít phút.";
export const REVISE_REASON_LOCKED = "Còn cảnh đang đánh dấu Đổi: gửi AI chỉnh lại, hoặc đổi dấu thành Hợp, rồi mới chuyển sang biên tập.";
export const APPROVE_NO_BOARD_TEXT = "Chưa có bảng phân cảnh để duyệt.";
export const approveMissingText = (n: number) =>
  `Còn thiếu ${n} cảnh: bổ sung cảnh rồi kiểm kho lại, hoặc sửa ý tưởng, mới chuyển sang biên tập được.`;
export const APPROVE_BUSY_TEXT = "AI đang làm việc với ý tưởng này: chờ xong rồi hãy tiếp tục.";

// --- Chưa có bảng phân cảnh
export const NO_BOARD_TITLE = "Ý tưởng này chưa có bảng phân cảnh";
export const NO_BOARD_TEXT = "Bảng phân cảnh cho biết từng cảnh sẽ dùng trước khi AI viết kịch bản.";
export const MAKE_BOARD_LABEL = "Lập bảng phân cảnh";
export const MAKE_BOARD_FAILED_TEXT = "Chưa lập được bảng phân cảnh. Thử lại sau ít phút.";
export const BOARD_NOT_OPEN_TEXT = "Ý tưởng này không còn ở bước duyệt cảnh.";

// --- Khối kiểm kho cảnh
export const COVERAGE_OK_TITLE = (n: number) => `Đủ cảnh, kho có đủ ${n} cảnh cho ý tưởng này`;
export const COVERAGE_OK_NOTE = "Muốn đổi cảnh thì bấm Đổi ở hàng cảnh đó.";
/** Kiểm kho của ý báo đủ nhưng bảng phân cảnh còn cảnh "pending" (chưa có clip): không được hiện xanh (K4-animcover). */
export const PENDING_TITLE = (n: number) => `Còn ${n} cảnh chưa có clip`;
export const PENDING_NOTE = "Bảng phân cảnh còn cảnh chưa có clip trong kho nên chưa duyệt được. Chọn một cách bổ sung:";
export const PENDING_ANIMATED_HINT = "Dùng cảnh hoạt hoạ (miễn phí): bấm nút cùng tên ở từng cảnh thiếu bên dưới.";
export const PENDING_EDIT_BUTTON = "Sửa ý tưởng";
export const PENDING_UPLOAD_NOTE = "Quay hoặc tải thêm clip, rồi bấm Kiểm kho lại.";
export const COVERAGE_MISSING_TITLE = (n: number) => `Thiếu ${n} cảnh, chưa thể viết kịch bản`;
export const COVERAGE_MISSING_NOTE =
  "Kho clip chưa có đủ cảnh cho ý tưởng này. Vị An không tự bịa cảnh để lấp chỗ trống, bạn chọn một cách bổ sung bên dưới.";
export const coverageShotLabel = (n: number) => `Cảnh ${n}`;
export const MISSING_LIST_ARIA = "Các cảnh còn thiếu";
export const OFFERS_ARIA = "Cách bổ sung cảnh thiếu";
export const OFFER_FREE_PILL = "Miễn phí";
export const OFFER_COST_PILL = "Tốn lượt";
export const RECHECK_LABEL = "Kiểm kho lại";
export const RECHECKING_LABEL = "Đang kiểm kho…";
export const RECHECK_FAILED_TEXT = "Chưa kiểm kho lại được. Thử lại sau ít phút.";
export const RESOLVE_FAILED_TEXT = "Chưa ghi nhận được lựa chọn này. Thử lại sau ít phút.";
export const UPLOAD_LIST_TITLE = "Cần quay hoặc tải thêm";
export const UPLOAD_LINK_LABEL = "Mở Kho clip để tải clip lên";
export const CHOICE_WAITING_TEXT = "Chưa có clip nào được tạo cho cảnh thiếu; khi có clip mới, bấm Kiểm kho lại.";
export const choiceText = (label: string, shots: readonly number[]) =>
  shots.length > 0 ? `Bạn đã chọn “${label}” cho ${shots.map((n) => `cảnh ${n + 1}`).join(", ")}.` : `Bạn đã chọn “${label}”.`;
export const FLOW_CONFIRM_QUESTION = (n: number) =>
  `Tạo bằng AI Flow tốn lượt: mỗi cảnh thiếu một lượt, ${n} cảnh là ${n} lượt. Bạn đồng ý chứ?`;
export const EDIT_IDEA_HINT_FALLBACK = "Bỏ hoặc đổi các cảnh còn thiếu.";
export const READY_TO_MAKE_BOARD_TEXT = "Kho đã đủ cảnh. Lập bảng phân cảnh để duyệt từng cảnh.";

export const NEAR_BUTTON = "Xem 1 cảnh gần giống";
export const NEAR_HIDE = "Ẩn cảnh gần giống";
export const NEAR_NONE = "Chưa có cảnh nào gần giống trong kho.";
export const NEAR_PICTURE_ALT = "Cảnh gần giống trong kho";
export const MISSING_BADGE = "Thiếu cảnh";
/** Nút trên cảnh thiếu của bảng phân cảnh: làm thẻ hoạt hoạ (miễn phí) đúng cho cảnh này. */
export const ROW_ANIMATED_BUTTON = "Dùng cảnh hoạt hoạ";
export const ROW_ANIMATED_HIDE = "Đóng";
export const NEED_PREFIX = "Cần có";
export const IN_LIBRARY_BADGE = "Có trong kho";

/** Mã lý do cảnh thiếu (planning/coverage.py REASON_*) thành một câu nhân viên đọc được; không bao giờ hiện điểm số. */
export const MISSING_REASON_TEXT: Record<string, string> = {
  no_match: NEAR_NONE,
  low_relevance: "Có cảnh gần giống nhưng chưa đủ khớp với cảnh cần.",
  excluded: "Cảnh gần giống đã dùng ở video xuất gần đây.",
  reported: "Cảnh gần giống từng bị báo sai nên được tránh.",
  too_short: "Cảnh gần giống quá ngắn so với cảnh cần.",
  dish_unverified: "Cảnh gần giống chưa được xác nhận đúng món.",
  scene_taken: "Cảnh gần giống đang dùng cho một cảnh khác của ý tưởng.",
};
export const MISSING_REASON_FALLBACK = "Trong kho chưa có cảnh nào dùng được cho cảnh này.";

// --- Món chưa xác minh (hỏi lại chủ)
export const dishQuestionTitle = (dishes: readonly string[]) =>
  `Món ${dishes.map((name) => `“${name}”`).join(", ")} chưa có trong thực đơn đã xác minh`;
export const DISH_QUESTION_TEXT =
  "Đây có phải món mới của quán không? Nếu đúng, thêm món vào Cài đặt > Menu món rồi bấm Kiểm kho lại. Nếu không, bấm Sửa ý tưởng để bỏ tên món này.";
export const DISH_MENU_LINK = "Mở Cài đặt · Menu món";
export const DISH_UNVERIFIED_SHOT = (name: string) => `Tên món “${name}” chưa được xác minh cho cảnh này: hãy kiểm lại trước khi duyệt.`;

// --- Gợi ý 3D / Flow
export const SUGGEST_3D_PREFIX = "Gợi ý 3D";
export const SUGGEST_FLOW_PREFIX = "Gợi ý cảnh AI";
export const SUGGEST_NOT_USED = "Chưa dùng";
export const SUGGEST_USED = "Sẽ dùng";
export const SUGGEST_SKIPPED = "Đã bỏ qua";
export const SUGGEST_USE = "Dùng";
export const SUGGEST_SKIP = "Bỏ qua";
export const SUGGEST_UNDO = "Hoàn tác";
export const SUGGEST_SAVE_FAILED_TEXT = "Chưa lưu được lựa chọn này. Thử lại sau ít phút.";
export const SUGGEST_FLOW_COST = "Tốn lượt";
/** Một cảnh Flow tốn khoảng 10 lượt (cùng số với tab Cảnh AI Flow). Chọn chip chỉ ghi ý định, chưa tạo cảnh nên chưa trừ lượt. */
export const SUGGEST_FLOW_CREDITS = 10;
export const SUGGEST_FLOW_QUESTION = `Sẽ cần khoảng ${SUGGEST_FLOW_CREDITS} lượt khi tạo cảnh này bằng Flow. Chưa tạo ngay.`;
export const SUGGEST_FLOW_YES = "Đồng ý, sẽ dùng";

/** Mã hiệu ứng 3D (planning/schemas.py THREEJS_CODES) thành tên tiếng Việt; mã lạ rơi về nhãn chung. */
export const THREEJS_LABELS: Record<string, string> = {
  shatter: "Vỡ thành mảnh",
  curl: "Cuộn trang",
  particles: "Hạt bay",
  InkBleed: "Mực loang",
  Swirl: "Xoáy tròn",
  logo3d: "Logo 3D",
  carousel: "Vòng xoay món",
  sparks2: "Tia lửa theo nhịp đảo",
  steam3: "Hơi nóng bốc lên",
};
export const THREEJS_FALLBACK = "Hiệu ứng 3D";

/** Bộ chữ (nhan-B.md mục D); mã lạ không hiện chip. */
export const FONT_PACK_NAMES: Record<string, string> = {
  vi_an: "Vị An",
  p1: "Sang trọng ấm cúng",
  p2: "Hiện đại tối giản",
  p3: "Trẻ trung vui nhộn",
  p4: "Viết tay nghệ thuật",
  p5: "Truyền thống Việt",
  p6: "Đường phố nhịp bếp",
  p7: "Quán nhỏ sang trọng",
  p8: "Đậm chất hoài cổ",
  p9: "Tối giản thanh lịch",
};
