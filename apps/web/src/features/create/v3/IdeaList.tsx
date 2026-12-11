"use client";

import React from "react";
import { formatLabel } from "@/lib/labels";
import HelpButton from "@/features/editor/HelpButton";
import { parseIdeaSummary } from "../ideaCards";
import {
  CREATE_IDEAS_HELP_ARIA,
  CREATE_IDEAS_HELP_TEXT,
  IDEAS_EMPTY_TEXT,
  IDEAS_HEADING,
  IDEAS_LIST_ARIA,
  IDEAS_LOADING_TEXT,
  IDEA_BUSY_NOTE,
  IDEA_COVERAGE_OK_CHIP,
  IDEA_MISSING_UNKNOWN_CHIP,
  IDEA_NO_BOARD_TEXT,
  IDEA_SCRIPTED_CHIP,
  IDEA_SCRIPTING_CHIP,
  MORE_IDEAS_LABEL,
  ideaMeta,
  ideaMissingChip,
} from "./createText";
import type { IdeaItem } from "./useIdeas";

const FOCUS = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent";
const HOOK_SHADOW = "1px 1px 0 #6E453B, -1px 1px 0 #6E453B, 1px -1px 0 #6E453B, -1px -1px 0 #6E453B";

type Tone = "plain" | "ok" | "warn";
const TONE: Record<Tone, string> = {
  plain: "border-ed-line2 text-ed-accent",
  ok: "border-ed-ok/45 bg-ed-ok/10 text-ed-ok",
  warn: "border-ed-warn/45 bg-ed-warn/10 text-ed-warn",
};

function Pill({ tone, children }: { tone: Tone; children: React.ReactNode }) {
  return <span className={`rounded-full border px-2 text-xs leading-5 ${TONE[tone]}`}>{children}</span>;
}

/** Chip kiểm kho của một ý tưởng: chỉ hiện khi ý đã được kiểm (không bịa trạng thái). */
export function coveragePill(item: IdeaItem, live?: LiveCoverage): { tone: Tone; label: string } | null {
  // Ý đang mở: số liệu của bảng bên phải (cùng nguồn) đè số đã lưu trong danh sách.
  const { coverage_ok: ok, coverage_missing: missing } = live ? { coverage_ok: live.ok, coverage_missing: live.missing } : item.concept;
  if (ok === true) return { tone: "ok", label: IDEA_COVERAGE_OK_CHIP };
  if (ok === false) return { tone: "warn", label: missing && missing > 0 ? ideaMissingChip(missing) : IDEA_MISSING_UNKNOWN_CHIP };
  return null;
}

/** Kết quả kiểm kho mới nhất của một ý tưởng đang mở ở bảng phải. */
export interface LiveCoverage {
  ok: boolean;
  missing: number;
}

export interface IdeaListProps {
  items: IdeaItem[];
  loading: boolean;
  selectedId: string | null;
  onPick: (conceptId: string) => void;
  /** "Lên ý tưởng khác": gửi lại như nút Xem ý tưởng trước. */
  onMore: () => void;
  moreDisabled: boolean;
  /** Ý tưởng đang được AI chỉnh (có việc chạy). */
  busyIds?: readonly string[];
  /** Kiểm kho đang hiện ở bảng phải, theo mã ý tưởng: thẻ trái đọc cùng số với bảng phải. */
  liveCoverage?: Readonly<Record<string, LiveCoverage | undefined>>;
  /** Không tải được danh sách: câu báo lỗi. Danh sách còn trống thì chỉ hiện khối này, không kèm câu "chưa có ý tưởng" (U-polish mục 28). */
  error?: string | null;
}

export default function IdeaList({ items, loading, selectedId, onPick, onMore, moreDisabled, busyIds = [], liveCoverage = {}, error = null }: IdeaListProps) {
  return (
    <section aria-labelledby="ideas-title" className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="ideas-title" className="m-0 flex-1 text-[15px] font-semibold">
          {IDEAS_HEADING} ({items.length})
        </h2>
        <button
          type="button"
          disabled={moreDisabled}
          onClick={onMore}
          className={`min-h-9 rounded-[10px] border border-ed-line2 bg-ed-panel px-3 text-xs text-ed-text transition hover:brightness-125 disabled:cursor-not-allowed disabled:opacity-[0.48] ${FOCUS}`}
        >
          {MORE_IDEAS_LABEL}
        </button>
        <HelpButton label={CREATE_IDEAS_HELP_ARIA}>{CREATE_IDEAS_HELP_TEXT}</HelpButton>
      </div>

      {loading && items.length === 0 ? <p className="m-0 text-xs text-ed-muted">{IDEAS_LOADING_TEXT}</p> : null}
      {!loading && items.length === 0 && !error ? <p className="m-0 text-xs text-ed-muted">{IDEAS_EMPTY_TEXT}</p> : null}
      {error ? (
        <p role="alert" className="m-0 rounded-[10px] border border-[rgba(217,119,74,0.4)] bg-[rgba(217,119,74,0.1)] px-3 py-2.5 text-xs text-ed-text">
          {error}
        </p>
      ) : null}

      <ul aria-label={IDEAS_LIST_ARIA} className="m-0 flex list-none flex-col gap-2 p-0">
        {items.map((item) => {
          const { concept } = item;
          const parsed = parseIdeaSummary(concept.summary);
          const picked = concept.id === selectedId;
          const pill = coveragePill(item, liveCoverage[concept.id]);
          const fmt = formatLabel(concept.format);
          const hasBoard = concept.shot_count != null && concept.duration_seconds != null;
          return (
            <li key={concept.id}>
              <button
                type="button"
                aria-pressed={picked}
                onClick={() => onPick(concept.id)}
                className={`flex w-full items-start gap-3 rounded-xl border-2 p-2.5 text-left transition hover:brightness-110 ${FOCUS} ${
                  picked ? "border-ed-accent bg-ed-sub" : "border-ed-line bg-ed-panel"
                }`}
              >
                <span className="relative block h-[103px] w-[58px] flex-none overflow-hidden rounded-lg bg-black">
                  {concept.cover_url ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img src={concept.cover_url} alt="" className="absolute inset-0 h-full w-full object-cover" />
                  ) : null}
                </span>
                <span className="flex min-w-0 flex-1 flex-col gap-1">
                  <span className="text-sm font-semibold text-ed-text">{parsed.title || "Ý tưởng chưa đặt tên"}</span>
                  {parsed.hook ? (
                    <span
                      className="font-ed-display text-[15px] font-extrabold leading-tight text-white"
                      style={{ textShadow: HOOK_SHADOW }}
                    >
                      “{parsed.hook}”
                    </span>
                  ) : null}
                  <span className="flex flex-wrap gap-1">
                    {fmt ? <Pill tone="plain">{fmt}</Pill> : null}
                    {pill ? <Pill tone={pill.tone}>{pill.label}</Pill> : null}
                    {item.timeline ? <Pill tone="ok">{IDEA_SCRIPTED_CHIP}</Pill> : null}
                    {!item.timeline && concept.status === "scripting" ? <Pill tone="warn">{IDEA_SCRIPTING_CHIP}</Pill> : null}
                  </span>
                  <span className="text-xs text-ed-muted">
                    {hasBoard ? ideaMeta(concept.shot_count ?? 0, concept.duration_seconds ?? 0) : IDEA_NO_BOARD_TEXT}
                    {busyIds.includes(concept.id) ? ` · ${IDEA_BUSY_NOTE}` : ""}
                  </span>
                </span>
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
