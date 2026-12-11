import type { DishClipOut, DishLabelOut, DishSceneOut, DishSuggestionOut } from "@/lib/api";

/** Sources of a suggestion, best first (the order the server documents). */
const SOURCE_ORDER = ["text", "staff", "catalog_strong", "text_loose", "catalog", "filename"] as const;
/** Only these may fill the answer in for the owner; weaker ones are shown but never pre-filled. */
const STRONG_SOURCES: readonly string[] = ["text", "staff", "catalog_strong"];

const SOURCE_TEXT: Record<string, string> = {
  text: "chữ trên clip",
  staff: "nhân viên báo",
  catalog_strong: "danh mục",
  text_loose: "chữ gần giống",
  catalog: "danh mục (chưa chắc)",
  filename: "tên file",
};

export const MAX_DISHES = 4;

export type ClipStatus = DishClipOut["status"];
export type StatusFilter = "all" | ClipStatus;

export const FILTERS: readonly { key: StatusFilter; label: string }[] = [
  { key: "all", label: "Tất cả" },
  { key: "todo", label: "Chưa xác nhận" },
  { key: "partial", label: "Mới gắn một phần" },
  { key: "reconfirm", label: "Cần xác nhận lại" },
  { key: "done", label: "Đã xác nhận" },
];

export const EMPTY_FILTER_TEXT = "Không còn clip nào ở mục này";

function rank(source: string): number {
  const at = (SOURCE_ORDER as readonly string[]).indexOf(source);
  return at === -1 ? SOURCE_ORDER.length : at;
}

export function topSource(suggestion: Pick<DishSuggestionOut, "sources">): string {
  const sorted = [...suggestion.sources].sort((a, b) => rank(a) - rank(b));
  return sorted[0] ?? "";
}

export function sourceText(source: string): string {
  return SOURCE_TEXT[source] ?? "gợi ý";
}

/**
 * The dishes to pre-fill: exactly one suggestion comes from the strongest source the row has, and that source is
 * text on the clip, staff or a strong catalog match. Anything else leaves the answer empty for the owner.
 */
export function prefillDishes(suggestions: readonly DishSuggestionOut[]): string[] {
  if (suggestions.length === 0) return [];
  const strongest = Math.min(...suggestions.map((s) => rank(topSource(s))));
  const best = suggestions.filter((s) => rank(topSource(s)) === strongest);
  if (best.length !== 1) return [];
  return STRONG_SOURCES.includes(topSource(best[0])) ? [best[0].dish] : [];
}

/** Why a confirmed label needs another look, in plain words (null when it does not). */
export function reasonForLabel(label: DishLabelOut | null | undefined): string | null {
  if (!label) return null;
  if (label.state === "suspended") {
    const names = (label.suspended_dishes ?? []).join(", ");
    return `Nhân viên báo không phải ${names || "món này"}. Hãy xác nhận lại.`;
  }
  if (label.state === "orphaned") return "Món không còn trong menu. Hãy xác nhận lại.";
  return null;
}

export interface Draft {
  dishes: string[];
  noDish: boolean;
}

/** What the row shows before the owner touches it: the saved clip label, else the safe pre-fill. */
export function initialDraft(clip: DishClipOut): Draft {
  const label = clip.label;
  if (label && label.state === "fresh") return { dishes: [...label.dishes], noDish: label.no_dish };
  if (label) return { dishes: [], noDish: false };
  return { dishes: prefillDishes(clip.suggestions), noDish: false };
}

export function draftKey(draft: Draft): string {
  return `${draft.noDish ? "!" : ""}${draft.dishes.join("|")}`;
}

export interface GridUi {
  loading: boolean;
  error: string | null;
  scenes: DishSceneOut[];
  /** The server's "the clip text names another dish" message for the batch save, if it just said so. */
  conflict: string | null;
}

export interface RowUi {
  busy: boolean;
  error: string | null;
  /** The server said the clip text names another dish; confirming the same answer again overrides it. */
  conflict: string | null;
  conflictKey: string | null;
  notice: string | null;
  hint: string | null;
  grid: GridUi | null;
}

export const EMPTY_UI: RowUi = { busy: false, error: null, conflict: null, conflictKey: null, notice: null, hint: null, grid: null };

export const CHOOSE_HINT = "Hãy chọn món hoặc “Không phải món ăn”.";
export const SAVE_FAILED_TEXT = "Chưa lưu được. Kiểm tra kết nối rồi bấm thử lại.";
export const LOAD_FAILED_TEXT = "Chưa tải được danh sách clip. Kiểm tra kết nối rồi bấm thử lại.";

export function affectedText(count: number): string | null {
  return count > 0 ? `${count} kịch bản đang dùng cảnh này sẽ cần xem lại` : null;
}
