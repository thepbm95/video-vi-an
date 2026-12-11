/**
 * Mô hình thuần của panel chữ (giai đoạn B, task U5): không React, không DOM, không gọi mạng.
 *
 * Giữ bản làm việc của các dòng chữ trên video (`tracks.text`): chọn, gõ chữ, vị trí/cỡ/xoay, kiểu chữ (`look`),
 * màu nhấn (`accent`), kiểu hiện (`animation`), thêm, xoá. Chữ CŨ không có `placement`: điểm xuất phát lấy từ vị trí
 * cũ (`position` top/middle/bottom = POSITION_ANCHORS của backend); placement chỉ được ghi khi người dùng kéo,
 * đổi cỡ hoặc xoay lần đầu. Khoá mới rỗng thì bị nén khỏi dữ liệu gửi đi (giữ nguyên dạng JSON cũ).
 *
 * Danh sách kiểu chữ, màu nhấn, kiểu hiện KHÔNG nằm ở đây: do nơi gọi đưa vào (`TextOptions`).
 *
 * U13: bản chữ đang sửa được so với bản máy chủ và lưu bằng `overlaySync.ts` + `overlayApi.ts` (PATCH /overlays của G3, /edit của E1).
 */
import {
  type EditorTextOverlay,
  type Placement,
  type TextAnimation,
  type TextOption,
  type TextPosition,
  type TextStyleRole,
} from "../editorFixtures.types";
import { FRAME_HEIGHT, clampPlacement } from "../stage/stageGeometry";
import type { StageItem } from "../stage/Stage";

/* ---------- Hằng ---------- */

const round3 = (value: number): number => Math.round(value * 1000) / 1000;

/** POSITION_ANCHORS của backend (rendering/subtitles.py): top 300, middle 960, bottom 1340 trên khung 1920. */
export const LEGACY_POSITION_Y: Record<TextPosition, number> = {
  top: round3(300 / FRAME_HEIGHT),
  middle: round3(960 / FRAME_HEIGHT),
  bottom: round3(1340 / FRAME_HEIGHT),
};

/** Không có `position`: vị trí mặc định của vai chữ (STYLES của backend: mở đầu 300, thân 1340, kêu gọi 1400). */
const STYLE_DEFAULT_Y: Record<TextStyleRole, number> = {
  hook_primary: LEGACY_POSITION_Y.top,
  body: LEGACY_POSITION_Y.bottom,
  cta: round3(1400 / FRAME_HEIGHT),
};

/** Cỡ chữ gốc để xem trước trên sân khấu 380 rộng (chỉ để xem; cỡ thật do bộ dựng tính). */
const PREVIEW_BASE_PX: Record<TextStyleRole, number> = { hook_primary: 28, body: 22, cta: 24 };

/** Chữ trên hình dài tối đa 120 ký tự (TextOverlay.text của backend). */
export const MAX_OVERLAY_CHARS = 120;
export const NEW_TEXT = "Chữ mới";
export const BLANK_STAGE_LABEL = "Chữ trống";
export const NO_REVEAL_ID = "none";
export const NO_REVEAL_LABEL = "Hiện ngay";
export const HOOK_MOVED_NOTE = "Chữ đã dời chỗ nên dùng kiểu bật lên";

const NEW_OVERLAY_MS = 2500;
const MIN_OVERLAY_MS = 1000;

/* ---------- Kiểu ---------- */

export interface TextState {
  /** Bản đang sửa. */
  overlays: EditorTextOverlay[];
  /** Bản máy chủ đang giữ (mốc để biết đã sửa chưa). */
  original: EditorTextOverlay[];
  selected: number | null;
}

