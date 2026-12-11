/**
 * Ba lời gọi API của phần "Khói nóng" (R1e-web). Kiểu theo `generated.ts`. Test mock chính module này.
 * - `POST /timelines/{id}/overlay-layout` (không hỏi chữ nào): chỉ lấy `clips[]` cho biết cảnh nào cần mốc mở vung.
 * - `PATCH /timelines/{id}/overlays`: đặt / xoá mốc `steam_open_ms` (ms từ đầu cảnh).
 * - `PATCH /timelines/{id}/edit` (set_effects): bật / tắt khói nóng của một cảnh.
 */
import { apiRequest } from "@/lib/api";
import type { components } from "@/lib/generated";
import type { TimelineEdited } from "../transition/transitionApi";
import type { SteamClipFlags } from "./steamModel";

export type OverlayPatched = components["schemas"]["OverlayPatchOut"];

const base = (timelineId: string) => `/api/timelines/${encodeURIComponent(timelineId)}`;

export async function getSteamClips(timelineId: string): Promise<SteamClipFlags[]> {
  const out = await apiRequest<{ clips?: SteamClipFlags[] }>(`${base(timelineId)}/overlay-layout`, {
    method: "POST",
    body: JSON.stringify({ items: [] }),
  });
  return out.clips ?? [];
}

/** `openMs` null: bỏ mốc. Máy chủ trả 422 `steam_open_out_of_range` hoặc `steam_needs_lid_time` (xoá mốc khi khói đang bật). */
export async function setSteamOpen(timelineId: string, updatedAt: string, clipIndex: number, openMs: number | null): Promise<OverlayPatched> {
  return apiRequest<OverlayPatched>(`${base(timelineId)}/overlays`, {
    method: "PATCH",
    body: JSON.stringify({ updated_at: updatedAt, clips: [{ clip_index: clipIndex, steam_open_ms: openMs }] }),
  });
}

export async function setSteamOn(timelineId: string, clipIndex: number, on: boolean): Promise<TimelineEdited> {
  return apiRequest<TimelineEdited>(`${base(timelineId)}/edit`, {
    method: "PATCH",
    body: JSON.stringify({ ops: [{ op: "set_effects", clip_index: clipIndex, steam: on }] }),
  });
}
