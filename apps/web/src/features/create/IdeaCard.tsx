"use client";

import React, { useState } from "react";
import Link from "next/link";
import { Star } from "lucide-react";
import { formatLabel, ideaReason, pillarLabel } from "@/lib/labels";
import {
  formatStamp,
  isRendered,
  parseIdeaSummary,
  scriptState,
  type IdeaLike,
} from "./ideaCards";
import { CHIP_CLASSES, ideaCheckChip, ideaScriptChip, ideaVideoChip, type Chip } from "./ideaChips";

const LONG_BODY_CHARS = 140;
const KHO_REASON = "Kịch bản của ý tưởng này đang ở trong kho.";
const KHO_CHIP: Chip = { label: "Đang ở trong kho", tone: "gray" };

function ChipBadge({ chip, strong = false }: { chip: Chip; strong?: boolean }) {
  return (
    <span
      className={`inline-flex items-center px-2.5 py-1 rounded-full text-xs border ${
        strong ? "font-bold" : "font-semibold"
      } ${CHIP_CLASSES[chip.tone]}`}
    >
      {chip.label}
    </span>
  );
}

function IdeaBody({ text, lines }: { text: string; lines: 2 | 3 }) {
  const [expanded, setExpanded] = useState(false);
  if (!text) return null;
  const long = text.length > LONG_BODY_CHARS || text.split("\n").length > lines;
  const clamp = lines === 2 ? "line-clamp-2" : "line-clamp-3";
  return (
    <div className="space-y-1">
      <p className={`text-sm text-slate-300 leading-relaxed whitespace-pre-line ${expanded || !long ? "" : clamp}`}>
        {text}
      </p>
      {long && (
        <button
          type="button"
          onClick={() => setExpanded((value) => !value)}
          className="text-[11px] font-medium text-orange-400 hover:text-orange-300"
        >
          {expanded ? "Thu gọn" : "Xem thêm"}
        </button>
      )}
    </div>
  );
}

export interface IdeaCardProps {
  item: IdeaLike;
  number: number | undefined;
  scriptingNow: boolean;
  onWriteScript: (conceptId: string) => void;
  onOpenScript: (timelineId: string) => void;
  onToggleFeatured: (timelineId: string, featured: boolean) => void;
  featureBusy: boolean;
  featureError: string | null;
}

export default function IdeaCard({
  item,
  number,
  scriptingNow,
  onWriteScript,
  onOpenScript,
  onToggleFeatured,
  featureBusy,
  featureError,
}: IdeaCardProps) {
  const { concept, timeline } = item;
  const state = scriptState(item, scriptingNow);
  const compact = state !== "scripted";
  const parsed = parseIdeaSummary(concept.summary);
  const chips = [ideaCheckChip(timeline), ideaVideoChip(timeline)].filter((chip): chip is Chip => chip !== null);
  const videoFormat = formatLabel(timeline?.format ?? concept.format);
  // Only a script in the kho: say where it is, not that the idea has no script.
  const inKho = state === "none" && !timeline && Boolean(item.archivedTimeline);
  const reason = inKho ? KHO_REASON : ideaReason(state === "scripting" ? "scripting" : concept.status, Boolean(timeline));

  return (
    <div
      data-testid="idea-card"
      className={`rounded-2xl border border-slate-800 hover:border-slate-700 flex flex-col gap-2.5 ${
        compact ? "p-3.5" : "p-5"
      }`}
    >
      <div className="flex flex-wrap items-center gap-2">
        <span
          data-testid="idea-number"
          className="inline-flex items-center px-2 py-1 rounded-lg text-xs font-black bg-slate-800 text-white border border-slate-700"
        >
          #{number}
        </span>
        <ChipBadge chip={inKho ? KHO_CHIP : ideaScriptChip(state)} strong />
        {chips.map((chip) => (
          <ChipBadge key={chip.label} chip={chip} />
        ))}
        {isRendered(timeline) && <ChipBadge chip={{ label: "Đã dựng", tone: "green" }} />}
        {timeline?.featured && <ChipBadge chip={{ label: "Được chọn", tone: "amber" }} />}
        <span data-testid="idea-time" title="Ngày giờ tạo (giờ Việt Nam)" className="ml-auto text-[11px] font-mono text-slate-400">
          {formatStamp(concept.created_at)}
        </span>
        {timeline && (
          <button
            type="button"
            aria-label={timeline.featured ? "Bỏ chọn kịch bản này" : "Chọn kịch bản này"}
            aria-pressed={timeline.featured}
            disabled={featureBusy}
            onClick={() => onToggleFeatured(timeline.id, !timeline.featured)}
            className={`p-1 rounded-lg border disabled:opacity-50 ${
              timeline.featured
                ? "bg-amber-500/10 border-amber-500/40 text-amber-300"
                : "bg-slate-800 border-slate-700 text-slate-400 hover:text-amber-300"
            }`}
          >
            <Star className={`w-4 h-4 ${timeline.featured ? "fill-amber-300" : ""}`} aria-hidden />
          </button>
        )}
      </div>
      {featureError && (
        <p role="alert" className="text-red-400 text-[11px]">
          {featureError}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <span className="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-orange-500/10 text-orange-400 border border-orange-500/20">
          {pillarLabel(concept.pillar)}
        </span>
        {videoFormat && (
          <span className="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-sky-500/10 text-sky-300 border border-sky-500/20">
            {videoFormat}
          </span>
        )}
      </div>
      <h3 className="text-base font-bold text-white leading-snug">{parsed.title}</h3>
      {parsed.hook && (
        <p className="text-sm leading-snug">
          <span className="mr-2 text-[10px] font-bold uppercase tracking-wider text-orange-400">Chữ mở đầu</span>
          <span className="italic text-amber-200">{parsed.hook}</span>
        </p>
      )}
      <IdeaBody text={parsed.body} lines={compact ? 2 : 3} />
      {reason && (
        <p data-testid="idea-reason" className="text-xs text-slate-400">
          {reason}
        </p>
      )}
      <div className="pt-2 border-t border-slate-800 flex flex-wrap gap-2">
        {timeline ? (
          <button
            type="button"
            onClick={() => onOpenScript(timeline.id)}
            className="w-full sm:w-auto px-3.5 py-2 rounded-xl bg-orange-600 hover:bg-orange-500 text-white text-xs font-bold"
          >
            Mở kịch bản
          </button>
        ) : inKho ? (
          <Link
            href="/videos?tab=kho"
            aria-label={`Mở kho: ${parsed.title}`}
            className="w-full sm:w-auto text-center px-3.5 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-orange-300 border border-orange-500/40 text-xs font-bold"
          >
            Mở kho
          </Link>
        ) : state === "none" && concept.status === "proposed" ? (
          <button
            type="button"
            onClick={() => onWriteScript(concept.id)}
            className="w-full sm:w-auto px-3.5 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-orange-300 border border-orange-500/40 text-xs font-bold"
          >
            Viết kịch bản
          </button>
        ) : null}
      </div>
    </div>
  );
}
