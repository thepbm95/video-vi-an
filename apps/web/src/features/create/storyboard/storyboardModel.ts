import type {
  CoverageStateOut,
  StoryboardCoverageOut,
  StoryboardOut,
  StoryboardReviewIn,
  StoryboardShotOut,
} from "@/lib/api";
import { parseIdeaSummary } from "../ideaCards";
import { IDEA_MAX } from "../v3/createPayload";
import type { TransitionRules } from "@/features/editor/editorModel";
import { effectLabel, formatLabel, LOOK_LABELS, MOTION_LABELS, transitionLabel } from "@/lib/labels";
import {
  APPROVE_BUSY_TEXT,
  APPROVE_LABEL,
  APPROVE_LOCKED_LABEL,
  APPROVE_NO_BOARD_TEXT,
  END_OF_VIDEO,
  FONT_PACK_NAMES,
  MISSING_REASON_FALLBACK,
  MISSING_REASON_TEXT,
  NO_EFFECT,
  REVISE_REASON_LOCKED,
  SUGGEST_3D_PREFIX,
  SUGGEST_FLOW_PREFIX,
  THREEJS_FALLBACK,
  THREEJS_LABELS,
  TRANSITION_DEFAULT,
  approveMissingText,
} from "./storyboardText";

export type Verdict = "hop" | "doi";

/** Bản duyệt đang soạn ở máy: dấu Hợp/Đổi và góp ý của từng cảnh (theo chỉ số cảnh), góp ý chung. */
export interface ReviewState {
  verdicts: Record<number, Verdict>;
  notes: Record<number, string>;
  whole: string;
}

export const EMPTY_REVIEW: ReviewState = { verdicts: {}, notes: {}, whole: "" };

export function reviewFromServer(board: Pick<StoryboardOut, "review"> | null | undefined): ReviewState {
  const review = board?.review;
  if (!review) return { verdicts: {}, notes: {}, whole: "" };
  const verdicts: Record<number, Verdict> = {};
  const notes: Record<number, string> = {};
  for (const shot of review.shots) {
    verdicts[shot.index] = shot.verdict;
    if (shot.note) notes[shot.index] = shot.note;
  }
  return { verdicts, notes, whole: review.note ?? "" };
}

/** Thân `PUT storyboard-review`: chỉ cảnh đã đánh dấu (máy chủ bắt buộc Hợp hoặc Đổi), ghi chú đã cắt khoảng trắng. */
export function reviewBody(state: ReviewState, shotCount: number): StoryboardReviewIn {
  const shots = Object.keys(state.verdicts)
    .map(Number)
    .filter((index) => index >= 0 && index < shotCount)
    .sort((a, b) => a - b)
    .map((index) => {
      const note = (state.notes[index] ?? "").trim();
      return { index, verdict: state.verdicts[index], reason_codes: [] as string[], ...(note ? { note } : {}) };
    });
  const whole = state.whole.trim();
  return { shots, ...(whole ? { note: whole } : {}) };
}

export function sameReview(a: ReviewState, b: ReviewState, shotCount: number): boolean {
  return JSON.stringify(reviewBody(a, shotCount)) === JSON.stringify(reviewBody(b, shotCount));
}

export function reviewCounts(state: ReviewState, shotCount: number): { keep: number; change: number; left: number } {
  let keep = 0;
  let change = 0;
  for (let index = 0; index < shotCount; index += 1) {
    if (state.verdicts[index] === "hop") keep += 1;
    else if (state.verdicts[index] === "doi") change += 1;
  }
  return { keep, change, left: shotCount - keep - change };
}

/** Gõ góp ý vào cảnh chưa đánh dấu thì cảnh đó tính là "Đổi" (máy chủ chỉ nhận góp ý kèm Hợp hoặc Đổi). */
export function withNote(state: ReviewState, index: number, text: string): ReviewState {
  const verdicts = { ...state.verdicts };
  if (text.trim() && !verdicts[index]) verdicts[index] = "doi";
  return { ...state, verdicts, notes: { ...state.notes, [index]: text } };
}

/** Bấm lại dấu đang chọn thì bỏ dấu (về "chưa xem"). */
export function withVerdict(state: ReviewState, index: number, verdict: Verdict): ReviewState {
  const verdicts = { ...state.verdicts };
  if (verdicts[index] === verdict) delete verdicts[index];
  else verdicts[index] = verdict;
  return { ...state, verdicts };
}

export const secondsLabel = (durationMs: number): string => `${(durationMs / 1000).toFixed(1).replace(".", ",")} giây`;

export function reasonSentence(code: string | null | undefined): string {
  return (code && MISSING_REASON_TEXT[code]) || MISSING_REASON_FALLBACK;
}

