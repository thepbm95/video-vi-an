import React from "react";
import { getMediaUrl, type LineageClip } from "@/lib/api";
import { BEAT_ROLE_LABELS, END_CARD_LABEL, END_CARD_MS, END_CARD_NOTE, formatSeconds, LAYOUT_LABELS } from "@/lib/labels";
import {
  cutKeyframeIndex,
  effectLabelsForClip,
  overlaysForClip,
  type PlanBeat,
  type TextOverlay,
  type TimelineEffects,
} from "./timelinePlan";

type Panel = LineageClip["panels"][number];
type LineageScene = NonNullable<LineageClip["scene"]>;

/** The picture of a scene at the moment a clip cuts into it; null when the scene has no picture. */
function cutPicture(scene: LineageScene | null | undefined, sourceInMs: number, sourceOutMs: number): string | null {
  const keys = scene?.keyframe_urls ?? [];
  if (!scene || keys.length === 0) return null;
  return keys[cutKeyframeIndex(scene.start_ms, scene.end_ms, sourceInMs, sourceOutMs, keys.length)] ?? null;
}

function Picture({ src, alt }: { src: string | null; alt: string }) {
  if (!src) {
    return (
      <div className="w-full h-full min-h-0 min-w-0 flex items-center justify-center">
        <span className="text-[11px] text-slate-500">Chưa có ảnh</span>
      </div>
    );
  }
  return (
    <div className="w-full h-full min-h-0 min-w-0 overflow-hidden">
      {/* eslint-disable-next-line @next/next/no-img-element */}
      <img src={getMediaUrl(src)} alt={alt} className="w-full h-full object-cover" />
    </div>
  );
}

export default function SceneStrip({
  clips,
  overlays,
  effects,
  beats = [],
}: {
  clips: LineageClip[];
  overlays: TextOverlay[];
  effects?: TimelineEffects;
  beats?: PlanBeat[];
}) {
  if (clips.length === 0) {
    return <p className="text-sm text-slate-400">Kịch bản này chưa có cảnh nào để xem trước.</p>;
  }
  return (
    <ol aria-label="Các cảnh trong kịch bản" className="flex gap-3 overflow-x-auto pb-2 snap-x">
      {clips.map((clip) => {
        const panels: Panel[] = clip.panels ?? [];
        const beat = beats.find((b) => b.sceneIds.includes(clip.scene_id));
        const partLabel: string | undefined = beat ? BEAT_ROLE_LABELS[beat.role] : undefined;
        const layoutName: string | undefined = panels.length > 0 ? LAYOUT_LABELS[clip.layout] : undefined;
        const texts = overlaysForClip(clip, overlays);
        // The layout name is shown under the picture, so it is not repeated as an effect chip.
        const chips = (effects ? effectLabelsForClip(clip, effects) : []).filter((chip) => chip !== layoutName);
        const frame =
          panels.length === 0
            ? "flex items-center justify-center"
            : panels.length === 1
              ? "grid grid-cols-1 grid-rows-2 gap-px"
              : "grid grid-cols-2 grid-rows-2 gap-px";
        return (
          <li key={clip.index} data-testid="scene-card" className="snap-start shrink-0 w-32 sm:w-36 space-y-1.5">
            {partLabel && (
              <p data-testid="part-label" className="text-[11px] font-medium text-sky-300">
                {partLabel}
              </p>
            )}
            <div className={`aspect-[9/16] rounded-xl overflow-hidden bg-slate-800 border border-slate-700 ${frame}`}>
              <Picture
                src={cutPicture(clip.scene, clip.source_in_ms, clip.source_out_ms)}
                alt={`Cảnh ${clip.index + 1}`}
              />
              {panels.map((panel, k) => (
                <Picture
                  key={`${panel.scene_id}-${k}`}
                  src={cutPicture(panel.scene, panel.source_in_ms, panel.source_out_ms)}
                  alt={`Cảnh ${clip.index + 1}, ô ${k + 2}`}
                />
              ))}
            </div>
            <p className="text-[11px] text-slate-400">{`Cảnh ${clip.index + 1} · ${formatSeconds(clip.duration_ms)}`}</p>
            {layoutName && (
              <p data-testid="layout-label" className="text-[11px] text-slate-400">
                {layoutName}
              </p>
            )}
            {chips.length > 0 && (
              <p className="flex flex-wrap gap-1">
                {chips.map((chip) => (
                  <span key={chip} data-testid="effect-label" className="px-1.5 py-0.5 rounded bg-orange-500/15 text-orange-300 text-[10px]">
                    {chip}
                  </span>
                ))}
              </p>
            )}
            {texts.map((text, i) => (
              <p key={i} className="text-xs text-white leading-snug">
                {text}
              </p>
            ))}
          </li>
        );
      })}
      {effects?.endCard && (
        <li data-testid="end-card" className="snap-start shrink-0 w-32 sm:w-36 space-y-1.5">
          <div className="aspect-[9/16] rounded-xl bg-[#3B2A1F] border border-slate-700 flex items-center justify-center p-2 text-center">
            <span className="text-[11px] text-white">{END_CARD_LABEL}</span>
          </div>
          <p className="text-[11px] text-slate-400">{`${END_CARD_LABEL} · ${formatSeconds(END_CARD_MS)}`}</p>
          <p className="text-xs text-slate-300 leading-snug">{END_CARD_NOTE}</p>
        </li>
      )}
    </ol>
  );
}
