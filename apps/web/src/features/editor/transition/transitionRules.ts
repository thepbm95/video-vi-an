/**
 * Luật chuyển cảnh mạnh nhìn từ giao diện (task U6). Luật thật do SERVER giữ (planning/effects.py): ở đây không có
 * hằng nào của luật; "mạnh hay nhẹ" và "tối đa N" đi vào từ `GET /formats/{id}/transitions`. Phần dự đoán chỉ để báo
 * trước; server vẫn là nơi quyết và trả `fixes` sau khi áp.
 */
import type { TransitionRules } from "../editorModel";
import type { FormatTransitions, TransitionOption } from "./transitionApi";

export type StrongOf = (id: string) => boolean;

/**
 * Luật của `useTimelineEditor` (danh sách chuyển cảnh nhẹ + số mạnh tối đa) dựng từ câu trả lời thật của máy chủ
 * (`GET /formats/{id}/transitions`), thay bản giả của B0.6.
 */
export function rulesFromFormat(data: Pick<FormatTransitions, "max_strong" | "transitions">): TransitionRules {
  return { softTransitions: data.transitions.filter((option) => !option.strong).map((option) => option.id), maxStrong: data.max_strong };
}

/** Mục lạ (server có mã mới) coi là mạnh, đúng luật nhà: chỉ danh sách nhẹ mới nhẹ. */
export function strongOf(options: readonly TransitionOption[]): StrongOf {
  const flags = new Map(options.map((option) => [option.id, option.strong]));
  return (id) => flags.get(id) ?? true;
}

/** Chỉ số các cảnh có chuyển cảnh mạnh; chuyển cảnh của cảnh cuối luôn là cắt (server ép) nên không tính. */
export function strongIndexes(transitions: readonly string[], strong: StrongOf): number[] {
  const found: number[] = [];
  for (let index = 0; index < transitions.length - 1; index += 1) {
    if (strong(transitions[index])) found.push(index);
  }
  return found;
}

export const usedStrong = (transitions: readonly string[], strong: StrongOf): number => strongIndexes(transitions, strong).length;

/**
 * Những cảnh server sẽ hạ xuống chuyển cảnh nhẹ nếu cảnh `index` đổi sang `chosen` (chép cách `_strong_to_keep` của
 * server): quá giới hạn thì cái vừa chọn ở lại, cái xa nó nhất bị hạ (bằng nhau thì cái đứng sau).
 */
export function predictSoftened(
  transitions: readonly string[],
  index: number,
  chosen: string,
  strong: StrongOf,
  max: number
): number[] {
  if (!Number.isInteger(index) || index < 0 || index >= transitions.length - 1) return [];
  const next = transitions.map((transition, at) => (at === index ? chosen : transition));
  const all = strongIndexes(next, strong);
  if (all.length <= max) return [];
  const kept = strong(chosen) ? [index] : [];
  const distance = (at: number): number => (kept.length === 0 ? 0 : Math.min(...kept.map((other) => Math.abs(at - other))));
  const others = all.filter((at) => !kept.includes(at)).sort((a, b) => distance(a) - distance(b) || a - b);
  const stay = new Set([...kept, ...others.slice(0, Math.max(0, max - kept.length))]);
  return all.filter((at) => !stay.has(at));
}

export interface TransitionAdvice {
  /** Số chuyển cảnh mạnh đang dùng (theo hiện tại, chưa tính mục đang chọn thử). */
  used: number;
  max: number;
  atLimit: boolean;
  /** Đủ giới hạn mà cái này đang nhẹ: đổi sang mạnh sẽ phải thay cái khác. */
  replacesAnother: boolean;
  /** Cảnh sẽ bị hạ nếu áp mục đang chọn. */
  swap: number[];
}

export function adviceFor(args: {
  transitions: readonly string[];
  index: number;
  draft: string;
  strong: StrongOf;
  max: number;
}): TransitionAdvice {
  const { transitions, index, draft, strong, max } = args;
  const used = usedStrong(transitions, strong);
  const atLimit = used >= max;
  return {
    used,
    max,
    atLimit,
    replacesAnother: atLimit && !strong(transitions[index] ?? "cut"),
    swap: predictSoftened(transitions, index, draft, strong, max),
  };
}
