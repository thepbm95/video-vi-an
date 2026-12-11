/** Chữ của phần "Khói nóng" của cảnh có nồi đậy vung (R1e-web). Mọi chữ hiển thị đi qua lọc từ cấm trong test. */
import { formatSeconds } from "@/lib/labels";

export const STEAM_SECTION_ARIA = "Khói nóng của cảnh này";
export const STEAM_TITLE = "Khói nóng";
export const STEAM_HELP_ARIA = "Giải thích khói nóng";
export const STEAM_HELP_TEXT =
  "Dành cho cảnh có nồi đậy vung: kéo thanh tới đúng lúc mở nắp rồi bấm Đặt mốc tại đây. Có mốc xong mới bật được Khói nóng.";
export const STEAM_QUESTION = "Vung mở ở giây nào?";
export const STEAM_QUESTION_HINT = "Kéo thanh tới lúc vung vừa mở, rồi bấm “Đặt mốc tại đây”. Khói chỉ bốc lên từ mốc đó.";

export const BAR_ARIA = "Vị trí trong cảnh";
export const SET_MARK_LABEL = "Đặt mốc tại đây";
export const CHANGE_MARK_LABEL = "Đổi mốc tại đây";
export const CLEAR_MARK_LABEL = "Xoá mốc";
export const MARK_TICK_ARIA = "Mốc mở vung";

export const STEAM_ON_LABEL = "Khói nóng: đang bật";
export const STEAM_OFF_LABEL = "Khói nóng: đang tắt";
export const LOCK_TEXT = "Chưa bật được khói nóng: cảnh này có nồi đậy vung nên cần biết vung mở lúc nào. Hãy chọn giây vung mở và bấm Đặt mốc tại đây ở bên dưới.";
export const BUSY_TEXT = "Đang lưu…";

export const markText = (ms: number) => `Vung mở lúc ${formatSeconds(ms)} của cảnh`;
export const positionText = (ms: number) => `Đang chọn: ${formatSeconds(ms)}`;
export const LATE_MARK_TEXT = "Mốc sát cuối cảnh nên khói không kịp hiện rõ. Hãy chọn mốc sớm hơn.";

export const SET_FAILED_TEXT = "Chưa lưu được mốc mở vung. Bạn thử lại nhé.";
export const TOGGLE_FAILED_TEXT = "Chưa đổi được khói nóng. Bạn thử lại nhé.";
export const CLEAR_BLOCKED_TEXT = "Khói nóng đang bật ở cảnh này nên chưa xoá được mốc. Hãy tắt khói nóng trước.";
export const OUT_OF_RANGE_TEXT = "Mốc phải nằm trong cảnh. Hãy kéo thanh lại rồi đặt mốc.";
export const NO_VERSION_TEXT = "Chưa biết bản kịch bản đang xem nên chưa lưu được mốc. Hãy tải lại trang.";
