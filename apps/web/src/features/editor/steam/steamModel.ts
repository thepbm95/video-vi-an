/**
 * Luật phía màn hình cho khói nóng trên cảnh có nồi (R1e-web). Máy chủ là nơi quyết định cảnh nào cần mốc
 * (`steam_needs_lid_time` của `POST /timelines/{id}/overlay-layout`) và kiểm lần cuối; ở đây chỉ đọc cờ đó, khoá nút bật,
 * và giữ mốc trong khoảng của cảnh.
 */
import type { components } from "@/lib/generated";

/** Một cảnh theo `OverlayLayoutClip` của máy chủ. */
export type SteamClipFlags = components["schemas"]["OverlayLayoutClip"];

/** Bước của thanh tua (ms). */
export const MARK_STEP_MS = 100;
/** Khói cần chừng này (ms) sau mốc mới hiện rõ; chép từ planning/effects.py (house rule `steam_open_too_late`). */
export const STEAM_MIN_TAIL_MS = 800;

/** Cờ của cảnh `clipIndex`; null khi máy chủ không nói gì về cảnh đó. */
export function steamClipAt(clips: readonly SteamClipFlags[], clipIndex: number): SteamClipFlags | null {
  return clips.find((clip) => clip.clip_index === clipIndex) ?? null;
}

/** Chỉ hiện phần hỏi mốc khi cảnh cần mốc hoặc đã có mốc (để đổi / xoá). Cảnh khác: không có gì mới. */
export function showSteamSection(clip: SteamClipFlags | null): boolean {
  return clip !== null && (clip.steam_needs_lid_time || clip.steam_open_ms !== null);
}

/** Không cho BẬT khói khi cảnh cần mốc mà chưa có. Tắt khói thì luôn được. */
export function steamToggleLocked(clip: Pick<SteamClipFlags, "steam" | "steam_needs_lid_time" | "steam_open_ms">): boolean {
  return !clip.steam && clip.steam_needs_lid_time && clip.steam_open_ms === null;
}

/** Mốc hợp lệ cho máy chủ: số nguyên ms, từ 0 tới dưới độ dài cảnh. */
export function clampMarkMs(ms: number, durationMs: number): number {
  const last = Math.max(0, Math.floor(durationMs) - 1);
  return Math.min(last, Math.max(0, Math.round(ms)));
}

/** Vị trí (0-1) của một giờ trên thanh. */
export function ratioInClip(ms: number, durationMs: number): number {
  if (durationMs <= 0) return 0;
  return Math.min(1, Math.max(0, ms / durationMs));
}

/** Mốc làm còn quá ít thời gian cho khói. */
export function markTooLate(ms: number, durationMs: number): boolean {
  return durationMs - ms < STEAM_MIN_TAIL_MS;
}
