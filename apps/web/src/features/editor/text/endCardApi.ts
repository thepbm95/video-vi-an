/**
 * Bật / tắt thẻ kết của một video: `PATCH /timelines/{id}/edit` (thao tác `set_end_card`, một sự kiện góp ý `effect_change`).
 * Máy chủ trả 422 `restaurant_info_missing` khi bật mà chưa có thông tin quán. Test mock chính module này.
 */
import { apiRequest } from "@/lib/api";
import type { TimelineEdited } from "../transition/transitionApi";

export async function setEndCard(timelineId: string, enabled: boolean): Promise<TimelineEdited> {
  return apiRequest<TimelineEdited>(`/api/timelines/${encodeURIComponent(timelineId)}/edit`, {
    method: "PATCH",
    body: JSON.stringify({ ops: [{ op: "set_end_card", enabled }] }),
  });
}
