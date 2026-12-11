/**
 * Lưu chữ lên máy chủ (task U13): `PATCH /timelines/{id}/overlays` (G3) và `PATCH /timelines/{id}/edit` (E1: add_text, remove_text).
 * Kiểu lấy từ generated.ts. Test mock chính module này.
 */
import { apiRequest, type TimelineDetail } from "@/lib/api";
import type { components } from "@/lib/generated";
import type { EditorTextOverlay } from "../editorFixtures.types";
import { hasOverlayWork, planOverlaySave, type AddTextOp, type RemoveTextOp } from "./overlaySync";
import { readEditorOverlays } from "./textModel";

export type OverlaysPatchIn = components["schemas"]["OverlaysPatchIn"];
export type OverlayPatchOut = components["schemas"]["OverlayPatchOut"];
export type TimelineEditOut = components["schemas"]["TimelineEditOut"];
export type FormatAnimations = components["schemas"]["FormatAnimationsOut"];

const base = (timelineId: string) => `/api/timelines/${encodeURIComponent(timelineId)}`;

export async function patchOverlays(timelineId: string, body: OverlaysPatchIn): Promise<OverlayPatchOut> {
  return apiRequest<OverlayPatchOut>(`${base(timelineId)}/overlays`, { method: "PATCH", body: JSON.stringify(body) });
}

/** `GET /api/formats/{id}/animations`: các kiểu "Chữ hiện ra" mà kiểu video này dùng (có tên tiếng Việt, "Hiện ngay" đứng đầu). */
export async function getFormatAnimations(format: string): Promise<FormatAnimations> {
  return apiRequest<FormatAnimations>(`/api/formats/${encodeURIComponent(format)}/animations`);
}

export async function editTexts(timelineId: string, ops: (AddTextOp | RemoveTextOp)[]): Promise<TimelineEditOut> {
  return apiRequest<TimelineEditOut>(`${base(timelineId)}/edit`, { method: "PATCH", body: JSON.stringify({ ops }) });
}

export interface OverlaySaveResult {
  /** Bản video máy chủ vừa lưu (nguồn duy nhất của chữ sau khi lưu). */
  detail: TimelineDetail;
  /** Cảnh báo của máy chủ (câu tiếng Việt), có thể rỗng. */
  warnings: string[];
}

/** Máy chủ chưa trả mốc giờ sửa (`updated_at`): không có khoá lạc quan để gửi. */
export class MissingUpdatedAt extends Error {
  constructor() {
    super("Video chưa có mốc thời gian sửa nên chưa lưu được chữ. Tải lại trang rồi thử lại.");
    this.name = "MissingUpdatedAt";
  }
}

/**
 * Lưu bản chữ đang sửa: xoá và thêm chữ trước (một lần `/edit`), rồi đọc lại bản máy chủ trả và so lần nữa để gửi phần đổi
 * nội dung / kiểu / màu / vị trí (một lần `/overlays`, kèm `updated_at` làm khoá lạc quan). Không có việc thì không gọi gì.
 * Lỗi của máy chủ được ném nguyên cho nơi gọi nói lại bằng tiếng Việt (`friendlyError`).
 */
export async function saveOverlays(timelineId: string, start: TimelineDetail, local: readonly EditorTextOverlay[]): Promise<OverlaySaveResult> {
  let detail = start;
  let plan = planOverlaySave(readEditorOverlays(detail), local);
  if (plan.removals.length > 0 || plan.adds.length > 0) {
    const removes = plan.removals.map((text_index): RemoveTextOp => ({ op: "remove_text", text_index }));
    const out = await editTexts(timelineId, [...removes, ...plan.adds]);
    detail = out.timeline;
    plan = planOverlaySave(readEditorOverlays(detail), local);
  }
  let warnings: string[] = [];
  if (plan.patches.length > 0) {
    if (!detail.updated_at) throw new MissingUpdatedAt();
    const out = await patchOverlays(timelineId, { updated_at: detail.updated_at, texts: plan.patches });
    detail = out.timeline;
    warnings = out.warnings ?? [];
  }
  return { detail, warnings };
}

export { hasOverlayWork };