export type TextAction =
  | { type: "select"; index: number | null }
  | { type: "setText"; index: number; text: string }
  | { type: "setPlacement"; index: number; placement: Placement }
  | { type: "patchPlacement"; index: number; patch: Partial<Placement> }
  | { type: "clearPlacement"; index: number }
  | { type: "setLook"; index: number; look: string | null }
  | { type: "setAccent"; index: number; accent: string | null }
  | { type: "setAnimation"; index: number; animation: TextAnimation }
  | { type: "setHighlight"; index: number; phrase: string }
  | { type: "add"; startMs: number; endMs: number }
  | { type: "remove"; index: number }
  | { type: "hookSaved"; text: string; server: EditorTextOverlay | null };

/* ---------- Đọc ---------- */

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const STYLES: readonly TextStyleRole[] = ["hook_primary", "body", "cta"];
const POSITIONS: readonly TextPosition[] = ["top", "middle", "bottom"];

const readPlacement = (value: unknown): Placement | undefined => {
  if (!isRecord(value)) return undefined;
  const { x, y, scale, rotation } = value;
  if ([x, y, scale, rotation].some((n) => typeof n !== "number" || !Number.isFinite(n))) return undefined;
  return { x: x as number, y: y as number, scale: scale as number, rotation: rotation as number };
};

/** Đọc `tracks.text` từ dữ liệu không có kiểu của máy chủ; dòng hỏng bị bỏ. */
export function readEditorOverlays(detail: { data: unknown }): EditorTextOverlay[] {
  const tracks = isRecord(detail.data) && isRecord(detail.data.tracks) ? detail.data.tracks : null;
  const list = tracks && Array.isArray(tracks.text) ? tracks.text : [];
  const out: EditorTextOverlay[] = [];
  for (const raw of list) {
    if (!isRecord(raw)) continue;
    if (typeof raw.text !== "string" || typeof raw.start_ms !== "number" || typeof raw.end_ms !== "number") continue;
    if (!STYLES.includes(raw.style as TextStyleRole)) continue;
    const overlay: EditorTextOverlay = { text: raw.text, start_ms: raw.start_ms, end_ms: raw.end_ms, style: raw.style as TextStyleRole };
    if (POSITIONS.includes(raw.position as TextPosition) || raw.position === null) overlay.position = raw.position as TextPosition | null;
    if (typeof raw.animation === "string") overlay.animation = raw.animation as TextAnimation;
    if (typeof raw.highlight_text === "string" || raw.highlight_text === null) overlay.highlight_text = raw.highlight_text;
    const placement = readPlacement(raw.placement);
    if (placement) overlay.placement = placement;
    if (typeof raw.look === "string" || raw.look === null) overlay.look = raw.look;
    if (typeof raw.accent === "string" || raw.accent === null) overlay.accent = raw.accent;
    out.push(overlay);
  }
  return out;
}

/** Chữ mở đầu theo luật của máy chủ (planning.py): vai hook_primary bắt đầu ở 0 ms. */
export const isHookOverlay = (overlay: Pick<EditorTextOverlay, "style" | "start_ms">): boolean =>
  overlay.style === "hook_primary" && overlay.start_ms === 0;

export const hookIndex = (overlays: readonly Pick<EditorTextOverlay, "style" | "start_ms">[]): number =>
  overlays.findIndex(isHookOverlay);

/** Vị trí đang dùng để vẽ: placement đã ghi, hoặc điểm xuất phát từ vị trí cũ. */
export function placementOf(overlay: EditorTextOverlay): Placement {
  if (overlay.placement) return clampPlacement(overlay.placement);
  const y = overlay.position ? LEGACY_POSITION_Y[overlay.position] : STYLE_DEFAULT_Y[overlay.style];
  return { x: 0.5, y, scale: 1, rotation: 0 };
}

/** Dòng nhắc cho chữ mở đầu đã dời chỗ (bộ dựng hạ kiểu "phóng mạnh" về "bật lên"); null khi không cần. */
export function hookMovedNote(overlay: EditorTextOverlay): string | null {
  return isHookOverlay(overlay) && overlay.placement ? HOOK_MOVED_NOTE : null;
}

