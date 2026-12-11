/**
 * Chữ của màn con "Dựng & duyệt" mới (task U-render). Mọi chữ hiển thị nằm ở đây để bài quét từ cấm
 * (src/test/bannedWords.screens.test.tsx) đọc được hết.
 */

export const BUILD_ARIA = "Dựng và duyệt video";
export const BUILD_HELP_ARIA = "Giải thích dựng và duyệt";
export const BUILD_HELP_TEXT =
  "Đánh dấu đúng tên món và kiểm tra giọng đọc trước khi bấm Dựng video. Xem thử ưng ý thì Chốt duyệt để tải video nét cao về đăng.";

/* ---- Xác nhận món ---- */
export const DISH_TITLE = "Xác nhận món trong video";
export const DISH_HINT = "Đánh dấu món đúng hoặc sửa tên. Món chưa rõ sẽ không có tên trên video.";
export const dishCountLabel = (clear: number, total: number) => `${clear}/${total} đã rõ`;
export const DISH_LIST_ARIA = "Các món trong video";
export const DISH_EMPTY = "Video này chưa nêu tên món nào cần xác nhận.";
export const DISH_UNKNOWN_PLACEHOLDER = "Chưa rõ món: nhập tên món…";
export const DISH_TAG_OK = "Đã xác nhận";
export const DISH_TAG_TICK = "Chưa đánh dấu";
export const DISH_TAG_UNKNOWN = "Chưa rõ món";
export const DISH_TAG_OTHER = "Cần xác nhận";
export const dishCheckAria = (name: string) => `Xác nhận món ${name || "chưa rõ"}`;
export const dishNameAria = (position: number) => `Tên món ${position}`;
export const DISH_SAVE_LABEL = "Lưu tên";
export const DISH_FROZEN_APPROVED_HINT = "Video đã duyệt nên chưa đổi được tên món.";
export const DISH_FROZEN_HINT = "Video đang dựng hoặc chờ duyệt nên chưa đổi được tên món. Muốn đổi, bấm “Yêu cầu sửa”.";
export const DISH_TICK_NOTE = "Chủ xác nhận bằng cách tick ở màn Dựng & duyệt.";
export const DISH_SAVE_FAILED = "Chưa lưu được tên món. Thử lại.";
export const DISH_TICK_FAILED = "Chưa xác nhận được món. Thử lại.";
export const REBUILD_NOTICE = "Cần dựng lại để cập nhật chữ: bấm “Dựng lại bản mới” ở giữa màn.";
export const REBUILD_LABEL = "Dựng lại";
export const unclearDishWarning = (count: number) =>
  `Còn ${count} món chưa rõ: ${count === 1 ? "món này" : "những món này"} sẽ không có tên trên video.`;

/* ---- Giọng đọc ---- */
export const VOICE_TITLE = "Giọng đọc";
export const VOICE_NONE = "Video không có lời đọc";
export const VOICE_NONE_NOTE = "Video này chỉ có hình và chữ, không có tiếng người đọc.";
export const VOICE_HINT = "Giọng đọc lời thuyết minh của video. Bấm nghe thử để nghe mẫu.";
export const VOICE_LIST_ARIA = "Các giọng đọc của studio";
export const VOICE_USED_TAG = "Giọng của video này";
export const VOICE_SAMPLE_LABEL = "Nghe thử";
export const VOICE_PLAYING_LABEL = "Đang nghe";
export const VOICE_SAMPLE_FAILED = "Chưa phát được giọng mẫu.";
export const VOICE_NO_STUDIO = "Chưa có giọng đọc nào trong studio.";
export const VOICE_PICK_NOTE = "Máy dùng giọng đang bật ở Cài đặt > Giọng đọc. Muốn đổi giọng, vào Cài đặt.";
export const voiceSampleAria = (name: string) => `Nghe thử giọng ${name}`;
export const VOICE_RECORDING_SUMMARY = "Dùng bản ghi âm của bạn";

