"use client";

import Link from "next/link";
import { useState } from "react";
import { PENDING_FOOTER_ARIA, pendingFooterText } from "../editorText";
import type { TimelineEditor } from "../useTimelineEditor";
import DiffPanel from "./DiffPanel";
import {
  CHECK_AGAIN_LABEL,
  DIFF_BUTTON_LABEL,
  DONE_NO_LINK_TEXT,
  DONE_TEXT,
  OPEN_NEW_HREF,
  OPEN_NEW_LABEL,
  POLL_FAILED_TEXT,
  SEND_HELP,
  SEND_APPLIED_ONLY_TEXT,
  SEND_HELP_ARIA,
  SEND_NOTHING_HINT,
  SEND_OFF_HINT,
  SENDING_LABEL,
  WORKING_TEXT,
  sendAllLabel,
  sentLabel,
} from "./footerText";
import { isBatchEmpty } from "./reviseApi";
import { useReviseSend } from "./useReviseSend";

interface EditorFooterProps {
  timelineId: string;
  editor: TimelineEditor;
  /** Chế độ Đầy đủ: mới có nút "Xem AI đã đổi gì" (như thiết kế v3). */
  full: boolean;
  /** Cờ `editorBatchRevise`: tắt thì nút gửi khoá (máy viết lại chưa đọc góp ý gom). */
  batchRevise: boolean;
  /** Địa chỉ video bản đang xem, cho "So trước / sau". */
  currentVideoUrl?: string | null;
}

const FOCUS = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent";

/**
 * Thanh dưới cùng (task U9): "N góp ý đang chờ", "Gửi AI sửa tất cả (N)" (gọi đúng một lần, khoá khi đang gửi),
 * "AI đang sửa…" (hỏi theo chu kỳ, vẫn xem được cảnh khác) và "Xem AI đã đổi gì" kèm so trước/sau.
 * Không dùng thẻ footer để màn không có chân trang của trang.
 */
export default function EditorFooter({ timelineId, editor, full, batchRevise, currentVideoUrl = null }: EditorFooterProps) {
  const total = editor.pending.total;
  const [helpOpen, setHelpOpen] = useState(false);
  const [diffOpen, setDiffOpen] = useState(false);
  const { view, send, recheck } = useReviseSend({
    timelineId,
    enabled: batchRevise,
    getBatch: editor.batch,
    count: total,
    onSent: editor.actions.markSent,
  });

  const sendable = view.kind === "idle" || view.kind === "failed";
  // Góp ý chờ chỉ là chuyển cảnh / hiệu ứng (đã áp ngay): báo sớm, không gửi một lô rỗng.
  const appliedOnly = total > 0 && sendable && isBatchEmpty(editor.batch());
  const canSend = batchRevise && total > 0 && sendable && !appliedOnly;
  const sendText =
    view.kind === "sending" ? SENDING_LABEL : view.kind === "working" || view.kind === "recheck" || view.kind === "done" ? sentLabel(view.count) : sendAllLabel(total);
  const sendHint = !batchRevise
    ? SEND_OFF_HINT
    : appliedOnly
      ? SEND_APPLIED_ONLY_TEXT
      : total === 0 && view.kind !== "working"
        ? SEND_NOTHING_HINT
        : undefined;

  const counting = view.kind === "idle" || view.kind === "sending" || view.kind === "failed";

  return (
    <div className="relative box-border flex h-[52px] flex-none items-center gap-3 whitespace-nowrap border-t border-ed-line bg-ed-panel px-4">
      <span role="status" aria-label={PENDING_FOOTER_ARIA} className="inline-flex min-w-0 items-center gap-3">
        {counting ? (
          <>
            <span className="inline-flex flex-none items-center gap-2 font-semibold">
              <span aria-hidden="true" className={`h-[9px] w-[9px] rounded-full ${total > 0 ? "bg-ed-bad" : "bg-ed-faint"}`} />
              {pendingFooterText(total)}
            </span>
            {editor.summary !== "" ? <span className="min-w-0 overflow-hidden text-ellipsis text-xs text-ed-muted">{editor.summary}</span> : null}
            {appliedOnly ? <span className="min-w-0 overflow-hidden text-ellipsis text-xs text-ed-muted">{SEND_APPLIED_ONLY_TEXT}</span> : null}
          </>
        ) : view.kind === "done" ? (
          <>
            <span className="inline-flex items-center gap-2 font-medium text-ed-accent">
              <span data-testid="done-dot" aria-hidden="true" className="h-2 w-2 flex-none rounded-full bg-ed-ok" />
              <span>{view.timelineId ? DONE_TEXT : DONE_NO_LINK_TEXT}</span>
            </span>
            {view.timelineId ? (
              <Link href={OPEN_NEW_HREF(view.timelineId)} className={`inline-flex min-h-9 items-center rounded-[10px] border border-ed-primary bg-ed-primary px-3.5 text-[13px] font-semibold text-white no-underline hover:brightness-110 ${FOCUS}`}>
                {OPEN_NEW_LABEL}
              </Link>
            ) : null}
          </>
        ) : (
          <span className="inline-flex items-center gap-2 font-medium text-ed-accent">
            <span aria-hidden="true" className="h-[9px] w-[9px] animate-pulse rounded-full bg-ed-accent" />
            {WORKING_TEXT}
          </span>
        )}
      </span>
      {view.kind === "failed" ? (
        <span role="alert" className="min-w-0 overflow-hidden text-ellipsis text-xs text-ed-bad">
          {view.message}
        </span>
      ) : null}
      {view.kind === "recheck" ? (
        <span role="alert" className="inline-flex min-w-0 items-center gap-2 text-xs text-ed-warn">
          {POLL_FAILED_TEXT}
          <button type="button" onClick={recheck} className={`min-h-8 rounded-[9px] border border-ed-line2 bg-ed-sub px-2.5 text-xs font-medium text-ed-text hover:brightness-125 ${FOCUS}`}>
            {CHECK_AGAIN_LABEL}
          </button>
        </span>
      ) : null}
      <button
        type="button"
        aria-label={SEND_HELP_ARIA}
        aria-expanded={helpOpen}
        onClick={() => setHelpOpen((value) => !value)}
        className={`h-8 w-8 flex-none rounded-full border border-ed-line2 bg-transparent text-[13px] font-semibold text-ed-muted transition hover:brightness-125 ${FOCUS}`}
      >
        ?
      </button>
      {helpOpen ? <span className="min-w-0 overflow-hidden text-ellipsis text-xs text-ed-accent">{SEND_HELP}</span> : null}
      <span className="flex-1" />
      {full ? (
        <button
          type="button"
          aria-expanded={diffOpen}
          onClick={() => setDiffOpen((value) => !value)}
          className={`min-h-9 rounded-[10px] border border-ed-line2 bg-ed-sub px-3 text-[13px] font-medium text-ed-text transition hover:brightness-125 ${FOCUS}`}
        >
          {DIFF_BUTTON_LABEL}
        </button>
      ) : null}
      <button
        type="button"
        disabled={!canSend}
        title={sendHint}
        onClick={() => void send()}
        className={`min-h-10 rounded-[10px] border border-ed-primary bg-ed-primary px-5 text-sm font-semibold text-white transition enabled:hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-[0.48] disabled:text-ed-text ${FOCUS}`}
      >
        {sendText}
      </button>
      {full && diffOpen ? <DiffPanel timelineId={timelineId} currentVideoUrl={currentVideoUrl} onClose={() => setDiffOpen(false)} /> : null}
    </div>
  );
}