export function threejsLabel(code: string): string {
  return Object.hasOwn(THREEJS_LABELS, code) ? THREEJS_LABELS[code] : THREEJS_FALLBACK;
}

export interface SuggestionModel {
  key: string;
  /** Chỉ số cảnh và chỉ số gợi ý trong cảnh: đường dẫn của máy chủ khi lưu quyết định. */
  shotIndex: number;
  position: number;
  /** Máy chủ đã lưu "Dùng" cho gợi ý này. */
  used: boolean;
  kind: "threejs" | "flow";
  label: string;
  reason: string;
}

export interface NearMiss {
  imageUrl: string | null;
  sentence: string;
}

export interface RowModel {
  index: number;
  number: number;
  kind: "shot" | "missing" | "covered";
  imageUrl: string | null;
  what: string;
  text: string | null;
  effect: string;
  transition: string;
  seconds: string | null;
  warnings: string[];
  suggestions: SuggestionModel[];
  near: NearMiss | null;
  /** Hàng có nút Hợp/Đổi: chỉ cảnh đã có trong kho và có trong bảng phân cảnh. */
  reviewable: boolean;
  /** Cảnh "pending" của bảng phân cảnh (không phải hàng chỉ có ở kết quả kiểm kho): làm được cảnh hoạt hoạ ngay trên hàng. */
  boardPending: boolean;
}

function suggestionsOf(shot: StoryboardShotOut): SuggestionModel[] {
  return shot.suggestions.map((item, position) => ({
    key: `${shot.index}-${position}`,
    shotIndex: shot.index,
    position,
    used: item.used === true,
    kind: item.kind === "flow" ? "flow" : "threejs",
    label:
      item.kind === "flow"
        ? `${SUGGEST_FLOW_PREFIX}: ${item.value}`
        : `${SUGGEST_3D_PREFIX}: ${threejsLabel(item.value)}`,
    reason: item.reason,
  }));
}

/** Cột Hiệu ứng chỉ ghi hiệu ứng thường (chuyển động, màu); 3D và Flow là chip gợi ý riêng (quyết định của Opus). */
export function effectText(shot: Pick<StoryboardShotOut, "effect" | "look">): string {
  const parts = [effectLabel(MOTION_LABELS, shot.effect), effectLabel(LOOK_LABELS, shot.look)].filter((part): part is string => Boolean(part));
  return parts.length > 0 ? parts.join(" · ") : NO_EFFECT;
}

function nearOf(missing: StoryboardCoverageOut["missing"][number] | undefined): NearMiss | null {
  if (!missing || !missing.best_keyframe_url) return null;
  return { imageUrl: missing.best_keyframe_url, sentence: reasonSentence(missing.reason) };
}

/**
 * Các hàng của bảng. Có bảng phân cảnh: mỗi cảnh một hàng (cảnh "pending" = kho chưa có, hiện là hàng thiếu).
 * Chưa có bảng (kho thiếu cảnh nên dừng): chỉ có kết quả kiểm kho, hàng là các cảnh của ý tưởng, đã có / thiếu;
 * không hàng nào có ảnh hay chữ do AI bịa.
 */
export function buildRows(board: StoryboardOut | null, coverage: StoryboardCoverageOut | null): RowModel[] {
  if (board) {
    const missingByIndex = new Map((coverage?.missing ?? []).map((item) => [item.shot_index, item]));
    return board.shots.map((shot, position) => {
      const last = position === board.shots.length - 1;
      const pending = shot.source === "pending";
      return {
        index: shot.index,
        number: shot.index + 1,
        kind: pending ? "missing" : "shot",
        imageUrl: shot.keyframe_url ?? null,
        what: shot.content,
        text: shot.on_screen_text?.trim() || null,
        effect: effectText(shot),
        transition: last ? END_OF_VIDEO : shot.transition ? transitionLabel(shot.transition) : TRANSITION_DEFAULT,
        seconds: secondsLabel(shot.duration_ms),
        warnings: shot.warnings,
        suggestions: suggestionsOf(shot),
        near: pending ? nearOf(missingByIndex.get(shot.index)) : null,
        reviewable: !pending,
        boardPending: pending,
      };
    });
  }
  if (!coverage) return [];
  const rows = new Map<number, RowModel>();
  const base = { imageUrl: null, text: null, effect: NO_EFFECT, transition: "", seconds: null, warnings: [], suggestions: [], reviewable: false, boardPending: false };
  for (const item of coverage.covered) {
    rows.set(item.shot_index, {
      ...base,
      index: item.shot_index,
      number: item.shot_index + 1,
      kind: "covered",
      what: item.description,
      warnings: item.notice ? [item.notice] : [],
      near: null,
    });
  }
  for (const item of coverage.missing) {
    rows.set(item.shot_index, { ...base, index: item.shot_index, number: item.shot_index + 1, kind: "missing", what: item.description, near: nearOf(item) });
  }
  return [...rows.values()].sort((a, b) => a.index - b.index);
}

