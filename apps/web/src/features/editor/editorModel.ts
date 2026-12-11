/**
 * Mô hình thuần của màn biên tập (giai đoạn B, task U1): không React, không DOM, không gọi mạng.
 *
 * Giữ trạng thái duyệt và sửa MỘT kịch bản: từng cảnh Hợp/Đổi/Bỏ, lý do, ghi chú, chuyển cảnh đã đổi,
 * chữ đã sửa, ghi chú theo mốc giờ, góp ý chung; và các phép chọn xem: lọc theo phần, "chỉ cần xem",
 * bộ đếm "chờ gửi", bước hướng dẫn. `toReviseBatch` dựng đúng nội dung `POST /timelines/{id}/revise-batch`.
 *
 * Luật "chuyển cảnh mạnh tối đa N" do SERVER giữ (planning/effects.py). Ở đây KHÔNG có hằng nào của luật:
 * danh sách chuyển cảnh nhẹ và số tối đa đi vào qua `TransitionRules`. Không có luật thì không đếm, không báo.
 * Khi áp dụng, server trả bản đã chuẩn hoá và `serverNormalized` thay bản này.
 *
 * U13: `TransitionRules` (`rulesFromFormat`) và `flagged` (cảnh "AI báo", `flaggedScenes`) do nơi gọi truyền vào, lấy từ API thật
 * (`EditView`).
 */
import { readTimelineBeats } from "@/features/create/timelinePlan";
import { BEAT_ROLE_LABELS } from "@/lib/labels";
import type { EditorTimelineDetail, ReviseBatchIn, SceneReview, ShotVerdict } from "./editorFixtures.types";

/* ---------- Nhãn tiếng Việt (nguồn: dieu-phoi/giai-doan-b/nhan-B.md; U12 soát từ cấm toàn màn) ---------- */

export type Verdict = ShotVerdict | "chua";

export const VERDICT_LABELS: Record<Verdict, string> = {
  hop: "Cảnh hợp",
  doi: "Đổi cảnh",
  bo: "Bỏ cảnh",
  chua: "Chưa xem",
};

/** Chip lý do đổi/bỏ cảnh. Mã là chuỗi mở: server có thể có mã khác, nơi hiển thị tự rơi về mã. */
export const REASON_LABELS: readonly { code: string; label: string }[] = [
  { code: "sai_mon", label: "Sai món" },
  { code: "mo_rung", label: "Hình mờ, rung" },
  { code: "trung_canh", label: "Trùng cảnh khác" },
  { code: "co_chu_goc", label: "Có chữ gốc" },
  { code: "khong_ro_mon", label: "Không rõ món" },
  { code: "khong_hop_nhip", label: "Không hợp nhịp" },
  { code: "goc_quay_lech", label: "Góc quay lệch" },
  { code: "khac", label: "Lý do khác" },
];

export const ALL_PARTS_LABEL = "Tất cả";
export const OTHER_PART_LABEL = "Phần khác";
export const SEND_LABEL = "Gửi AI sửa";

export type PendingKind =
  | "sceneChanges" | "sceneNotes" | "textEdits" | "transitions" | "marks" | "wholeNote" | "effects" | "addedScenes";

/** Cụm danh từ đi sau số đếm: "2 cảnh cần đổi hoặc bỏ". */
export const PENDING_LABELS: Record<PendingKind, string> = {
  sceneChanges: "cảnh cần đổi hoặc bỏ",
  sceneNotes: "góp ý cho cảnh",
  textEdits: "chỗ sửa chữ",
  transitions: "chuyển cảnh đã đổi",
  marks: "ghi chú khi xem",
  wholeNote: "góp ý chung",
  effects: "hiệu ứng thêm",
  addedScenes: "cảnh thêm mới",
};

const PENDING_ORDER: readonly PendingKind[] = [
  "sceneChanges", "sceneNotes", "textEdits", "transitions", "marks", "wholeNote", "effects", "addedScenes",
];

/* ---------- Kiểu ---------- */

