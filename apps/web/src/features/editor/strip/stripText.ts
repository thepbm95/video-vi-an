/** Chữ của dải cảnh (nhãn: dieu-phoi/giai-doan-b/nhan-B.md mục A; bố cục: thiết kế v3, Main.dc.html dòng 349-400). */
import type { Verdict } from "../editorModel";

export const STRIP_ARIA = "Các cảnh";
export const STRIP_LIST_ARIA = "Danh sách cảnh";
export const PARTS_ARIA = "Các phần";
export const STRIP_EMPTY_TEXT = "Kịch bản này chưa có cảnh nào.";
export const STRIP_FILTER_EMPTY_TEXT = "Không có cảnh nào khớp bộ lọc này.";

export const STRIP_HELP_ARIA = "Giải thích dải cảnh";
export const STRIP_HELP_TEXT =
  "Chọn phần ở trên để xem nhanh. Chấm màu là tình trạng; hình thoi là kiểu chuyển cảnh (chế độ Đầy đủ); nút + để thêm cảnh.";

export const stripTitle = (count: number, clock: string) => `${count} cảnh · ${clock}`;
export const onlyNeedsLabel = (count: number) => `Chỉ hiện cảnh cần xem (${count})`;
export const approveRestLabel = (count: number, inPart: boolean) =>
  `Duyệt hết cảnh còn lại${inPart ? " trong phần" : ""} (${count})`;

export const PART_DONE_BADGE = "✓";
/** "n cần xem" khi còn cảnh AI lưu ý chưa đánh dấu; ✓ CHỈ khi mọi cảnh của phần đã đánh dấu; còn lại không hiện gì. */
export const partBadge = (review: number, done: boolean) => (review > 0 ? `${review} cần xem` : done ? PART_DONE_BADGE : "");
export const partAria = (label: string, review: number) =>
  `${label}, ${review > 0 ? `${review} cảnh cần xem` : "không có cảnh cần xem"}`;

/** Tình trạng một cảnh, nói ngắn (nhãn đầy đủ của nút quyết định ở scene/sceneText.ts). */
export const STATUS_LABELS: Record<Verdict, string> = {
  hop: "Hợp",
  doi: "Cần đổi",
  bo: "Bỏ",
  chua: "Chưa xem",
};

export const sceneAria = (number: number, verdict: Verdict, flagged: boolean) =>
  `Cảnh ${number}, ${STATUS_LABELS[verdict]}${flagged ? ", có điểm AI lưu ý" : ""}`;
export const FLAG_MARK = "!";

export const TRANSITION_CHANGED_LABEL = "đã đổi";
export const transitionAria = (from: number, to: number, name: string) => `Chuyển cảnh ${from} sang ${to}: ${name}. Bấm để đổi`;

export const addSceneAria = (number: number, isLast: boolean) =>
  isLast ? "Thêm cảnh vào cuối video" : `Thêm cảnh vào giữa cảnh ${number} và ${number + 1}`;
export const ADD_SCENE_MARK = "+";

export const formatClock = (ms: number): string => {
  const seconds = Math.max(0, Math.round(ms / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
};
