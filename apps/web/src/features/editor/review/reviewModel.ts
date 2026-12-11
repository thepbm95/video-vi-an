/**
 * Số học thuần của màn "Xem & góp ý" (task U7): không React, không DOM.
 * Mốc giờ → cảnh dùng `clipIndexAtMs` của editorModel (cùng cách `addMark` gắn mốc vào cảnh).
 */
import { formatClock } from "@/lib/labels";
import { clipIndexAtMs, type ClipBase } from "../editorModel";

type Timed = Pick<ClipBase, "timelineInMs" | "durationMs">;

/** Xem tới tỉ lệ này của video thì coi như đã xem (bước 1 của hướng dẫn xong). */
export const WATCHED_RATIO = 0.9;

/** Hết cảnh cuối trên dòng thời gian (ms); không có cảnh thì 0. */
export function previewEndMs(clips: readonly Timed[]): number {
  return clips.reduce((end, clip) => Math.max(end, clip.timelineInMs + clip.durationMs), 0);
}

/** Vị trí 0..1 của mốc trên thanh tua. */
export function ratioOf(ms: number, totalMs: number): number {
  if (!(totalMs > 0) || !Number.isFinite(ms)) return 0;
  return Math.min(1, Math.max(0, ms / totalMs));
}

/** Số cảnh (từ 1) đang phát ở mốc `ms`; null khi chưa có cảnh nào. */
export function sceneNumberAt(clips: readonly Timed[], ms: number): number | null {
  return clips.length === 0 ? null : clipIndexAtMs(clips, ms) + 1;
}

/** "00:04 · Cảnh 2": nhãn của một ghi chú theo mốc giờ. */
export function markCaption(mark: { at_ms: number; clip_index: number }): string {
  return `${formatClock(mark.at_ms)} · Cảnh ${mark.clip_index + 1}`;
}

/** "00:04 / 00:12 · Cảnh 2" (bỏ phần cảnh khi chưa có cảnh). */
export function timeText(currentMs: number, totalMs: number, clips: readonly Timed[]): string {
  const base = `${formatClock(currentMs)} / ${formatClock(totalMs)}`;
  const scene = sceneNumberAt(clips, currentMs);
  return scene === null ? base : `${base} · Cảnh ${scene}`;
}

export function nearEnd(currentMs: number, totalMs: number): boolean {
  return totalMs > 0 && currentMs >= totalMs * WATCHED_RATIO;
}
