import type { TimelineSummary } from "@/lib/api";
import { videoStatus, videoStatusLabel, type VideoStatus } from "@/lib/labels";
import type { ScriptState } from "./ideaCards";

export type ChipTone = "green" | "gray" | "amber" | "red";

export interface Chip {
  label: string;
  tone: ChipTone;
}

export const CHIP_CLASSES: Record<ChipTone, string> = {
  green: "bg-emerald-500/10 text-emerald-400 border-emerald-500/30",
  gray: "bg-slate-700/40 text-slate-300 border-slate-600/60",
  amber: "bg-amber-500/10 text-amber-300 border-amber-500/30",
  red: "bg-red-500/10 text-red-400 border-red-500/30",
};

export function ideaScriptChip(state: ScriptState): Chip {
  if (state === "scripted") return { label: "Đã có kịch bản", tone: "green" };
  if (state === "scripting") return { label: "Đang viết kịch bản", tone: "amber" };
  return { label: "Chưa có kịch bản", tone: "gray" };
}

export function ideaCheckChip(timeline?: TimelineSummary | null): Chip | null {
  if (!timeline) return null;
  switch (timeline.validation_status) {
    case "valid":
      return { label: "Hợp lệ", tone: "green" };
    case "human_review":
      return { label: "Cần xác nhận ý tưởng", tone: "amber" };
    case "invalid":
      return { label: "Không hợp lệ", tone: "red" };
    default:
      return { label: "Đang kiểm tra", tone: "gray" };
  }
}

const VIDEO_TONES: Record<VideoStatus, ChipTone> = {
  rendering: "amber",
  awaiting: "amber",
  needs_fix: "amber",
  approved: "green",
  rejected: "red",
  failed: "red",
};

export function ideaVideoChip(timeline?: TimelineSummary | null): Chip | null {
  if (!timeline) return null;
  const status = videoStatus(timeline.render_status);
  return { label: videoStatusLabel(timeline.render_status), tone: status ? VIDEO_TONES[status] : "gray" };
}
