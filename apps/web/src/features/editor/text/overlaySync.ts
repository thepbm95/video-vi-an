/**
 * Đưa các chỗ sửa chữ của tab "Lời & chữ" lên máy chủ (task U13, nối G3 + E1). Thuần: không React, không mạng.
 *
 * Tab chữ giữ bản làm việc riêng và chỉ báo "danh sách chữ bây giờ". Ở đây so với bản máy chủ đang giữ rồi chia việc:
 * - chữ máy chủ có mà bản làm việc không còn: `remove_text` (`PATCH /timelines/{id}/edit`);
 * - chữ mới (không khớp chữ nào của máy chủ): `add_text`;
 * - chữ còn, đã đổi nội dung / kiểu chữ / màu nhấn / vị trí: một dòng `texts[]` của `PATCH /timelines/{id}/overlays`.
 * Khớp theo thứ tự trên (giờ bắt đầu, giờ kết thúc, vai): tab chữ không cho sửa ba thứ đó. Chữ mở đầu KHÔNG gửi nội dung ở đây
 * (máy chủ chỉ nhận qua `/text`, tab chữ đã có nút lưu riêng); vị trí, kiểu chữ, màu nhấn của nó vẫn gửi.
 */
import type { components } from "@/lib/generated";
import type { EditorTextOverlay, Placement } from "../editorFixtures.types";
import { isHookOverlay } from "./textModel";

export type TextPatch = components["schemas"]["TextPatch"];

export interface AddTextOp {
  op: "add_text";
  text: string;
  start_ms: number;
  end_ms: number;
  style: "body" | "cta";
  animation: NonNullable<EditorTextOverlay["animation"]>;
  highlight_text?: string;
}

export interface RemoveTextOp {
  op: "remove_text";
  text_index: number;
}

export interface OverlayPlan {
  /** Chỉ số (theo bản máy chủ) của chữ cần xoá, từ lớn xuống nhỏ để xoá lần lượt không lệch. */
  removals: number[];
  adds: AddTextOp[];
  /** Chỉ số trong `patches` tính trên bản máy chủ SAU khi xoá. */
  patches: TextPatch[];
  /** Có chữ để trống: máy chủ không nhận chữ rỗng nên chưa lưu được. */
  blank: boolean;
}

const same = (a: Placement | null | undefined, b: Placement | null | undefined): boolean => {
  if (!a || !b) return !a && !b;
  const near = (x: number, y: number) => Math.abs(x - y) < 0.0005;
  return near(a.x, b.x) && near(a.y, b.y) && near(a.scale, b.scale) && near(a.rotation, b.rotation);
};

const key = (overlay: EditorTextOverlay): string => `${overlay.start_ms}|${overlay.end_ms}|${overlay.style}`;

/** Ghép từng chữ của bản làm việc với một chữ của máy chủ (cùng khoá, theo thứ tự; ưu tiên cùng nội dung). */
function match(server: readonly EditorTextOverlay[], local: readonly EditorTextOverlay[]): (number | null)[] {
  const taken = new Set<number>();
  const pairs: (number | null)[] = local.map(() => null);
  for (const exact of [true, false]) {
    local.forEach((overlay, at) => {
      if (pairs[at] !== null) return;
      const found = server.findIndex((other, index) => !taken.has(index) && key(other) === key(overlay) && (!exact || other.text === overlay.text));
      if (found >= 0) {
        taken.add(found);
        pairs[at] = found;
      }
    });
  }
  return pairs;
}

const equalOrNone = (a: string | null | undefined, b: string | null | undefined): boolean => (a ?? null) === (b ?? null);

export function planOverlaySave(server: readonly EditorTextOverlay[], local: readonly EditorTextOverlay[]): OverlayPlan {
  const pairs = match(server, local);
  const kept = new Set(pairs.filter((index): index is number => index !== null));
  const removals = server.flatMap((_, index) => (kept.has(index) ? [] : [index])).sort((a, b) => b - a);
  const shift = (index: number) => index - removals.filter((removed) => removed < index).length;

  const adds: AddTextOp[] = [];
  const patches: TextPatch[] = [];
  let blank = false;
  local.forEach((overlay, at) => {
    if (overlay.text.trim() === "") blank = true;
    const found = pairs[at];
    if (found === null) {
      if (overlay.style === "hook_primary") return;
      adds.push({
        op: "add_text",
        text: overlay.text.trim(),
        start_ms: overlay.start_ms,
        end_ms: overlay.end_ms,
        style: overlay.style === "cta" ? "cta" : "body",
        animation: overlay.animation ?? "none",
        ...(overlay.highlight_text ? { highlight_text: overlay.highlight_text } : {}),
      });
      return;
    }
    const before = server[found];
    const patch: TextPatch = { index: shift(found) };
    const wasAnimation = before.animation ?? "none";
    const isAnimation = overlay.animation ?? "none";
    let phraseGoesAway = false;
    if (!isHookOverlay(before) && overlay.text.trim() !== before.text.trim()) {
      patch.text = overlay.text.trim();
      // Máy chủ giữ "Tô nổi" thì chữ mới phải còn cụm cũ; nếu không còn, gỡ kiểu hiện ở dòng đi trước (cùng một lời gọi).
      const oldPhrase = before.highlight_text;
      phraseGoesAway = wasAnimation === "highlight" && (typeof oldPhrase !== "string" || !patch.text.includes(oldPhrase));
      if (phraseGoesAway) patches.push({ index: patch.index, animation: "none" });
    }
    if (isAnimation !== wasAnimation || phraseGoesAway) patch.animation = isAnimation;
    // Cụm nhấn chỉ đi cùng kiểu có dùng cụm; sang kiểu khác thì máy chủ tự bỏ cụm nên không gửi.
    const usesPhrase = (animation: string) => animation === "highlight" || animation === "marker";
    const phrase = usesPhrase(isAnimation) ? (overlay.highlight_text ?? null) : null;
    const wasPhrase = usesPhrase(wasAnimation) && !phraseGoesAway ? (before.highlight_text ?? null) : null;
    if (phrase !== null && phrase !== wasPhrase) patch.highlight_text = phrase;
    if (!equalOrNone(overlay.look, before.look)) patch.look = (overlay.look ?? null) as TextPatch["look"];
    if (!equalOrNone(overlay.accent, before.accent)) patch.accent = (overlay.accent ?? null) as TextPatch["accent"];
    if (!same(overlay.placement, before.placement)) patch.placement = overlay.placement ?? null;
    if (Object.keys(patch).length > 1) patches.push(patch);
  });
  return { removals, adds, patches, blank };
}

/** Có việc gì cần lưu không. */
export const hasOverlayWork = (plan: OverlayPlan): boolean => plan.removals.length > 0 || plan.adds.length > 0 || plan.patches.length > 0;