/** Luật chuyển cảnh mạnh do server trả (SOFT_TRANSITIONS và MAX_STRONG_TRANSITIONS của effects.py). */
export interface TransitionRules {
  softTransitions: readonly string[];
  maxStrong: number;
}

/** Số phần của "phần khác": cảnh không thuộc phần nào của kế hoạch. */
export const NO_PART = -1;

export interface ClipBase {
  index: number;
  sceneId: string;
  /** Chỉ số phần (beat) theo kế hoạch, hoặc NO_PART. */
  part: number;
  transitionOut: string;
  timelineInMs: number;
  durationMs: number;
}

export interface SceneDecision {
  verdict: Verdict;
  reasonCodes: string[];
  note: string;
}

export interface PartInfo {
  label: string;
  /** Chỉ số phần (beat) hoặc NO_PART; null là mục "Tất cả". */
  part: number | null;
  role: string | null;
  total: number;
  /** Số cảnh chưa xem (chủ chưa bấm Hợp/Đổi/Bỏ). */
  left: number;
  /** Số cảnh "cần xem": AI lưu ý VÀ chủ chưa đánh dấu. Một định nghĩa duy nhất, xem `reviewCounts`. */
  review: number;
  /** Xong phần: có cảnh và MỌI cảnh đã được chủ đánh dấu (left = 0). Chỉ khi đó mới hiện dấu ✓. */
  done: boolean;
}

export interface EditorState {
  rules: TransitionRules | null;
  clips: ClipBase[];
  /** Chữ gốc của từng dòng chữ, để biết dòng nào đã sửa. */
  overlayTexts: string[];
  /** Cảnh "AI báo": cần người xem (chỉ số cảnh). */
  flagged: number[];
  /** Phần của kế hoạch: nhãn đã đánh số (Món ăn, Món ăn 2). */
  partLabels: { part: number; role: string; label: string }[];
  decisions: Record<number, SceneDecision>;
  transitionEdits: Record<number, string>;
  textEdits: Record<number, string>;
  marks: { at_ms: number; clip_index: number; text: string }[];
  wholeNote: string;
  effectEdits: string[];
  addedScenes: string[];
  selectedIndex: number;
  filterPart: number | null;
  onlyNeedsReview: boolean;
  watched: boolean;
  sent: boolean;
}

export interface EditorSceneView {
  index: number;
  sceneId: string;
  part: number;
  verdict: Verdict;
  reasonCodes: string[];
  note: string;
  flagged: boolean;
  /** "Cần xem": AI báo và chủ chưa đánh dấu Hợp/Đổi/Bỏ. Đánh dấu xong thì rời nhóm. */
  needsReview: boolean;
  /** Chuyển cảnh sang cảnh sau, đã tính phần sửa. */
  transitionOut: string;
  transitionChanged: boolean;
  timelineInMs: number;
  durationMs: number;
}

export interface CreateOptions {
  rules?: TransitionRules | null;
  flagged?: readonly number[];
}

/* ---------- Dựng trạng thái ---------- */

const NONE: SceneDecision = { verdict: "chua", reasonCodes: [], note: "" };

function readClips(detail: Pick<EditorTimelineDetail, "data" | "validation_report">): {
  clips: ClipBase[];
  partLabels: EditorState["partLabels"];
} {
  const videos = detail.data?.tracks?.video ?? [];
  const beats = readTimelineBeats(detail);
  const roleCount = new Map<string, number>();
  const partLabels = beats.map((beat, part) => {
    const nth = (roleCount.get(beat.role) ?? 0) + 1;
    roleCount.set(beat.role, nth);
    const base: string = BEAT_ROLE_LABELS[beat.role] ?? OTHER_PART_LABEL;
    return { part, role: beat.role, label: nth > 1 ? `${base} ${nth}` : base };
  });
  // Mỗi cảnh về phần đầu tiên (từ phần của cảnh trước trở đi) có mã cảnh đó; không có thì thử từ đầu.
  let from = 0;
  const clips = videos.map((video, index): ClipBase => {
    let part = beats.findIndex((beat, at) => at >= from && beat.sceneIds.includes(video.scene_id));
    if (part < 0) part = beats.findIndex((beat) => beat.sceneIds.includes(video.scene_id));
    if (part >= 0) from = part;
    return {
      index,
      sceneId: video.scene_id,
      part: part < 0 ? NO_PART : part,
      transitionOut: video.transition_out,
      timelineInMs: video.timeline_in_ms,
      durationMs: video.source_out_ms - video.source_in_ms,
    };
  });
  return { clips, partLabels };
}

