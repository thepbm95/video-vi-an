"use client";

import React, { useState } from "react";
import CostConfirm from "@/features/editor/CostConfirm";
import AnimatedMaker from "@/features/editor/addScene/AnimatedMaker";
import { ANIM_MAKE_BUTTON, ANIM_RECHECKING } from "@/features/editor/addScene/addSceneText";
import { recheckCoverage } from "@/lib/api";
import { staffError } from "../v3/staffError";
import type { RowModel, SuggestionModel, Verdict } from "./storyboardModel";
import {
  IN_LIBRARY_BADGE,
  MISSING_BADGE,
  RECHECK_FAILED_TEXT,
  ROW_ANIMATED_BUTTON,
  ROW_ANIMATED_HIDE,
  NEAR_BUTTON,
  NEAR_HIDE,
  NEAR_NONE,
  NEAR_PICTURE_ALT,
  NEED_PREFIX,
  NO_TEXT,
  ROW_EFFECT,
  ROW_TEXT,
  ROW_TRANSITION,
  ROW_WHAT,
  SHOT_NOTE_PLACEHOLDER,
  SUGGEST_FLOW_COST,
  SUGGEST_FLOW_CREDITS,
  SUGGEST_FLOW_QUESTION,
  SUGGEST_FLOW_YES,
  SUGGEST_NOT_USED,
  SUGGEST_SAVE_FAILED_TEXT,
  SUGGEST_SKIP,
  SUGGEST_SKIPPED,
  SUGGEST_UNDO,
  SUGGEST_USE,
  SUGGEST_USED,
  VERDICT_CHANGE,
  VERDICT_KEEP,
  shotNoteLabel,
} from "./storyboardText";
import { BTN, FOCUS, SMALL_TEXT_SHADOW } from "./ui";

export type SuggestChoice = "used" | "skipped";

export interface ShotRowProps {
  row: RowModel;
  verdict: Verdict | undefined;
  note: string;
  onVerdict: (verdict: Verdict) => void;
  onNote: (text: string) => void;
  /** Chip đã chọn "Bỏ qua" (máy chủ chỉ giữ "Dùng"; "Bỏ qua" chỉ hiện trên màn này). */
  skipped: Record<string, boolean | undefined>;
  /** Lưu quyết định về một chip ở máy chủ; ném lỗi nếu không lưu được. `null` = Hoàn tác. */
  onChoice: (item: SuggestionModel, choice: SuggestChoice | null) => Promise<void>;
  /** Ý tưởng của bảng: cảnh thiếu của bảng có nút làm thẻ hoạt hoạ gắn thẳng vào cảnh đó. Không có thì không hiện nút. */
  conceptId?: string;
  /** Thẻ hoạt hoạ đã vào bảng (máy chủ đã nhận vào cảnh này): đọc lại bảng. */
  onCardMade?: () => void;
}

function CameraOff() {
  return (
    <svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#E0A84F" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
      <path d="M3 7h10a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" />
      <path d="m15 11 6-3v8l-6-3" />
      <path d="M3 3l18 18" />
    </svg>
  );
}

function Suggestion({ item, choice, onChoice }: { item: SuggestionModel; choice: SuggestChoice | undefined; onChoice: ShotRowProps["onChoice"] }) {
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const flow = item.kind === "flow";
  const choose = async (next: SuggestChoice | null) => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await onChoice(item, next);
    } catch (err) {
      setError(staffError(err, SUGGEST_SAVE_FAILED_TEXT).text);
    } finally {
      setBusy(false);
    }
  };
  const stateText = choice === "used" ? SUGGEST_USED : choice === "skipped" ? SUGGEST_SKIPPED : SUGGEST_NOT_USED;
  return (
    <li className="flex flex-wrap items-center gap-2">
      <span className="rounded-full border border-ed-line2 bg-ed-sub px-2.5 py-0.5 text-xs text-ed-text" title={item.reason}>
        {item.label}
      </span>
      {flow ? (
        <span className="rounded-full border border-ed-cost/45 bg-ed-cost/10 px-2 text-xs leading-5 text-ed-cost">{SUGGEST_FLOW_COST}</span>
      ) : null}
      <span className="text-xs text-ed-muted">{stateText}</span>
      {choice ? (
        <button type="button" disabled={busy} onClick={() => void choose(null)} className={`${BTN} min-h-8 border-ed-line2 bg-transparent px-2 text-xs text-ed-accent disabled:opacity-[0.48] ${FOCUS}`}>
          {SUGGEST_UNDO}
        </button>
      ) : confirming ? null : (
        <>
          <button
            type="button"
            disabled={busy}
            onClick={() => (flow ? setConfirming(true) : void choose("used"))}
            className={`${BTN} min-h-8 border-ed-line2 bg-ed-sub px-2.5 text-xs text-ed-text disabled:opacity-[0.48] ${FOCUS}`}
          >
            {SUGGEST_USE}
          </button>
          <button type="button" disabled={busy} onClick={() => void choose("skipped")} className={`${BTN} min-h-8 border-ed-line2 bg-transparent px-2.5 text-xs text-ed-muted disabled:opacity-[0.48] ${FOCUS}`}>
            {SUGGEST_SKIP}
          </button>
        </>
      )}
      {flow && confirming ? (
        <div className="w-full">
          <CostConfirm
            cost={SUGGEST_FLOW_CREDITS}
            question={SUGGEST_FLOW_QUESTION}
            yesLabel={SUGGEST_FLOW_YES}
            onConfirm={() => {
              setConfirming(false);
              void choose("used");
            }}
            onCancel={() => setConfirming(false)}
          />
        </div>
      ) : null}
      {error ? (
        <span role="alert" className="w-full text-xs text-ed-bad">
          {error}
        </span>
      ) : null}
    </li>
  );
}