/* ---- Khung xem và trạng thái dựng (chỉ trạng thái thật) ---- */
export const STAGE_ARIA = "Bản dựng thử";
export const STATUS_NOT_BUILT = "Chưa dựng";
export const STATUS_BUILDING = "Đang dựng";
export const STATUS_BUILD_FAILED = "Lỗi khi dựng";
export const NOT_BUILT_TITLE = "Chưa có bản xem thử";
export const NOT_BUILT_NOTE = "Bấm dựng để máy ghép hình, chữ và lời đọc thành bản xem thử.";
export const BUILD_LABEL = "Dựng video";
export const RETRY_BUILD_LABEL = "Thử dựng lại";
export const MENU_LINK_LABEL = "Mở Cài đặt · Menu món";
export const BUILD_SENT_LABEL = "Đã gửi yêu cầu dựng";
export const buildingText = (label: string) => `Đang dựng video… ${label}`;
export const buildingStep = (step: number, total: number) => `Chặng ${step}/${total}. Trang tự cập nhật, bạn không cần bấm gì.`;
export const BUILDING_WAIT = "Đang chờ tới lượt dựng. Trang tự cập nhật, bạn không cần bấm gì.";
export const BUILD_FAILED_TITLE = "Chưa dựng được bản xem thử";
export const BUILD_FAILED_FALLBACK = "Máy chưa dựng được video này.";
export const BUILD_REQUEST_FAILED = "Chưa gửi được yêu cầu dựng. Thử lại.";
export const POLL_LOST = "Mất kết nối khi hỏi tiến độ.";
export const POLL_RETRY = "Hỏi lại";
export const VIDEO_LOADING = "Đang tải video…";
export const VIDEO_LOAD_FAILED = "Không tải được video.";
export const RETRY_LABEL = "Thử lại";
export const BLOCK_MENU_MISSING = "Chưa có menu đã duyệt";
export const BLOCK_UPLOADING = "Đang tải bản ghi âm…";
export const blockDishes = (count: number) => `Còn ${count} món chưa đánh dấu xác nhận`;
export const BLOCK_IDEA = "Cần bấm “Đồng ý” cho ý tưởng ở cột bên trái";

/* ---- Thanh phát ---- */
export const PLAY_ARIA = "Phát video";
export const PAUSE_ARIA = "Tạm dừng";
export const SCRUB_ARIA = "Thanh tua bản xem thử";
export const SOUND_ON = "Tiếng: Bật";
export const SOUND_OFF = "Tiếng: Tắt";
export const SOUND_ARIA = "Bật hoặc tắt tiếng";
export const APPROVED_STAGE = "Bản đã duyệt";
/** Tên khung xem / tua theo trạng thái: bản đã duyệt không còn gọi là "bản dựng thử" (K3 vòng 3). */
export const stageAria = (approved: boolean) => (approved ? APPROVED_STAGE : STAGE_ARIA);
export const scrubAria = (approved: boolean) => (approved ? "Thanh tua bản đã duyệt" : SCRUB_ARIA);
export const stageBadge = (clock: string, approved = false) => `${approved ? APPROVED_STAGE : "Bản dựng thử"} · ${clock}`;
export const playTime = (now: string, total: string, scene: number | null) =>
  `${now} / ${total}${scene ? ` · Cảnh ${scene}` : ""}`;

/* ---- Quyết định ---- */
export const DECISION_TITLE = "Quyết định cho bản dựng này";
export const DECISION_STEP = "Bước cuối";
export const DECISION_WAIT = "Chờ dựng xong bản xem thử rồi mới quyết định được.";
export const SUMMARY_DISH = "Món ăn trong video";
export const SUMMARY_VOICE = "Giọng đọc";
export const SUMMARY_AI = "Điểm AI lưu ý";
export const summaryDish = (clear: number, total: number) =>
  clear === total ? `${clear}/${total} món đã xác nhận` : `${clear}/${total} rõ · ${total - clear} chưa rõ`;