/** Chuyển cảnh sang cảnh sau của từng cảnh, theo thứ tự (cảnh cuối cùng cũng có một giá trị, luôn là cắt). */
export const detailTransitions = (detail: Pick<EditorTimelineDetail, "data">): string[] =>
  (detail.data?.tracks?.video ?? []).map((video) => video.transition_out);

const overlayTextsOf = (detail: Pick<EditorTimelineDetail, "data">): string[] =>
  (detail.data?.tracks?.text ?? []).map((overlay) => overlay.text);

export function createEditorState(detail: EditorTimelineDetail, options: CreateOptions = {}): EditorState {
  const { clips, partLabels } = readClips(detail);
  return {
    rules: options.rules ?? null,
    clips,
    overlayTexts: overlayTextsOf(detail),
    flagged: [...new Set(options.flagged ?? [])].filter((index) => index >= 0 && index < clips.length).sort((a, b) => a - b),
    partLabels,
    decisions: {},
    transitionEdits: {},
    textEdits: {},
    marks: [],
    wholeNote: "",
    effectEdits: [],
    addedScenes: [],
    selectedIndex: 0,
    filterPart: null,
    onlyNeedsReview: false,
    watched: false,
    sent: false,
  };
}

/* ---------- Chọn / đọc ---------- */

const decisionOf = (state: EditorState, index: number): SceneDecision => state.decisions[index] ?? NONE;
const hasScene = (state: EditorState, index: number): boolean => Number.isInteger(index) && index >= 0 && index < state.clips.length;
const isFlagged = (state: EditorState, index: number): boolean => state.flagged.includes(index);
/** Cảnh chưa được chủ đánh dấu Hợp/Đổi/Bỏ (cùng số với nút "Duyệt hết cảnh còn lại (n)"). */
const isUnmarked = (state: EditorState, index: number): boolean => decisionOf(state, index).verdict === "chua";
/** MỘT định nghĩa "cần xem": cảnh AI lưu ý và chủ CHƯA đánh dấu Hợp/Đổi/Bỏ. */
const needsReviewAt = (state: EditorState, index: number): boolean => isFlagged(state, index) && isUnmarked(state, index);

export interface ReviewCounts {
  total: number;
  /** Theo chỉ số phần (kể cả NO_PART); phần không có cảnh cần xem thì không có mục. */
  byPart: ReadonlyMap<number, number>;
}

/**
 * MỘT hàm đếm "cần xem", dùng cho cả ô lọc "Chỉ hiện cảnh cần xem (n)" lẫn huy hiệu từng phần,
 * nên tổng huy hiệu các phần luôn bằng số ở ô lọc. Không phụ thuộc phần đang lọc.
 */
export function reviewCounts(state: EditorState): ReviewCounts {
  const byPart = new Map<number, number>();
  let total = 0;
  for (const clip of state.clips) {
    if (!needsReviewAt(state, clip.index)) continue;
    total += 1;
    byPart.set(clip.part, (byPart.get(clip.part) ?? 0) + 1);
  }
  return { total, byPart };
}

const transitionOf = (state: EditorState, index: number): string => state.transitionEdits[index] ?? state.clips[index].transitionOut;

