/**
 * Mô hình của cột trái màn biên tập: bộ chữ hiện tại, kế hoạch hình ảnh AI đã chọn cho cả video (`visual_plan` của bảng phân cảnh)
 * và danh sách gợi ý 3D / Flow. Đọc phòng thủ: mã lạ không hiện, thiếu dữ liệu thì trả null (không đoán, không bịa).
 */
import type { StoryboardOut, TimelineDetail } from "@/lib/api";
import { FONT_PACK_NAMES } from "@/features/create/storyboard/storyboardText";
import { threejsLabel } from "@/features/create/storyboard/storyboardModel";
import { TEXT_ACCENT_OPTIONS, TEXT_LOOK_OPTIONS } from "../text/textOptions";
import { FONT_DEFAULT_SUFFIX } from "./planText";

/** Mã bộ chữ mặc định của quán: video không có `font_pack` dùng bộ này (rendering/look_layout.py `DEFAULT_FONT_PACK`). */
export const DEFAULT_FONT_PACK = "vi_an";

/** Thứ tự trong danh sách chọn: bộ quán trước, rồi P1..P9 (đúng danh sách mã của máy chủ). */
export const FONT_PACK_CODES = ["vi_an", "p1", "p2", "p3", "p4", "p5", "p6", "p7", "p8", "p9"] as const;
export type FontPackCode = (typeof FONT_PACK_CODES)[number];

export interface FontOption {
  code: FontPackCode;
  label: string;
}

export const isFontPack = (code: unknown): code is FontPackCode => typeof code === "string" && (FONT_PACK_CODES as readonly string[]).includes(code);

export function fontOptions(): FontOption[] {
  return FONT_PACK_CODES.map((code) => ({
    code,
    label: code === DEFAULT_FONT_PACK ? `Bộ chữ ${FONT_PACK_NAMES[code]}${FONT_DEFAULT_SUFFIX}` : FONT_PACK_NAMES[code],
  }));
}

export const fontName = (code: FontPackCode): string => FONT_PACK_NAMES[code];

/**
 * Phông tiêu đề thật của từng bộ chữ (đúng cặp trục trong rendering/font_packs.py) để cho xem dòng chữ mẫu.
 * Tên họ phông khai ở globals.css (@font-face "VA …"; "Baloo 2" là phông của bộ quán).
 */
export const FONT_PACK_SAMPLE: Record<FontPackCode, { family: string; weight: number; variation?: string }> = {
  vi_an: { family: '"Baloo 2"', weight: 800 },
  p1: { family: '"VA Playfair"', weight: 700 },
  p2: { family: '"VA Bricolage"', weight: 800, variation: '"opsz" 96, "wdth" 100, "wght" 800' },
  p3: { family: '"VA Paytone"', weight: 400 },
  p4: { family: '"VA Playwrite"', weight: 400 },
  p5: { family: '"VA Fraunces"', weight: 800, variation: '"opsz" 96, "wght" 800, "SOFT" 0, "WONK" 0' },
  p6: { family: '"VA Phudu"', weight: 800 },
  p7: { family: '"VA Chonburi"', weight: 400 },
  p8: { family: '"VA Sigmar"', weight: 400 },
  p9: { family: '"VA Newsreader"', weight: 500, variation: '"opsz" 36, "wght" 500' },
};

/** Bộ chữ đang áp cho video: `data.font_pack`; không có (hoặc mã lạ) là bộ Vị An. */
export function currentFontPack(detail: Pick<TimelineDetail, "data">): FontPackCode {
  const code = (detail.data as { font_pack?: unknown } | null | undefined)?.font_pack;
  return isFontPack(code) ? code : DEFAULT_FONT_PACK;
}

/** Mã đề xuất của AI trong kế hoạch hình ảnh, hoặc null khi bảng không có / mã lạ. */
export function plannedFontPack(board: Pick<StoryboardOut, "visual_plan"> | null): FontPackCode | null {
  const code = board?.visual_plan?.font_pack;
  return isFontPack(code) ? code : null;
}

export function plannedLook(board: Pick<StoryboardOut, "visual_plan"> | null): string | null {
  const code = board?.visual_plan?.text_look;
  return TEXT_LOOK_OPTIONS.find((option) => option.id === code)?.label ?? null;
}

export function plannedAccent(board: Pick<StoryboardOut, "visual_plan"> | null): { label: string; color: string | null } | null {
  const code = board?.visual_plan?.accent;
  const found = TEXT_ACCENT_OPTIONS.find((option) => option.id === code);
  return found ? { label: found.label, color: found.color ?? null } : null;
}

export interface PlanSuggestion {
  key: string;
  /** Chỉ số cảnh và chỉ số gợi ý trong cảnh: đường dẫn của máy chủ khi lưu quyết định. */
  shotIndex: number;
  position: number;
  /** Số cảnh hiện cho người dùng (chỉ số + 1). */
  number: number;
  kind: "threejs" | "flow";
  /** Mã hiệu ứng 3D đúng như bảng ghi ("InkBleed"); null với gợi ý Flow. */
  code: string | null;
  /** Cảnh của gợi ý (scene_id): khớp với khối 3D theo cảnh, không theo số thứ tự (K3 vòng 2). */
  sceneId: string | null;
  label: string;
  reason: string;
  /** Máy chủ đã lưu "Dùng" cho gợi ý này. */
  used: boolean;
}

/** Mọi gợi ý của bảng phân cảnh, theo thứ tự cảnh. Gợi ý 3D hiện tên tiếng Việt; gợi ý Flow hiện đúng lời mô tả của AI. */
export function planSuggestions(board: Pick<StoryboardOut, "shots"> | null): PlanSuggestion[] {
  const items: PlanSuggestion[] = [];
  for (const shot of board?.shots ?? []) {
    (shot.suggestions ?? []).forEach((item, position) => {
      const flow = item.kind === "flow";
      items.push({
        key: `${shot.index}-${position}`,
        shotIndex: shot.index,
        position,
        number: shot.index + 1,
        kind: flow ? "flow" : "threejs",
        code: flow ? null : item.value,
        sceneId: shot.scene_id ?? null,
        label: flow ? item.value : threejsLabel(item.value),
        reason: item.reason,
        used: item.used === true,
      });
    });
  }
  return items.sort((a, b) => a.shotIndex - b.shotIndex || a.position - b.position);
}

/** Mã hiệu ứng so được với nhau: bảng phân cảnh ghi "InkBleed", khối 3D ghi "ink-bleed" (cùng một hiệu ứng). */
export const effectKey = (code: string): string => code.toLowerCase().replace(/[-_\s]/g, "");

/** Gợi ý của bảng trùng với một gợi ý trong khối 3D khi cùng cảnh (scene_id) và cùng hiệu ứng (K3 vòng 2). */
export function isSame3dAsJ3(item: PlanSuggestion, j3: readonly { scene_id?: string | null; effect: string }[]): boolean {
  if (item.kind !== "threejs" || item.code === null || item.sceneId === null) return false;
  const key = effectKey(item.code);
  return j3.some((s) => s.scene_id === item.sceneId && effectKey(s.effect) === key);
}