export const stageIdOf = (index: number): string => `t${index}`;

export function stageItemIndex(id: string): number | null {
  const match = /^t(\d+)$/.exec(id);
  return match ? Number(match[1]) : null;
}

/** Chữ nào đang hiện ở giờ nào: đưa vào sân khấu và danh sách. Không có gì để lọc thì hiện hết (như trước). */
export interface VisibleWindow {
  /** Mốc đang xem của video (ms). */
  currentMs?: number;
  /** Đang phát: lọc theo mốc xem dù có cảnh đang chọn. */
  playing?: boolean;
  /** Cảnh đang chọn: khi không phát, hiện chữ nằm trong khoảng của cảnh (ms). */
  sceneRange?: { startMs: number; endMs: number } | null;
}

/** Thứ tự (gốc) của các chữ đang hiện; null = không lọc, hiện hết. */
export function visibleOverlayIndexes(overlays: readonly EditorTextOverlay[], window: VisibleWindow): number[] | null {
  const range = !window.playing && window.sceneRange ? window.sceneRange : null;
  const at = typeof window.currentMs === "number" && Number.isFinite(window.currentMs) ? window.currentMs : null;
  if (!range && at === null) return null;
  return overlays.flatMap((overlay, index) => {
    const shown = range ? overlay.start_ms < range.endMs && overlay.end_ms > range.startMs : overlay.start_ms <= (at as number) && (at as number) < overlay.end_ms;
    return shown ? [index] : [];
  });
}

export function isOverlayVisible(overlays: readonly EditorTextOverlay[], window: VisibleWindow, index: number): boolean {
  const shown = visibleOverlayIndexes(overlays, window);
  return shown === null || shown.includes(index);
}

/** Chữ vẽ trên sân khấu: chỉ chữ đang hiện; mã vẫn là t<thứ tự gốc> nên chọn, kéo, sửa không lệch. */
export function stageItems(state: TextState, window: VisibleWindow = {}): StageItem[] {
  const shown = visibleOverlayIndexes(state.overlays, window);
  return state.overlays.flatMap((overlay, index) =>
    shown !== null && !shown.includes(index)
      ? []
      : [
          {
            id: stageIdOf(index),
            kind: "text" as const,
            label: overlay.text.trim() === "" ? BLANK_STAGE_LABEL : overlay.text,
            placement: placementOf(overlay),
            baseSizePx: PREVIEW_BASE_PX[overlay.style],
          },
        ]
  );
}

/** Chữ nào đang để trống (máy chủ không nhận chữ rỗng). */
export const blankIndexes = (state: TextState): number[] =>
  state.overlays.flatMap((overlay, index) => (overlay.text.trim() === "" ? [index] : []));

/** Dạng gửi đi: khoá mới (placement, look, accent) rỗng thì bỏ, để JSON cũ giữ nguyên. */
export function compactOverlay(overlay: EditorTextOverlay): EditorTextOverlay {
  const copy: EditorTextOverlay = { ...overlay };
  if (copy.placement == null) delete copy.placement;
  if (copy.look == null) delete copy.look;
  if (copy.accent == null) delete copy.accent;
  return copy;
}

export const toOverlaysPayload = (state: TextState): EditorTextOverlay[] => state.overlays.map(compactOverlay);

const signature = (overlays: readonly EditorTextOverlay[]): string => JSON.stringify(overlays.map(compactOverlay));

export const hasChanges = (state: TextState): boolean => signature(state.overlays) !== signature(state.original);

/** Chữ mở đầu đã gõ khác bản máy chủ giữ (cần bấm lưu qua đường sửa chữ có sẵn). */
export function hookNeedsSave(state: TextState): boolean {
  const at = hookIndex(state.overlays);
  const saved = hookIndex(state.original);
  if (at < 0 || saved < 0) return false;
  return state.overlays[at].text.trim() !== state.original[saved].text.trim();
}

