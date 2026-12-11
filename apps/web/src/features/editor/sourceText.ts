/**
 * Cờ "clip gốc có sẵn chữ" của từng cảnh (PLAN E3: `LineageScene.has_source_text`, từ `Scene.ocr`; trường có thật trong
 * `generated.ts` từ U13). Cảnh có cờ này là cảnh "AI báo": chữ mới dễ bị đè lên chữ gốc.
 */
import type { LineageClip } from "@/lib/api";

export function hasSourceText(clip: Pick<LineageClip, "scene">): boolean {
  return clip.scene?.has_source_text === true;
}

/** Chỉ số các cảnh có chữ gốc, theo `clip.index`. */
export function clipsWithSourceText(detail: { lineage: { clips: readonly LineageClip[] } }): number[] {
  return detail.lineage.clips.filter(hasSourceText).map((clip) => clip.index);
}
