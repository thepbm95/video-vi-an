import type { LineageClip, TimelineDetail } from "@/lib/api";
import {
  CHECKLIST_LABEL,
  effectLabel,
  GLASS_TAG_LABEL,
  LAYOUT_LABELS,
  MOTION_LABELS,
  NUMERAL_LABEL,
  STEAM_LABEL,
  STICKER_CHIP,
  STICKER_LABELS,
  TEXT_ANIMATION_LABELS,
} from "@/lib/labels";

export interface TextOverlay {
  text: string;
  startMs: number;
  endMs: number;
  style: string;
}

export interface VoiceoverPlan {
  enabled: boolean;
  script: string | null;
}

export interface TimelinePlan {
  overlays: TextOverlay[];
  voiceover: VoiceoverPlan | null;
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/** `TimelineDetail.data` is untyped in the API: read tracks.text and tracks.audio.voiceover defensively. */
export function readTimelinePlan(detail: Pick<TimelineDetail, "data">): TimelinePlan {
  const tracks = isRecord(detail.data) && isRecord(detail.data.tracks) ? detail.data.tracks : null;
  const overlays: TextOverlay[] = [];
  if (tracks && Array.isArray(tracks.text)) {
    for (const raw of tracks.text) {
      if (isRecord(raw) && typeof raw.text === "string" && typeof raw.start_ms === "number" && typeof raw.end_ms === "number") {
        overlays.push({
          text: raw.text,
          startMs: raw.start_ms,
          endMs: raw.end_ms,
          style: typeof raw.style === "string" ? raw.style : "body",
        });
      }
    }
  }
  const audio = tracks && isRecord(tracks.audio) ? tracks.audio : null;
  const voiceover = audio && isRecord(audio.voiceover) ? audio.voiceover : null;
  return {
    overlays,
    voiceover: voiceover
      ? { enabled: voiceover.enabled === true, script: typeof voiceover.script === "string" ? voiceover.script : null }
      : null,
  };
}

/** A planned part of the video: its role (BeatRole) and the scenes it shows. */
export interface PlanBeat {
  role: string;
  sceneIds: string[];
}

/** `validation_report` is untyped in the API: read `beats` defensively; a missing report is no beats. */
export function readTimelineBeats(detail: { validation_report?: unknown }): PlanBeat[] {
  const report = isRecord(detail.validation_report) ? detail.validation_report : null;
  if (!report || !Array.isArray(report.beats)) return [];
  const beats: PlanBeat[] = [];
  for (const raw of report.beats) {
    if (isRecord(raw) && typeof raw.role === "string" && Array.isArray(raw.scene_ids) && raw.scene_ids.every((id) => typeof id === "string")) {
      beats.push({ role: raw.role, sceneIds: raw.scene_ids as string[] });
    }
  }
  return beats;
}

/**
 * Which of a scene's `count` keyframes (ordered: near its start, its middle, its end) shows the
 * moment a clip cuts into the scene: the keyframe nearest the middle of the clip's source range.
 * Bad data (a clip outside its scene, a zero-length scene) still lands inside 0..count-1.
 */
export function cutKeyframeIndex(
  sceneStartMs: number,
  sceneEndMs: number,
  sourceInMs: number,
  sourceOutMs: number,
  count: number
): number {
  if (count <= 1) return 0;
  const span = sceneEndMs - sceneStartMs;
  const mid = (sourceInMs + sourceOutMs) / 2;
  const fraction = span > 0 ? (mid - sceneStartMs) / span : 0;
  const clamped = Number.isFinite(fraction) ? Math.min(1, Math.max(0, fraction)) : 0;
  return Math.round(clamped * (count - 1));
}

type LineageScene = NonNullable<LineageClip["scene"]>;

/** The picture of a scene at the moment a clip cuts into it; null when the scene has no picture. */
export function cutPicture(scene: LineageScene | null | undefined, sourceInMs: number, sourceOutMs: number): string | null {
  const keys = scene?.keyframe_urls ?? [];
  if (!scene || keys.length === 0) return null;
  return keys[cutKeyframeIndex(scene.start_ms, scene.end_ms, sourceInMs, sourceOutMs, keys.length)] ?? null;
}

export function overlaysForClip(
  clip: Pick<LineageClip, "timeline_in_ms" | "duration_ms">,
  overlays: TextOverlay[]
): string[] {
  const start = clip.timeline_in_ms;
  const end = start + clip.duration_ms;
  return overlays.filter((o) => o.startMs < end && o.endMs > start).map((o) => o.text);
}

export interface ClipEffects {
  motion: string | null;
  layout: string | null;
  /** Top 3 numeral (code only, planning/effects.py apply_numerals); null when none. */
  numeral: number | null;
  /** Emoji sticker value ("yum", ...); null when absent (the stored default "none" is a value too, no label). */
  sticker: string | null;
  /** Hot vapour over the dish (planning/effects.py, boolean); false when absent. */
  steam: boolean;
  /** Frosted-glass tag with the verified dish name (planning/effects.py, boolean); false when absent. */
  glassTag: boolean;
  /** The line of the dish checklist ticked when this clip starts (code only, planning/effects.py apply_checklist); null when none. */
  tick: number | null;
}

export interface AnimatedText {
  startMs: number;
  endMs: number;
  animation: string;
}

export interface TimelineEffects {
  clips: ClipEffects[];
  texts: AnimatedText[];
  endCard: boolean;
}

/** Effect fields of `TimelineDetail.data` (spec 2026-11-07), read defensively: a missing field is
 *  the default (no motion, one panel, no animation, no end card). */
export function readTimelineEffects(detail: Pick<TimelineDetail, "data">): TimelineEffects {
  const data = isRecord(detail.data) ? detail.data : null;
  const tracks = data && isRecord(data.tracks) ? data.tracks : null;
  const clips: ClipEffects[] = [];
  if (tracks && Array.isArray(tracks.video)) {
    for (const raw of tracks.video) {
      const clip = isRecord(raw) ? raw : {};
      clips.push({
        motion: typeof clip.motion === "string" ? clip.motion : null,
        layout: typeof clip.layout === "string" ? clip.layout : null,
        numeral: typeof clip.numeral === "number" ? clip.numeral : null,
        sticker: typeof clip.sticker === "string" ? clip.sticker : null,
        steam: clip.steam === true,
        glassTag: clip.glass_tag === true,
        tick: typeof clip.tick === "number" ? clip.tick : null,
      });
    }
  }
  const texts: AnimatedText[] = [];
  if (tracks && Array.isArray(tracks.text)) {
    for (const raw of tracks.text) {
      if (isRecord(raw) && typeof raw.animation === "string" && typeof raw.start_ms === "number" && typeof raw.end_ms === "number") {
        texts.push({ startMs: raw.start_ms, endMs: raw.end_ms, animation: raw.animation });
      }
    }
  }
  return { clips, texts, endCard: data?.end_card === true };
}

/** Staff words for one scene card: its motion, its layout, the animations of texts shown on it. */
export function effectLabelsForClip(
  clip: Pick<LineageClip, "index" | "timeline_in_ms" | "duration_ms">,
  effects: TimelineEffects
): string[] {
  const own = effects.clips[clip.index];
  const labels = [effectLabel(MOTION_LABELS, own?.motion), effectLabel(LAYOUT_LABELS, own?.layout)];
  const start = clip.timeline_in_ms;
  const end = start + clip.duration_ms;
  for (const text of effects.texts) {
    if (text.startMs < end && text.endMs > start) labels.push(effectLabel(TEXT_ANIMATION_LABELS, text.animation));
  }
  if (own?.numeral != null) labels.push(NUMERAL_LABEL);
  const sticker = effectLabel(STICKER_LABELS, own?.sticker);
  if (sticker !== null) labels.push(`${STICKER_CHIP}: ${sticker}`);
  if (own?.steam === true) labels.push(STEAM_LABEL);
  if (own?.glassTag === true) labels.push(GLASS_TAG_LABEL);
  if (own?.tick != null) labels.push(CHECKLIST_LABEL);
  return [...new Set(labels.filter((label): label is string => label !== null))];
}