/** Thêm chữ mới: bắt đầu tại mốc hiện tại, dài 2,5 giây, không vượt hết video. */
export function newOverlayRange(currentMs: number, totalMs: number): { startMs: number; endMs: number } {
  const total = Math.max(0, Number.isFinite(totalMs) ? totalMs : 0);
  const start = Math.min(Math.max(0, Number.isFinite(currentMs) ? currentMs : 0), Math.max(0, total - MIN_OVERLAY_MS));
  const end = Math.max(start + MIN_OVERLAY_MS, Math.min(start + NEW_OVERLAY_MS, total));
  return { startMs: Math.round(start), endMs: Math.round(end) };
}

/** 'Hiện ngay' rồi từng kiểu hiện của bảng nhãn đã cho (bảng nhãn đồng bộ với máy chủ, không ghi cứng ở đây). */
export function revealOptionsFromLabels(labels: Readonly<Record<string, string>>): TextOption[] {
  return [{ id: NO_REVEAL_ID, label: NO_REVEAL_LABEL }, ...Object.entries(labels).map(([id, label]) => ({ id, label }))];
}

/* ---------- Dựng và đổi ---------- */

export function createTextState(overlays: readonly EditorTextOverlay[]): TextState {
  return {
    overlays: overlays.map((overlay) => ({ ...overlay })),
    original: overlays.map((overlay) => ({ ...overlay })),
    selected: null,
  };
}

const hasIndex = (state: TextState, index: number): boolean =>
  Number.isInteger(index) && index >= 0 && index < state.overlays.length;

/** "Tô nổi" cần một cụm từ có thật trong chữ; kiểu khác (trừ "khối màu quét") không mang cụm từ. */
function normalizeHighlight(overlay: EditorTextOverlay): EditorTextOverlay {
  if (overlay.animation === "highlight") {
    if (overlay.highlight_text && overlay.text.includes(overlay.highlight_text)) return overlay;
    const first = overlay.text.trim().split(/\s+/)[0] ?? "";
    return { ...overlay, highlight_text: first === "" ? null : first };
  }
  if (overlay.animation !== "marker" && "highlight_text" in overlay) {
    const { highlight_text: _dropped, ...rest } = overlay;
    void _dropped;
    return rest;
  }
  return overlay;
}

const withOverlay = (state: TextState, index: number, next: EditorTextOverlay): TextState => ({
  ...state,
  overlays: state.overlays.map((overlay, at) => (at === index ? next : overlay)),
});

