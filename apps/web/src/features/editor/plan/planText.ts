import { SUGGEST_FLOW_CREDITS } from "@/features/create/storyboard/storyboardText";

/** Chữ của cột trái màn biên tập: "Kế hoạch hình ảnh" và "Gợi ý từ AI" (nhãn lấy từ dieu-phoi/giai-doan-b/nhan-B.md mục D và thiết kế v3). */

export const PLAN_TITLE = "Kế hoạch hình ảnh";
export const PLAN_HELP_ARIA = "Giải thích kế hoạch hình ảnh";
export const PLAN_HELP = "Chọn bộ chữ chung cho cả video và xem kiểu chữ, màu nhấn, số chuyển cảnh mạnh AI đã chọn. Đổi bộ chữ ở đây được lưu ngay.";

export const FONT_LABEL = "Bộ chữ";
export const FONT_SELECT_ARIA = "Bộ chữ của video";
/** Dòng chữ mẫu trong khung xem thử bộ chữ (nội dung do studio đặt, không phải tên món). */
export const FONT_SAMPLE_TEXT = "Cơm ngon tròn vị";
export const FONT_DEFAULT_SUFFIX = " (mặc định quán)";
export const FONT_SAVING = "Đang lưu…";
export const FONT_SAVED = "Đã lưu bộ chữ.";
export const FONT_SAVE_FAILED = "Chưa lưu được bộ chữ. Thử lại sau ít phút.";
export const FONT_LOCKED = "Video đã duyệt nên không đổi bộ chữ được.";
export const aiFontText = (name: string) => `AI đề xuất: ${name}`;

/** Mô tả ngắn của từng bộ chữ (nhan-B.md mục D). */
export const FONT_PACK_NOTES: Record<string, string> = {
  vi_an: "Chữ tròn đậm, thân thiện, nổi rõ trên món ăn.",
  p1: "Chữ có chân mềm, ấm áp, hợp cảnh món sang.",
  p2: "Chữ gọn, sáng, thoáng, hợp khung hình hiện đại.",
  p3: "Chữ tròn đậm, vui mắt, hợp cảnh nhộn nhịp.",
  p4: "Nét viết tay mềm mại bên chữ đọc rõ.",
  p5: "Chữ có chân cổ điển, gợi nét Việt xưa.",
  p6: "Chữ hẹp, khoẻ, tạo cảm giác nhịp bếp nhanh.",
  p7: "Chữ tiêu đề cầu kỳ, phần phụ gọn sáng.",
  p8: "Chữ tròn dày, gợi biển hiệu thập niên cũ.",
  p9: "Chữ mảnh thoáng, trang nhã, ít phô trương.",
};

export const LOOK_LABEL = "Kiểu chữ";
export const ACCENT_LABEL = "Màu nhấn";
export const STRONG_LABEL = "Chuyển cảnh mạnh";
export const NOT_PLANNED = "AI chưa chọn";
export const strongValue = (used: number, max: number) => `${used}/${max}`;

export const AI_TITLE = "Gợi ý từ AI";
/** Mọi gợi ý 3D của bảng đã nằm ở khối "Gợi ý hiệu ứng 3D" bên dưới: ghi chỗ xem, không nói là chưa có gợi ý (K3). */
export const AI_MOVED_TO_3D = "Các gợi ý 3D đã hiện ở khối “Gợi ý hiệu ứng 3D” bên dưới: chọn Dùng hoặc Bỏ qua ở đó.";
export const AI_HELP_ARIA = "Giải thích gợi ý từ AI";
export const AI_HELP =
  "AI gợi ý thêm hiệu ứng 3D miễn phí hoặc cảnh AI tốn lượt cho từng cảnh. Bấm Dùng chỉ đánh dấu dự kiến, chưa tạo ngay.";
export const AI_LOADING = "Đang đọc gợi ý của AI…";
export const AI_LOAD_FAILED = "Chưa đọc được gợi ý của AI. Hãy tải lại trang.";
export const AI_NO_BOARD = "Video này chưa có bảng phân cảnh nên chưa có gợi ý từ AI.";
export const AI_EMPTY = "AI chưa gợi ý gì thêm cho video này.";
export const AI_LIST_ARIA = "Danh sách gợi ý từ AI";

export const TAG_3D = "3D · miễn phí";
export const FLOW_CREDITS = SUGGEST_FLOW_CREDITS;
export const TAG_FLOW = `Cảnh AI · tốn ${FLOW_CREDITS} lượt`;
export const sceneNumber = (n: number) => `Cảnh ${n}`;

export const SUGGEST_USE = "Dùng";
export const SUGGEST_SKIP = "Bỏ qua";
export const SUGGEST_UNDO = "Hoàn tác";
export const SUGGEST_USED = "Sẽ dùng";
export const SUGGEST_SKIPPED = "Đã bỏ qua";
export const SUGGEST_SAVE_FAILED = "Chưa lưu được lựa chọn này. Thử lại sau ít phút.";