export function sceneViews(state: EditorState): EditorSceneView[] {
  return state.clips.map((clip) => {
    const decision = decisionOf(state, clip.index);
    const flagged = isFlagged(state, clip.index);
    return {
      index: clip.index,
      sceneId: clip.sceneId,
      part: clip.part,
      verdict: decision.verdict,
      reasonCodes: decision.reasonCodes,
      note: decision.note,
      flagged,
      needsReview: needsReviewAt(state, clip.index),
      transitionOut: transitionOf(state, clip.index),
      transitionChanged: clip.index in state.transitionEdits,
      timelineInMs: clip.timelineInMs,
      durationMs: clip.durationMs,
    };
  });
}

const inPart = (state: EditorState, index: number): boolean =>
  state.filterPart === null || state.clips[index].part === state.filterPart;

/**
 * Cảnh nào được hiện. Lọc phần: chỉ cảnh của phần. "Chỉ cần xem": đúng các cảnh cần xem (AI báo, chủ chưa đánh dấu)
 * và cảnh đang chọn (để không biến mất dưới tay người dùng); cảnh đánh dấu xong rời nhóm.
 */
export function isVisible(state: EditorState, index: number): boolean {
  if (!hasScene(state, index) || !inPart(state, index)) return false;
  if (!state.onlyNeedsReview) return true;
  return needsReviewAt(state, index) || index === state.selectedIndex;
}

export function visibleIndexes(state: EditorState): number[] {
  return state.clips.map((clip) => clip.index).filter((index) => isVisible(state, index));
}

export function partList(state: EditorState): PartInfo[] {
  const review = reviewCounts(state);
  const entry = (part: number | null, label: string, role: string | null): PartInfo => {
    const own = state.clips.filter((clip) => part === null || clip.part === part);
    const left = own.filter((clip) => isUnmarked(state, clip.index)).length;
    return {
      label,
      part,
      role,
      total: own.length,
      left,
      review: part === null ? review.total : (review.byPart.get(part) ?? 0),
      done: own.length > 0 && left === 0,
    };
  };
  const parts = [entry(null, ALL_PARTS_LABEL, null)];
  for (const info of state.partLabels) {
    if (state.clips.some((clip) => clip.part === info.part)) parts.push(entry(info.part, info.label, info.role));
  }
  if (state.clips.some((clip) => clip.part === NO_PART)) parts.push(entry(NO_PART, OTHER_PART_LABEL, null));
  return parts;
}

/** Cảnh đang phát ở mốc `ms` của video: kẹp vào 0..cảnh cuối. Không có cảnh thì 0. */
export function clipIndexAtMs(clips: readonly Pick<ClipBase, "timelineInMs" | "durationMs">[], ms: number): number {
  let found = 0;
  clips.forEach((clip, index) => {
    if (ms >= clip.timelineInMs) found = index;
  });
  return found;
}

/* ---------- Chuyển cảnh mạnh (luật của server) ---------- */

export interface StrongStatus {
  used: number;
  max: number;
  atLimit: boolean;
  overLimit: boolean;
}

/** Cảnh cuối luôn "cắt" do server ép, nên không tính. */
function countStrong(state: EditorState, rules: TransitionRules, override?: { index: number; transition: string }): number {
  let used = 0;
  for (let index = 0; index < state.clips.length - 1; index += 1) {
    const transition = override && override.index === index ? override.transition : transitionOf(state, index);
    if (!rules.softTransitions.includes(transition)) used += 1;
  }
  return used;
}

export function strongTransitionStatus(state: EditorState): StrongStatus | null {
  if (!state.rules) return null;
  const used = countStrong(state, state.rules);
  const max = state.rules.maxStrong;
  return { used, max, atLimit: used >= max, overLimit: used > max };
}

export interface TransitionPreview {
  used: number;
  max: number;
  exceedsLimit: boolean;
}

/** Số chuyển cảnh mạnh NẾU đổi cảnh `index` sang `transition`. Không đổi trạng thái. Null: không có luật, hoặc cảnh cuối. */
export function previewTransition(state: EditorState, index: number, transition: string): TransitionPreview | null {
  if (!state.rules || !hasScene(state, index) || index >= state.clips.length - 1) return null;
  const used = countStrong(state, state.rules, { index, transition });
  return { used, max: state.rules.maxStrong, exceedsLimit: used > state.rules.maxStrong };
}