export function textReducer(state: TextState, action: TextAction): TextState {
  switch (action.type) {
    case "select":
      if (action.index === null) return { ...state, selected: null };
      return hasIndex(state, action.index) ? { ...state, selected: action.index } : state;
    case "setText": {
      if (!hasIndex(state, action.index)) return state;
      return withOverlay(state, action.index, normalizeHighlight({ ...state.overlays[action.index], text: action.text }));
    }
    case "setPlacement": {
      if (!hasIndex(state, action.index)) return state;
      return withOverlay(state, action.index, { ...state.overlays[action.index], placement: clampPlacement(action.placement) });
    }
    case "patchPlacement": {
      if (!hasIndex(state, action.index)) return state;
      const current = state.overlays[action.index];
      return withOverlay(state, action.index, { ...current, placement: clampPlacement({ ...placementOf(current), ...action.patch }) });
    }
    case "clearPlacement": {
      if (!hasIndex(state, action.index) || !("placement" in state.overlays[action.index])) return state;
      const { placement: _dropped, ...rest } = state.overlays[action.index];
      void _dropped;
      return withOverlay(state, action.index, rest);
    }
    case "setLook":
      return hasIndex(state, action.index) ? withOverlay(state, action.index, { ...state.overlays[action.index], look: action.look }) : state;
    case "setAccent":
      return hasIndex(state, action.index) ? withOverlay(state, action.index, { ...state.overlays[action.index], accent: action.accent }) : state;
    case "setAnimation": {
      if (!hasIndex(state, action.index)) return state;
      return withOverlay(state, action.index, normalizeHighlight({ ...state.overlays[action.index], animation: action.animation }));
    }
    case "setHighlight": {
      if (!hasIndex(state, action.index)) return state;
      const current = state.overlays[action.index];
      // Chỉ nhận cụm có thật trong chữ (máy chủ cũng chỉ nhận như vậy) và chỉ với kiểu có dùng cụm.
      if (action.phrase === "" || !current.text.includes(action.phrase)) return state;
      if (current.animation !== "highlight" && current.animation !== "marker") return state;
      return withOverlay(state, action.index, { ...current, highlight_text: action.phrase });
    }
    case "add": {
      const overlay: EditorTextOverlay = {
        text: NEW_TEXT,
        start_ms: action.startMs,
        end_ms: action.endMs,
        style: "body",
        placement: { x: 0.5, y: 0.5, scale: 1, rotation: 0 },
      };
      return { ...state, overlays: [...state.overlays, overlay], selected: state.overlays.length };
    }
    case "remove": {
      if (!hasIndex(state, action.index) || isHookOverlay(state.overlays[action.index])) return state;
      const selected = state.selected === null ? null : state.selected === action.index ? null : state.selected > action.index ? state.selected - 1 : state.selected;
      return { ...state, overlays: state.overlays.filter((_, at) => at !== action.index), selected };
    }
    case "hookSaved": {
      const at = hookIndex(state.overlays);
      if (at < 0) return state;
      const server = action.server;
      const current = state.overlays[at];
      const text = server?.text ?? action.text;
      const working = normalizeHighlight({
        ...current,
        text,
        ...(server && server.highlight_text !== undefined ? { highlight_text: server.highlight_text } : {}),
      });
      const savedAt = hookIndex(state.original);
      const original = state.original.map((overlay, index) => (index === savedAt ? (server ? { ...server } : { ...overlay, text }) : overlay));
      return { ...withOverlay(state, at, working), original };
    }
  }
}

/** Một từ của chữ (cụm không cách) kèm chỗ nó đứng trong chữ. */
export interface PhraseWord {
  word: string;
  start: number;
  end: number;
}

export const phraseWords = (text: string): PhraseWord[] =>
  Array.from(text.matchAll(/\S+/g), (match) => ({ word: match[0], start: match.index ?? 0, end: (match.index ?? 0) + match[0].length }));

/** Các từ (chỉ số đầu, cuối) nằm trong cụm đã chọn; null khi chưa có cụm hoặc cụm không còn trong chữ. */
export function phraseSpan(text: string, phrase: string | null | undefined): [number, number] | null {
  if (!phrase) return null;
  const at = text.indexOf(phrase);
  if (at < 0) return null;
  const inside = phraseWords(text).flatMap((item, index) => (item.start >= at && item.end <= at + phrase.length ? [index] : []));
  return inside.length === 0 ? null : [inside[0], inside[inside.length - 1]];
}

/**
 * Bấm một từ để chọn cụm nhấn: từ ngay trước hoặc ngay sau cụm thì nối thêm vào cụm; từ trong cụm hoặc xa cụm thì cụm là
 * chính từ đó. Cụm luôn là một đoạn liền của chữ (đúng như máy chủ đòi).
 */
export function phraseAfterClick(text: string, phrase: string | null | undefined, clicked: number): string {
  const words = phraseWords(text);
  if (clicked < 0 || clicked >= words.length) return phrase ?? "";
  const span = phraseSpan(text, phrase);
  const next = span !== null && (clicked === span[0] - 1 || clicked === span[1] + 1);
  const [low, high] = next && span !== null ? [Math.min(span[0], clicked), Math.max(span[1], clicked)] : [clicked, clicked];
  return text.slice(words[low].start, words[high].end);
}
