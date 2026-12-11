"use client";

import React from "react";
import Link from "next/link";
import type { Gate } from "./storyboardModel";
import {
  OPEN_EDITOR_LABEL,
  SENDING_LABEL,
  SEND_AI_LABEL,
  WHOLE_NOTE_LABEL,
  WHOLE_NOTE_PLACEHOLDER,
  countsText,
  haveCountText,
  missingCountText,
} from "./storyboardText";
import { BTN, FOCUS } from "./ui";

export interface StoryboardFooterProps {
  counts: { keep: number; change: number; left: number } | null;
  /** Chưa có bảng: số cảnh kho đã có (kiểm kho báo), để ghi "4 cảnh đã có · 2 cảnh thiếu". */
  have: number | null;
  missing: number;
  whole: string;
  onWhole: (text: string) => void;
  wholeRef: React.RefObject<HTMLInputElement | null>;
  canSend: boolean;
  sending: boolean;
  onSend: () => void;
  gate: Gate;
  approving: boolean;
  onApprove: () => void;
  /** Đã có kịch bản của ý tưởng này: thay nút OK bằng đường mở màn biên tập. */
  timelineId: string | null;
  notice: string | null;
  /** Vì sao "Gửi AI chỉnh ý tưởng" đang khoá (hiện khi rê chuột, không chiếm chỗ). */
  sendHint: string | null;
  error: string | null;
}

/** Chân màn duyệt: đếm hợp / cần đổi / chưa xem, góp ý cả ý tưởng, "Gửi AI chỉnh ý tưởng", "OK, chuyển sang biên tập". */
export default function StoryboardFooter(props: StoryboardFooterProps) {
  const { counts, missing, whole, canSend, gate } = props;
  const words = counts ? countsText(counts.keep, counts.change, counts.left) : null;
  return (
    <div className="flex-none border-t border-ed-line bg-[#1C1613]">
      <div className="flex items-center gap-2.5 px-[18px] py-2.5">
        <span className="whitespace-nowrap text-[13px]">
          {words ? (
            <>
              <span className="text-ed-ok">{words.keep}</span> · <span className="text-ed-warn">{words.change}</span> ·{" "}
              <span className="text-ed-muted">{words.left}</span>
            </>
          ) : null}
          {props.have !== null ? <span className="text-ed-ok">{haveCountText(props.have)}</span> : null}
          {missing > 0 ? (
            <>
              {words || props.have !== null ? " · " : ""}
              <span className="text-ed-warn">{missingCountText(missing)}</span>
            </>
          ) : null}
        </span>
        <label htmlFor="board-whole-note" className="sr-only">
          {WHOLE_NOTE_LABEL}
        </label>
        <input
          id="board-whole-note"
          ref={props.wholeRef}
          type="text"
          value={whole}
          maxLength={1000}
          onChange={(event) => props.onWhole(event.target.value)}
          placeholder={WHOLE_NOTE_PLACEHOLDER}
          className={`min-h-10 min-w-[220px] flex-1 rounded-[10px] border border-ed-line2 bg-ed-sub px-3 text-[13px] text-ed-text placeholder:text-ed-faint ${FOCUS}`}
        />
        <button
          type="button"
          disabled={!canSend || props.sending}
          title={props.sendHint ?? undefined}
          aria-busy={props.sending}
          onClick={props.onSend}
          className={`${BTN} min-h-10 whitespace-nowrap border-ed-line2 bg-ed-sub text-ed-text ${FOCUS}`}
        >
          {props.sending ? SENDING_LABEL : SEND_AI_LABEL}
        </button>
        {props.timelineId ? (
          <Link
            href={`/edit?timeline=${encodeURIComponent(props.timelineId)}`}
            className={`inline-flex min-h-10 items-center whitespace-nowrap rounded-[10px] bg-ed-primary px-[18px] text-sm font-semibold text-white no-underline hover:brightness-110 ${FOCUS}`}
          >
            {OPEN_EDITOR_LABEL}
          </Link>
        ) : (
          <button
            type="button"
            disabled={!gate.enabled || props.approving}
            aria-busy={props.approving}
            aria-describedby={gate.reason ? "board-gate-reason" : undefined}
            onClick={props.onApprove}
            className={`inline-flex min-h-10 items-center whitespace-nowrap rounded-[10px] border px-[18px] text-sm font-semibold transition hover:brightness-110 disabled:cursor-not-allowed ${FOCUS} ${
              gate.enabled ? "border-ed-primary bg-ed-primary text-white" : "border-ed-line2 bg-ed-sub text-ed-muted opacity-80"
            }`}
          >
            {props.approving ? SENDING_LABEL : gate.label}
          </button>
        )}
      </div>
      {!props.timelineId && gate.reason ? (
        <p id="board-gate-reason" className="m-0 px-[18px] pb-2 text-xs text-ed-warn">
          {gate.reason}
        </p>
      ) : null}
      {props.notice ? <p className="m-0 px-[18px] pb-2 text-xs text-ed-accent">{props.notice}</p> : null}
      {props.error ? (
        <p role="alert" className="m-0 px-[18px] pb-2 text-xs text-ed-bad">
          {props.error}
        </p>
      ) : null}
    </div>
  );
}