/* ---------- Bộ đếm chờ gửi, hướng dẫn, gửi ---------- */

export interface PendingCounts extends Record<PendingKind, number> {
  total: number;
}

export function pendingCounts(state: EditorState): PendingCounts {
  const decisions = state.clips.map((clip) => decisionOf(state, clip.index));
  const counts: Record<PendingKind, number> = {
    sceneChanges: decisions.filter((decision) => decision.verdict === "doi" || decision.verdict === "bo").length,
    sceneNotes: decisions.filter((decision) => decision.note.trim() !== "").length,
    textEdits: Object.keys(state.textEdits).length,
    transitions: Object.keys(state.transitionEdits).length,
    marks: state.marks.length,
    wholeNote: state.wholeNote.trim() !== "" ? 1 : 0,
    effects: state.effectEdits.length,
    addedScenes: state.addedScenes.length,
  };
  return { ...counts, total: PENDING_ORDER.reduce((sum, kind) => sum + counts[kind], 0) };
}

/** "2 cảnh cần đổi hoặc bỏ, 1 chuyển cảnh đã đổi"; chuỗi rỗng khi chưa có gì. */
export function pendingSummary(state: EditorState): string {
  const counts = pendingCounts(state);
  return PENDING_ORDER.filter((kind) => counts[kind] > 0)
    .map((kind) => `${counts[kind]} ${PENDING_LABELS[kind]}`)
    .join(", ");
}

export function sendLabel(state: EditorState): string {
  const { total } = pendingCounts(state);
  return total > 0 ? `${SEND_LABEL} (${total})` : SEND_LABEL;
}

/**
 * Bước hướng dẫn 1..3, tính từ trạng thái thật (H3): chưa có góp ý → 1; có góp ý chờ gửi hoặc đã gửi (revise đang chạy/xong) → 2;
 * đã có bản dựng (hasBuild: có bản xem thử hoặc bản duyệt) và không có góp ý chờ → 3.
 */
export function guideStep(state: EditorState, hasBuild = false): 1 | 2 | 3 {
  if (state.sent || pendingCounts(state).total > 0) return 2;
  return hasBuild ? 3 : 1;
}

/**
 * Nội dung `POST /timelines/{id}/revise-batch`. Cảnh chưa xem mà có ghi chú đi với verdict null kèm ghi chú
 * (không coi là "hợp", server không ghim cảnh đó). Chuyển cảnh đã đổi KHÔNG nằm ở đây: chúng áp ngay qua
 * `PATCH .../edit`, rồi nơi gọi bắn `transitionsApplied` (hoặc `serverNormalized`) để bộ đếm về 0.
 */
export function toReviseBatch(state: EditorState): ReviseBatchIn {
  const scene_reviews: SceneReview[] = [];
  for (const clip of state.clips) {
    const decision = decisionOf(state, clip.index);
    const note = decision.note.trim();
    if (decision.verdict === "chua" && note === "") continue;
    scene_reviews.push({
      clip_index: clip.index,
      verdict: decision.verdict === "chua" ? null : decision.verdict,
      reason_codes: [...decision.reasonCodes],
      note: note === "" ? null : note,
    });
  }
  const whole = state.wholeNote.trim();
  return {
    scene_reviews,
    text_edits: Object.entries(state.textEdits)
      .map(([index, text]) => ({ index: Number(index), text }))
      .sort((a, b) => a.index - b.index),
    marks: state.marks.map((mark) => ({ ...mark })),
    whole_note: whole === "" ? null : whole,
  };
}

/* ---------- Hành động ---------- */