function Picture({ row }: { row: RowModel }) {
  if (row.kind === "missing") {
    return (
      <span className="flex h-[100px] w-14 items-center justify-center rounded-lg border border-dashed border-ed-warn/60 bg-ed-warn/[0.06]">
        <CameraOff />
      </span>
    );
  }
  if (!row.imageUrl) {
    // In the library but no picture of it here (the check lists scenes, not frames): not a black box.
    return <span aria-hidden="true" className="block h-11 w-14 rounded-lg border border-ed-line bg-ed-sub" />;
  }
  return (
    <span className="relative block h-[100px] w-14 overflow-hidden rounded-lg bg-black">
      {row.imageUrl ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={row.imageUrl} alt={row.what} className="absolute inset-0 h-full w-full object-cover" />
      ) : null}
    </span>
  );
}

/** Một hàng cảnh: ảnh, nội dung, chữ trên hình, hiệu ứng, chuyển cảnh, giây, Hợp/Đổi và ô góp ý. Cảnh thiếu có viền hổ phách, không ảnh giả. */
export default function ShotRow({ row, verdict, note, onVerdict, onNote, skipped, onChoice, conceptId, onCardMade }: ShotRowProps) {
  const [nearOpen, setNearOpen] = useState(false);
  const [cardOpen, setCardOpen] = useState(false);
  const canMakeCard = row.boardPending && Boolean(conceptId);
  // Thẻ xong và có cảnh: máy chủ nhận nó vào cảnh này khi kiểm lại. Ý không có danh sách cảnh để kiểm (409) thì bảng vẫn đã nhận.
  const cardMade = async () => {
    try {
      await recheckCoverage(conceptId as string);
    } catch (err) {
      if ((err as { code?: unknown } | null)?.code !== "coverage_no_shots") throw new Error(staffError(err, RECHECK_FAILED_TEXT).text);
    }
    onCardMade?.();
  };
  const missing = row.kind === "missing";
  const toggle = (value: Verdict, on: boolean, tone: string) =>
    `${BTN} min-h-9 text-[13px] font-semibold ${FOCUS} ${on ? `bg-ed-sel text-ed-text ${tone}` : "border-ed-line2 bg-transparent text-ed-muted"}`;

  return (
    <li
      data-row={row.index}
      data-missing={missing ? "true" : undefined}
      className={`grid items-start gap-3 border-b border-ed-line py-2.5 ${missing ? "grid-cols-[26px_56px_minmax(0,1fr)_220px]" : "grid-cols-[26px_56px_minmax(0,1fr)_92px]"} ${
        missing ? "my-1 rounded-[10px] border border-ed-warn/45 border-l-[3px] border-l-ed-warn bg-ed-warn/[0.06] px-2" : verdict === "doi" ? "bg-ed-warn/5" : ""
      }`}
    >
      <span className="pt-1 text-center text-[13px] font-semibold text-ed-muted">{row.number}</span>
      <Picture row={row} />
      <div className="flex min-w-0 flex-col gap-1.5">
        <div>
          <span className="text-xs text-ed-muted">{missing ? `${NEED_PREFIX} · ` : `${ROW_WHAT} · `}</span>
          <span className="text-[13px]">{row.what}</span>
        </div>
        {row.kind !== "covered" && !missing ? (
          <div className="grid grid-cols-[1.3fr_1fr_1fr] gap-2.5">
            <div className="min-w-0">
              <div className="text-xs text-ed-muted">{ROW_TEXT}</div>
              {row.text ? (
                <span
                  className="mt-0.5 inline-block max-w-full rounded-md bg-ed-sel px-2 py-0.5 font-ed-display text-[15px] font-extrabold leading-tight text-white"
                  style={{ textShadow: SMALL_TEXT_SHADOW }}
                >
                  {row.text}
                </span>
              ) : (
                <div className="text-[13px] text-ed-muted">{NO_TEXT}</div>
              )}
            </div>
            <div className="min-w-0">
              <div className="text-xs text-ed-muted">{ROW_EFFECT}</div>
              <div className="text-[13px]">{row.effect}</div>
            </div>
            <div className="min-w-0">
              <div className="text-xs text-ed-muted">{ROW_TRANSITION}</div>
              <div className="text-[13px]">{row.transition}</div>
            </div>
          </div>
        ) : null}
        {canMakeCard && cardOpen ? (
          <div data-testid="row-animated" className="max-w-2xl border-t border-ed-line pt-2">
            <AnimatedMaker conceptId={conceptId} boardShot={row.index} actionLabel={ANIM_MAKE_BUTTON} finishingText={ANIM_RECHECKING} finishFailedText={RECHECK_FAILED_TEXT} onMade={cardMade} />
          </div>
        ) : null}
        {row.warnings.map((warning) => (
          <p key={warning} className="m-0 text-xs text-ed-warn">
            {warning}
          </p>
        ))}
        {row.suggestions.length > 0 ? (
          <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
            {row.suggestions.map((item) => (
              <Suggestion key={item.key} item={item} choice={item.used ? "used" : skipped[item.key] ? "skipped" : undefined} onChoice={onChoice} />
            ))}
          </ul>
        ) : null}
        {row.reviewable ? (
          <div>
            <label htmlFor={`shot-note-${row.index}`} className="sr-only">
              {shotNoteLabel(row.number)}
            </label>
            <input
              id={`shot-note-${row.index}`}
              type="text"
              value={note}
              maxLength={1000}
              onChange={(event) => onNote(event.target.value)}
              placeholder={SHOT_NOTE_PLACEHOLDER}
              className={`box-border min-h-[34px] w-full rounded-lg border border-ed-line2 bg-ed-sub px-2.5 text-[13px] text-ed-text placeholder:text-ed-faint ${FOCUS}`}
            />
          </div>
        ) : null}
      </div>
      <div className="flex flex-col items-stretch gap-1.5">
        {row.seconds ? <span className="text-right text-xs tabular-nums text-ed-muted">{row.seconds}</span> : null}
        {row.reviewable ? (
          <>
            <button type="button" aria-pressed={verdict === "hop"} onClick={() => onVerdict("hop")} className={toggle("hop", verdict === "hop", "border-ed-ok")}>
              {VERDICT_KEEP}
            </button>
            <button type="button" aria-pressed={verdict === "doi"} onClick={() => onVerdict("doi")} className={toggle("doi", verdict === "doi", "border-ed-warn")}>
              {VERDICT_CHANGE}
            </button>
          </>
        ) : null}
        {missing ? (
          <>
            <span className="self-end rounded-full bg-ed-warn/[0.14] px-2 py-0.5 text-xs font-medium text-ed-warn">{MISSING_BADGE}</span>
            {canMakeCard ? (
              <button type="button" aria-expanded={cardOpen} onClick={() => setCardOpen((value) => !value)} className={`${BTN} min-h-[30px] border-ed-line2 bg-ed-sub px-2 text-xs text-ed-text ${FOCUS}`}>
                {cardOpen ? ROW_ANIMATED_HIDE : ROW_ANIMATED_BUTTON}
              </button>
            ) : null}
            {row.near ? (
              <button type="button" aria-expanded={nearOpen} onClick={() => setNearOpen((value) => !value)} className={`${BTN} min-h-[30px] border-ed-line2 bg-ed-panel px-2 text-xs text-ed-text ${FOCUS}`}>
                {nearOpen ? NEAR_HIDE : NEAR_BUTTON}
              </button>
            ) : (
              <span className="text-right text-xs text-ed-muted">{NEAR_NONE}</span>
            )}
          </>
        ) : null}
        {row.kind === "covered" ? <span className="self-end text-xs text-ed-ok">{IN_LIBRARY_BADGE}</span> : null}
        {missing && row.near && nearOpen ? (
          <div className="flex gap-2 rounded-lg border border-ed-line bg-ed-bg/60 p-1.5">
            {row.near.imageUrl ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img src={row.near.imageUrl} alt={NEAR_PICTURE_ALT} className="h-[52px] w-[30px] flex-none rounded object-cover" />
            ) : null}
            <span className="text-xs text-ed-muted">{row.near.sentence}</span>
          </div>
        ) : null}
      </div>
    </li>
  );
}
