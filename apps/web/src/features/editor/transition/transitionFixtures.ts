/** Bản giả của `GET /formats/{id}/transitions` cho test và ảnh chụp (kiểu "story": đủ 25 chuyển cảnh). */
import { TRANSITION_LABELS } from "@/lib/labels";
import type { FormatTransitions, TransitionOption } from "./transitionApi";

/** Chuyển cảnh nhẹ theo luật nhà (planning/effects.py SOFT_TRANSITIONS); chỉ để dựng bản giả. */
export const SOFT_IDS = ["cut", "match_cut", "dissolve", "fade_black", "blur"] as const;

export function optionsFixture(overrides: Partial<FormatTransitions> = {}): FormatTransitions {
  const transitions: TransitionOption[] = Object.keys(TRANSITION_LABELS).map((id) => ({
    id,
    label: TRANSITION_LABELS[id],
    strong: !(SOFT_IDS as readonly string[]).includes(id),
  }));
  return { format: "story", name: "Kể chuyện", max_strong: 2, transitions, ...overrides };
}
