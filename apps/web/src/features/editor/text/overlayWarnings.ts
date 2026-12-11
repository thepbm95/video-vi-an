/**
 * Lời của máy chủ gọi một dòng chữ là "Chữ số N" (N tính từ 1). Chủ quán khó nhận ra đó là chữ nào, nên khi hiện ra ta đổi thành
 * trích nội dung kèm số cảnh: "Chữ số 2: …" thành "“Nóng hổi từng thìa” · cảnh 2: …" (U-polish mục 6). Số không khớp dòng chữ nào thì giữ nguyên.
 */
import type { EditorTextOverlay } from "../editorFixtures.types";

export interface TimedClip {
  timeline_in_ms: number;
  duration_ms: number;
}

const MAX_QUOTE = 28;
// "Chữ số 2" hoặc "Chữ số 2 (“Giòn rụm”)": máy chủ có lúc đã kèm trích ngắn trong ngoặc.
const NUMBERED = /Chữ số (\d+)(?: \(“[^”]*”\))?/g;

/** Số cảnh (từ 1) chứa mốc giờ `ms`; null khi không có cảnh nào chứa. */
export function sceneNumberOfMs(clips: readonly TimedClip[], ms: number): number | null {
  const at = clips.findIndex((clip) => ms >= clip.timeline_in_ms && ms < clip.timeline_in_ms + clip.duration_ms);
  return at >= 0 ? at + 1 : null;
}

const quote = (text: string): string => {
  const flat = text.replace(/\s+/g, " ").trim();
  return `“${flat.length > MAX_QUOTE ? `${flat.slice(0, MAX_QUOTE - 1).trimEnd()}…` : flat}”`;
};

/** Thay mọi "Chữ số N" trong một lời của máy chủ bằng “trích nội dung” · cảnh X. */
export function describeOverlayWarning(message: string, overlays: readonly EditorTextOverlay[], clips: readonly TimedClip[]): string {
  return message.replace(NUMBERED, (whole, digits: string) => {
    const overlay = overlays[Number(digits) - 1];
    if (!overlay || overlay.text.trim() === "") return whole;
    const scene = sceneNumberOfMs(clips, overlay.start_ms);
    return scene === null ? quote(overlay.text) : `${quote(overlay.text)} · cảnh ${scene}`;
  });
}
