/**
 * Lời gọi máy chủ của cột trái (task U-left): đổi bộ chữ `PATCH /timelines/{id}/overlays` (`font_pack`, kèm `updated_at` làm khoá lạc quan);
 * đọc bảng phân cảnh `GET /concepts/{id}/storyboard` (chứa `visual_plan` và gợi ý); lưu "Dùng" / "Bỏ qua" ở `putSuggestionUse`.
 */
import { getStoryboard, type StoryboardOut, type TimelineDetail } from "@/lib/api";
import { MissingUpdatedAt, patchOverlays, type OverlaysPatchIn } from "../text/overlayApi";

export { putSuggestionUse } from "@/lib/api";

/** Lưu bộ chữ cho cả video; trả bản kịch bản máy chủ vừa lưu. Lỗi của máy chủ được ném nguyên. */
export async function saveFontPack(detail: TimelineDetail, fontPack: NonNullable<OverlaysPatchIn["font_pack"]>): Promise<TimelineDetail> {
  if (!detail.updated_at) throw new MissingUpdatedAt();
  const out = await patchOverlays(detail.id, { updated_at: detail.updated_at, font_pack: fontPack });
  return out.timeline;
}

const isNotFound = (err: unknown): boolean => (err as { status?: unknown } | null)?.status === 404;

/** Bảng phân cảnh của ý tưởng; chưa có bảng (404) thì trả null. */
export async function loadPlanBoard(conceptId: string): Promise<StoryboardOut | null> {
  try {
    return await getStoryboard(conceptId);
  } catch (err) {
    if (isNotFound(err)) return null;
    throw err;
  }
}