export const SUMMARY_DISH_NONE = "Không nêu tên món";
export const SUMMARY_VOICE_NONE = "Không có lời đọc";
export const SUMMARY_VOICE_RECORDING = "Bản ghi âm của bạn";
export const SUMMARY_VOICE_STUDIO = "Giọng của studio";
export const summaryAi = (count: number) => (count === 0 ? "AI không ghi nhận vấn đề" : `${count} chỗ cần xem`);
export const OPEN_AI_LABEL = "Mở AI báo";
export const CHOICE_ARIA = "Chọn duyệt hoặc yêu cầu sửa";
export const CHOICE_OK = "Duyệt bản này";
export const CHOICE_FIX = "Yêu cầu sửa";
export const REASON_LABEL = "Lý do cần sửa";
export const REASON_SIDE = "Chọn hoặc tự ghi";
export const REASON_CHIPS_ARIA = "Lý do cần sửa";
export const REASON_SPELLING = "Sai tên món";
export const REASON_COVER = "Chữ che mất món";
export const REASON_TOO_FAST = "Nhịp hơi nhanh";
export const REASON_SCENE = "Cảnh chưa đẹp";
export const REASON_VOICE = "Giọng đọc chưa tự nhiên";
export const REASON_TEXT_HARD = "Chữ khó đọc";
export const NOTE_LABEL = "Ghi cụ thể chỗ cần sửa";
export const NOTE_PLACEHOLDER = "Ví dụ: cảnh 9 chưa đúng tên món, chữ ở đoạn kết khó đọc…";
export const REQUEST_NEED = "Cần chọn ít nhất 1 lý do hoặc ghi nội dung trước khi gửi.";
export const REQUEST_READY = "Đã đủ lý do: bấm gửi để AI sửa lại bản này.";
export const REQUEST_SEND = "Gửi yêu cầu sửa";
export const REQUEST_FOOT = "Bản gốc và các cảnh đã chỉnh vẫn được giữ nguyên.";
export const REVISE_HINT = "Muốn chỉ rõ cảnh nào sai (sai món, cắt ghép xấu) thì bấm nút “Báo sai” để chọn từng cảnh.";
export const OK_READY_TITLE = "Sẵn sàng chốt bản chính";
export const OK_READY_NOTE = "Video sẽ được lưu ở chất lượng cao nhất để bạn tải về đăng ngay.";
export const APPROVE_NOTE_LABEL = "Ghi chú duyệt (không bắt buộc)";
export const APPROVE_SEND = "Chốt duyệt video này";
export const APPROVE_FOOT = "Chốt xong sẽ tạo bản nét cao để bạn tải về đăng.";
export const REJECT_LINK = "Từ chối video này";
export const REJECT_LABEL = "Lý do từ chối (bắt buộc)";
export const REJECT_SEND = "Xác nhận từ chối";
export const REJECT_CANCEL = "Huỷ";
export const DECISION_FAILED = "Chưa gửi được quyết định. Thử lại.";
export const REPORT_LABEL = "Báo sai";
export const REVISING_TEXT = "AI đang viết kịch bản mới theo yêu cầu sửa…";
export const REVISION_DONE_BEFORE = "Kịch bản mới đã xong. Xem ở ";
export const REVISION_DONE_LINK = "Video của tôi";
export const REVISION_FAILED = "AI chưa viết được kịch bản mới.";
export const NEEDS_FIX_NOTE = "Video cần sửa. Lý do nằm ở “AI báo”; kịch bản mới (nếu có) nằm ở Video của tôi.";
export const REJECTED_NOTE = "Video đã bị từ chối.";
export const REJECTED_REBUILD = "Dựng lại bản mới";

/* ---- Tải về (sau khi duyệt) ---- */
export const DOWNLOAD_TITLE = "Tải về";
export const EXPORTING_TEXT = "Đang chuẩn bị tệp tải về…";
export const EXPORT_FAILED = "Chưa chuẩn bị được tệp tải về.";
export const EXPORT_UNKNOWN = "Chưa biết tệp đã chuẩn bị xong chưa. Bạn vẫn có thể thử tải bên dưới.";
export const DOWNLOAD_VIDEO = "Video (MP4)";
export const DOWNLOAD_CAPTION = "Chú thích";
export const DOWNLOAD_COVER = "Ảnh bìa";
export const COVER_ALT = "Ảnh bìa video";
export const COVER_MISSING = "Chưa có ảnh bìa.";
export const CAPTION_TITLE = "Chú thích đăng bài";
export const CAPTION_EMPTY = "Chưa có chú thích.";
export const HASHTAGS_ARIA = "Từ khoá đăng bài";

/* ---- Chân màn ---- */
export const durationLabel = (clock: string) => `Thời lượng · ${clock}`;
export const FOOTER_BACK = "Quay lại chỉnh cảnh";
export const FOOTER_DOWNLOAD = "Tải bản xem thử";
export const FOOTER_NONE = "Chưa có bản dựng";
export const FOOTER_DOWNLOAD_PREVIOUS = "Tải bản trước";
export const footerPrevious = (clock: string) => `Bản trước · ${clock}`;
export const FOOTER_BUILDING = "Đang dựng bản xem thử";
export const footerTitle = (clock: string | null, approved = false) =>
  clock ? `${approved ? APPROVED_STAGE : "Bản dựng thử"} · ${clock}` : FOOTER_NONE;
export const footerDetail = (clear: number, total: number, voice: string) =>
  total > 0 ? `Đã xác nhận ${clear}/${total} món · Giọng đọc: ${voice}` : `Giọng đọc: ${voice}`;
export const FOOTER_VOICE_ON = "Bật";
export const FOOTER_VOICE_OFF = "Không có";
export const TOAST_APPROVED = "Đã duyệt video: sẵn sàng tải về đăng.";
export const TOAST_REVISED = "Đã gửi yêu cầu sửa cho AI.";
export const TOAST_REJECTED = "Đã từ chối video.";
export const TOAST_REBUILD_SENT = "Đã gửi yêu cầu dựng.";
export const TOAST_DISH_SAVED = "Đã lưu tên món.";
export const TOAST_DISH_TICKED = "Đã xác nhận món.";
export const TOAST_REPORTED = "Đã ghi nhận báo sai.";
