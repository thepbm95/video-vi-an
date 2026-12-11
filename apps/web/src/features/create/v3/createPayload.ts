import type { GenerateIn } from "@/lib/api";
import type { FormatChoice } from "../FormatPicker";
import { sourcePayload, type SourceState } from "../SourcePicker";

/** Giới hạn ô ý tưởng (máy chủ: USER_IDEA_MAX_CHARS). */
export const IDEA_MAX = 1500;

export type PillarChoice = "food_craving" | "brand_story" | "auto";

export interface CreateFormState {
  idea: string;
  format: FormatChoice;
  pillar: PillarChoice;
  drafts: number;
  source: SourceState;
}

/**
 * Thân `POST /concepts/generate` của hai nút. `auto_script` luôn được gửi rõ ràng:
 * "Viết luôn" = true, "Xem ý tưởng trước" = false. Trường tuỳ chọn chỉ gửi khi có nội dung;
 * kiểu video quyết định chủ đề nên có kiểu thì không gửi chủ đề; ý chủ tự gõ chỉ lập một phương án.
 */
export function buildGenerateIn(form: CreateFormState, autoScript: boolean): GenerateIn {
  const idea = form.idea.trim();
  return {
    auto_script: autoScript,
    ...(form.format !== "auto" ? { format: form.format } : form.pillar !== "auto" ? { pillar: form.pillar } : {}),
    ...(!idea && form.drafts > 1 ? { drafts: form.drafts } : {}),
    ...sourcePayload(form.source),
    ...(idea ? { user_idea: idea } : {}),
  } as GenerateIn;
}