export type EditorAction =
  | { type: "select"; index: number }
  | { type: "selectNeighbor"; delta: 1 | -1 }
  | { type: "setVerdict"; index: number; verdict: Verdict; reasonCodes?: string[] }
  | { type: "toggleReason"; index: number; code: string }
  | { type: "setNote"; index: number; note: string }
  | { type: "approveRemaining" }
  | { type: "setPart"; part: number | null }
  | { type: "setOnlyNeedsReview"; on: boolean }
  | { type: "setTransition"; index: number; transition: string }
  | { type: "setTextEdit"; overlayIndex: number; text: string }
  | { type: "addMark"; atMs: number; text: string }
  | { type: "removeMark"; position: number }
  | { type: "setMarkText"; position: number; text: string }
  | { type: "setWholeNote"; note: string }
  | { type: "noteEffectEdit"; key: string }
  | { type: "noteSceneAdded"; sceneId: string }
  | { type: "markWatched" }
  | { type: "markSent" }
  | { type: "serverNormalized"; detail: EditorTimelineDetail }
  /**
   * Sau `PATCH .../edit` (insert_scene): một cảnh mới nằm ở `index` trong bản server trả. Dời quyết định, dấu "AI báo" và mốc
   * góp ý của các cảnh từ `index` trở đi lên một chỗ, nhận bản chuẩn hoá, chọn cảnh mới và ghi nhớ nó là cảnh thêm.
   */
  | { type: "sceneInserted"; index: number; sceneId: string; detail: EditorTimelineDetail }
  /**
   * Sau `PATCH .../edit` (set_transition). Có `detail` (bản server trả): mốc so sánh vẫn là đầu phiên, chuyển cảnh khác đầu phiên thì
   * đánh dấu "đã đổi". Không có `detail`: coi các chuyển cảnh đang chờ là đã áp dụng, giữ giá trị mới và đưa bộ đếm về 0.
   */
  | { type: "transitionsApplied"; detail?: EditorTimelineDetail };

const withDecision = (state: EditorState, index: number, patch: Partial<SceneDecision>): EditorState => ({
  ...state,
  decisions: { ...state.decisions, [index]: { ...decisionOf(state, index), ...patch } },
});