/**
 * Số chuyển cảnh "mạnh" của bảng (mọi chuyển cảnh trừ nhóm nhẹ, không tính cảnh cuối) và mức tối đa của luật nhà bếp.
 * Luật do máy chủ trả (`GET /formats/{id}/transitions`); chưa có luật thì null (không đếm, không đoán).
 */
export function strongTransitions(board: Pick<StoryboardOut, "shots"> | null, rules: TransitionRules | null): { count: number; max: number } | null {
  if (!rules) return null;
  const soft: readonly string[] = rules.softTransitions;
  const shots = board?.shots ?? [];
  const count = shots.slice(0, -1).filter((shot) => shot.transition && !soft.includes(shot.transition)).length;
  return { count, max: rules.maxStrong };
}

export function fontPackName(board: Pick<StoryboardOut, "visual_plan"> | null): string | null {
  const code = board?.visual_plan?.font_pack;
  return code && Object.hasOwn(FONT_PACK_NAMES, code) ? FONT_PACK_NAMES[code] : null;
}

export interface BoardChip {
  key: string;
  label: string;
  value: string;
}

export function boardFormat(board: Pick<StoryboardOut, "format">): string {
  return formatLabel(board.format);
}

export interface Gate {
  enabled: boolean;
  label: string;
  /** Vì sao nút khoá (câu tiếng Việt), hoặc null khi duyệt được. */
  reason: string | null;
}

export interface GateInput {
  board: StoryboardOut | null;
  coverage: StoryboardCoverageOut | null;
  review: ReviewState;
  /** Bản duyệt trên máy đã khác bản máy chủ đang giữ: lý do khoá của máy chủ có thể đã cũ. */
  dirty: boolean;
  busy: boolean;
}

/** Số cảnh thiếu: cảnh "pending" của bảng, hoặc số cảnh kiểm kho báo thiếu (lấy số lớn hơn). */
export function missingCount(board: StoryboardOut | null, coverage: StoryboardCoverageOut | null): number {
  const pending = board ? board.shots.filter((shot) => shot.source === "pending").length : 0;
  const reported = coverage && !coverage.ok ? coverage.missing.length : 0;
  return Math.max(pending, reported);
}

/**
 * Nút "OK, chuyển sang biên tập". Khoá khi: chưa có bảng, còn cảnh thiếu, còn cảnh đang Đổi, AI đang làm, hoặc
 * máy chủ nói chưa duyệt được (chỉ tin lý do này khi bản duyệt chưa đổi so với máy chủ). Khoá thì đổi chữ.
 */
export function approveGate({ board, coverage, review, dirty, busy }: GateInput): Gate {
  const locked = (reason: string): Gate => ({ enabled: false, label: APPROVE_LOCKED_LABEL, reason });
  if (!board) {
    const missing = coverage && !coverage.ok ? coverage.missing.length : 0;
    return locked(missing > 0 ? approveMissingText(missing) : APPROVE_NO_BOARD_TEXT);
  }
  const missing = missingCount(board, coverage);
  if (missing > 0) return locked(approveMissingText(missing));
  if (busy) return locked(APPROVE_BUSY_TEXT);
  if (reviewCounts(review, board.shots.length).change > 0) return locked(REVISE_REASON_LOCKED);
  if (board.approve_blocked && !dirty) return locked(board.approve_blocked);
  return { enabled: true, label: APPROVE_LABEL, reason: null };
}

export type LoadedBoard =
  | { kind: "board"; board: StoryboardOut; coverage: StoryboardCoverageOut | null }
  | { kind: "coverage"; state: CoverageStateOut }
  | { kind: "none" };

/**
 * Ý tưởng chưa có bảng phân cảnh mà chủ muốn sửa: máy chủ chưa có đường sửa riêng nên gửi một ý mới gồm phần mô tả của
 * ý cũ và góp ý của chủ (vừa trong giới hạn của ô ý tưởng; phần góp ý được giữ nguyên, phần mô tả cũ bị cắt bớt nếu dài).
 */
export function ideaFromSummary(summary: string, note: string): string {
  const parsed = parseIdeaSummary(summary);
  const before = [parsed.title, parsed.hook ? `“${parsed.hook}”` : "", parsed.body].filter(Boolean).join("\n");
  const tail = `\n\nSửa lại: ${note.trim()}`;
  const room = Math.max(0, IDEA_MAX - tail.length);
  return `${before.slice(0, room).trimEnd()}${tail}`.trim().slice(0, IDEA_MAX);
}
