/** Chữ của panel cảnh (nhãn: dieu-phoi/giai-doan-b/nhan-B.md mục A, B; bố cục: thiết kế v3, Main.dc.html dòng 308-333). */

export const sceneTitle = (number: number, total: number) => `Cảnh ${number} / ${total}`;
export const SCENE_EMPTY_TEXT = "Chưa có cảnh nào để xem.";

export const SCENE_HELP_ARIA = "Giải thích phần cảnh này";
export const SCENE_HELP_TEXT = "Xem từng cảnh rồi chọn Hợp, Đổi hoặc Bỏ, kèm lý do để AI sửa đúng ý. Xong thì bấm Gửi AI sửa tất cả ở góc dưới.";

export const PREVIOUS_SCENE_ARIA = "Cảnh trước";
export const NEXT_SCENE_ARIA = "Cảnh sau";

export const VERDICT_GROUP_ARIA = "Quyết định cho cảnh này";
export const REASONS_ARIA = "Lý do nhanh";
export const REASONS_LABEL = "Lý do nhanh";

export const NOTE_LABEL = "Vì sao? (AI sẽ đọc để chọn lại)";
export const NOTE_PLACEHOLDER = "Ví dụ: tay che mất món, đổi cảnh gắp món rõ hơn";

export const SWAP_HINT = "AI sẽ chọn cảnh khác khi bạn gửi góp ý.";
export const DROP_HINT = "Cảnh này sẽ bị bỏ khỏi video khi bạn gửi góp ý.";

export const aiNoticeTitle = (clock: string) => `AI lưu ý · lúc ${clock}`;
export const AI_NOTICE_SOURCE_TEXT = "Trong clip gốc có sẵn chữ, chữ mới dễ bị đè lên.";
export const AI_NOTICE_SWAP_LABEL = "Đổi cảnh";
export const AI_NOTICE_SWAP_ARIA = "Đổi cảnh này vì có chữ gốc";
/** Mã lý do (REASON_LABELS) ghi kèm khi bấm Đổi cảnh ở thẻ AI lưu ý. */
export const SOURCE_TEXT_REASON = "co_chu_goc";