export function editorReducer(state: EditorState, action: EditorAction): EditorState {
  switch (action.type) {
    case "select":
      return hasScene(state, action.index) ? { ...state, selectedIndex: action.index } : state;
    case "selectNeighbor": {
      const visible = visibleIndexes(state);
      const at = visible.indexOf(state.selectedIndex);
      const next = visible[at + action.delta];
      if (at < 0 || next === undefined) return state;
      return { ...state, selectedIndex: next };
    }
    case "setVerdict": {
      if (!hasScene(state, action.index)) return state;
      const reasonCodes = action.verdict === "hop" || action.verdict === "chua" ? [] : [...new Set(action.reasonCodes ?? decisionOf(state, action.index).reasonCodes)];
      return withDecision(state, action.index, { verdict: action.verdict, reasonCodes });
    }
    case "toggleReason": {
      if (!hasScene(state, action.index)) return state;
      const current = decisionOf(state, action.index).reasonCodes;
      const reasonCodes = current.includes(action.code) ? current.filter((code) => code !== action.code) : [...current, action.code];
      return withDecision(state, action.index, { reasonCodes });
    }
    case "setNote":
      return hasScene(state, action.index) ? withDecision(state, action.index, { note: action.note }) : state;
    case "approveRemaining": {
      const decisions = { ...state.decisions };
      for (const clip of state.clips) {
        if (inPart(state, clip.index) && isUnmarked(state, clip.index)) {
          decisions[clip.index] = { ...decisionOf(state, clip.index), verdict: "hop", reasonCodes: [] };
        }
      }
      return { ...state, decisions };
    }
    case "setPart": {
      const next = { ...state, filterPart: action.part };
      if (inPart(next, next.selectedIndex)) return next;
      const first = next.clips.find((clip) => inPart(next, clip.index));
      return first ? { ...next, selectedIndex: first.index } : next;
    }
    case "setOnlyNeedsReview":
      return { ...state, onlyNeedsReview: action.on };
    case "setTransition": {
      if (!hasScene(state, action.index) || action.index >= state.clips.length - 1) return state;
      const edits = { ...state.transitionEdits };
      if (action.transition === state.clips[action.index].transitionOut) delete edits[action.index];
      else edits[action.index] = action.transition;
      return { ...state, transitionEdits: edits };
    }
    case "setTextEdit": {
      if (!Number.isInteger(action.overlayIndex) || action.overlayIndex < 0 || action.overlayIndex >= state.overlayTexts.length) return state;
      const edits = { ...state.textEdits };
      if (action.text === state.overlayTexts[action.overlayIndex]) delete edits[action.overlayIndex];
      else edits[action.overlayIndex] = action.text;
      return { ...state, textEdits: edits };
    }
    case "addMark": {
      const text = action.text.trim();
      if (text === "") return state;
      const mark = { at_ms: action.atMs, clip_index: clipIndexAtMs(state.clips, action.atMs), text };
      return { ...state, marks: [...state.marks, mark] };
    }
    case "setMarkText": {
      const text = action.text.trim();
      const mark = state.marks[action.position];
      if (text === "" || !mark) return state;
      return { ...state, marks: state.marks.map((other, position) => (position === action.position ? { ...mark, text } : other)) };
    }
    case "removeMark":
      return { ...state, marks: state.marks.filter((_, position) => position !== action.position) };
    case "setWholeNote":
      return { ...state, wholeNote: action.note };
    case "noteEffectEdit":
      return state.effectEdits.includes(action.key) ? state : { ...state, effectEdits: [...state.effectEdits, action.key] };
    case "noteSceneAdded":
      return { ...state, addedScenes: [...state.addedScenes, action.sceneId] };
    case "sceneInserted": {
      const shift = (at: number) => (at >= action.index ? at + 1 : at);
      const shifted: EditorState = {
        ...state,
        decisions: Object.fromEntries(Object.entries(state.decisions).map(([at, decision]) => [shift(Number(at)), decision])),
        flagged: state.flagged.map(shift),
        marks: state.marks.map((mark) => ({ ...mark, clip_index: shift(mark.clip_index) })),
      };
      const next = editorReducer(shifted, { type: "serverNormalized", detail: action.detail });
      return {
        ...next,
        selectedIndex: Math.min(action.index, Math.max(0, next.clips.length - 1)),
        addedScenes: [...next.addedScenes, action.sceneId],
      };
    }
    case "markWatched":
      return { ...state, watched: true };
    case "markSent":
      return { ...state, sent: true };
    case "transitionsApplied": {
      if (!action.detail) {
        const edits = Object.entries(state.transitionEdits);
        if (edits.length === 0) return state;
        const clips = state.clips.map((clip) => (clip.index in state.transitionEdits ? { ...clip, transitionOut: state.transitionEdits[clip.index] } : clip));
        return { ...state, clips, transitionEdits: {} };
      }
      const after = detailTransitions(action.detail);
      if (after.length !== state.clips.length) return editorReducer(state, { type: "serverNormalized", detail: action.detail });
      // Mốc so sánh vẫn là đầu phiên: trả về giá trị cũ (hoàn tác) thì dấu "đã đổi" tự mất. Cảnh cuối luôn là cắt, không tính.
      const edits: Record<number, string> = {};
      after.forEach((transition, index) => {
        if (index < after.length - 1 && transition !== state.clips[index].transitionOut) edits[index] = transition;
      });
      return { ...state, transitionEdits: edits };
    }
    case "serverNormalized": {
      const { clips, partLabels } = readClips(action.detail);
      const overlayTexts = overlayTextsOf(action.detail);
      const textEdits = Object.fromEntries(
        Object.entries(state.textEdits).filter(([index, text]) => Number(index) < overlayTexts.length && overlayTexts[Number(index)] !== text)
      );
      const decisions = Object.fromEntries(Object.entries(state.decisions).filter(([index]) => Number(index) < clips.length));
      return {
        ...state,
        clips,
        partLabels,
        overlayTexts,
        decisions,
        textEdits,
        transitionEdits: {},
        flagged: state.flagged.filter((index) => index < clips.length),
        selectedIndex: Math.min(state.selectedIndex, Math.max(0, clips.length - 1)),
      };
    }
  }
}
