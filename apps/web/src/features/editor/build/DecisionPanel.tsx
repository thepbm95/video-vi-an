"use client";

import { useState } from "react";
import Link from "next/link";
import type { RenderStatus, ReviewDetail } from "@/lib/api";
import { friendlyJobError } from "@/lib/labels";
import { getReviewCaptionUrl, getReviewCoverUrl, getReviewVideoUrl } from "@/lib/api";
import Notice from "@/features/create/Notice";
import { canSendRevision, reasonChips, revisionNote } from "./buildModel";
import type { ReviewDecisionState } from "./useReviewDecision";
import {
  APPROVE_FOOT,
  APPROVE_NOTE_LABEL,
  APPROVE_SEND,
  CAPTION_EMPTY,
  HASHTAGS_ARIA,
  CAPTION_TITLE,
  CHOICE_ARIA,
  CHOICE_FIX,
  CHOICE_OK,
  COVER_ALT,
  COVER_MISSING,
  DECISION_STEP,
  DECISION_TITLE,
  DECISION_WAIT,
  DOWNLOAD_CAPTION,
  DOWNLOAD_COVER,
  DOWNLOAD_TITLE,
  DOWNLOAD_VIDEO,
  EXPORTING_TEXT,
  EXPORT_FAILED,
  EXPORT_UNKNOWN,
  NEEDS_FIX_NOTE,
  NOTE_LABEL,
  NOTE_PLACEHOLDER,
  OK_READY_NOTE,
  OK_READY_TITLE,
  OPEN_AI_LABEL,
  POLL_LOST,
  POLL_RETRY,
  REASON_CHIPS_ARIA,
  REASON_LABEL,
  REASON_SIDE,
  REJECTED_NOTE,
  REJECT_CANCEL,
  REJECT_LABEL,
  REJECT_LINK,
  REJECT_SEND,
  REPORT_LABEL,
  REQUEST_FOOT,
  REQUEST_NEED,
  REQUEST_READY,
  REQUEST_SEND,
  REVISE_HINT,
  REVISING_TEXT,
  REVISION_DONE_BEFORE,
  REVISION_DONE_LINK,
  REVISION_FAILED,
  SUMMARY_AI,
  SUMMARY_DISH,
  SUMMARY_VOICE,
  summaryAi,
  unclearDishWarning,
} from "./buildText";
import { BTN, BTN_OK, BTN_PRIMARY, BTN_SMALL, FOCUS, H2, INPUT, MUTED, NOTICE_WARN, PANEL } from "./buildStyle";
import { isJobFinished, resultTimelineId } from "@/lib/jobs";

export interface DecisionPanelProps {
  renderId: string | null;
  status: RenderStatus | null;
  review: ReviewDecisionState;
  /** Dòng tóm tắt món (đã dựng sẵn bằng `summaryDish`) và giọng đọc. */
  dishSummary: string;
  dishUnclear: number;
  voiceSummary: string;
  voiceChip: boolean;
  aiCount: number;
  detail: ReviewDetail | null;
  onOpenAi: () => void;
  onReport: () => void;
}

type Choice = "ok" | "fix";

/**
 * Cột phải. Chỉ hiện quyết định khi bản dựng đang chờ duyệt: Duyệt hoặc Yêu cầu sửa (bắt buộc chọn lý do hoặc ghi chữ).
 * Món chưa rõ KHÔNG khoá nút Duyệt, chỉ nhắc rằng món đó sẽ không có tên trên video.
 */
export default function DecisionPanel({ renderId, status, review, dishSummary, dishUnclear, voiceSummary, voiceChip, aiCount, detail, onOpenAi, onReport }: DecisionPanelProps) {
  const [choice, setChoice] = useState<Choice>("fix");
  const [reasons, setReasons] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [approveNote, setApproveNote] = useState("");
  const [rejecting, setRejecting] = useState(false);
  const [rejectNote, setRejectNote] = useState("");

  const awaiting = status === "awaiting_human_review" && renderId !== null;
  const locked = !awaiting || review.locked;
  const chips = reasonChips(voiceChip);
  const reasonsOk = canSendRevision(reasons, note);
  const toggleReason = (reason: string) => setReasons((now) => (now.includes(reason) ? now.filter((item) => item !== reason) : [...now, reason]));

  const summary = (
    <div className="flex flex-col gap-1.5 rounded-[10px] border border-ed-line bg-ed-sub px-3 py-2.5">
      <div className="flex items-center justify-between gap-2 text-[12.5px]">
        <span className={MUTED}>{SUMMARY_DISH}</span>
        <span className={`font-semibold ${dishUnclear > 0 ? "text-ed-warn" : "text-ed-ok"}`}>{dishSummary}</span>
      </div>
      <div className="flex items-center justify-between gap-2 text-[12.5px]">
        <span className={MUTED}>{SUMMARY_VOICE}</span>
        <span className="min-w-0 truncate font-medium">{voiceSummary}</span>
      </div>
      <div className="flex items-center justify-between gap-2 text-[12.5px]">
        <span className={MUTED}>{SUMMARY_AI}</span>
        <span className="text-ed-accent">
          {summaryAi(aiCount)}
          {aiCount > 0 ? (
            <>
              {" · "}
              <button type="button" onClick={onOpenAi} className={`border-0 bg-transparent p-0 text-ed-accent underline ${FOCUS}`}>
                {OPEN_AI_LABEL}
              </button>
            </>
          ) : null}
        </span>
      </div>
    </div>
  );

  const header = (
    <div className="flex items-center justify-between gap-2">
      <h2 className={H2}>{DECISION_TITLE}</h2>
      <span className="flex items-center gap-2">
        <span className={MUTED}>{DECISION_STEP}</span>
        {renderId ? (
          <button type="button" onClick={onReport} className={BTN_SMALL}>
            {REPORT_LABEL}
          </button>
        ) : null}
      </span>
    </div>
  );

  /* ---- Đã duyệt: chuyển sang tải về ---- */
  if (status === "approved" && renderId) {
    return (
      <section aria-label={DECISION_TITLE} className={`${PANEL} min-h-0 overflow-y-auto`}>
        {header}
        {summary}
        <CaptionBlock detail={detail} />
        <DownloadBlock renderId={renderId} detail={detail} review={review} />
        {review.error ? <Notice message={review.error} /> : null}
      </section>
    );
  }

  return (
    <section aria-label={DECISION_TITLE} className={`${PANEL} min-h-0 overflow-y-auto`}>
      {header}
      {summary}

      {awaiting ? <CaptionBlock detail={detail} /> : null}

      {status === "revision_requested" ? (
        <div className="flex flex-col gap-2">
          <p className="m-0 text-[13px] text-ed-text">{NEEDS_FIX_NOTE}</p>
          <button type="button" onClick={onOpenAi} className={BTN}>
            {OPEN_AI_LABEL}
          </button>
        </div>
      ) : null}
      {status === "rejected" ? <p className="m-0 text-[13px] text-ed-text">{REJECTED_NOTE}</p> : null}
      {!awaiting && status !== "revision_requested" && status !== "rejected" ? <p className={`m-0 ${MUTED}`}>{DECISION_WAIT}</p> : null}

      {awaiting ? (
        <>
          <div role="group" aria-label={CHOICE_ARIA} className="grid grid-cols-2 gap-2">
            <button
              type="button"
              aria-pressed={choice === "ok"}
              disabled={locked}
              onClick={() => setChoice("ok")}
              className={`inline-flex min-h-[46px] items-center justify-center gap-2 rounded-xl border-[1.5px] text-[13.5px] font-semibold disabled:opacity-[0.48] ${FOCUS} ${choice === "ok" ? "border-ed-ok bg-ed-sel text-ed-text" : "border-ed-line2 bg-ed-sub text-ed-muted"}`}
            >
              <span aria-hidden="true" className="inline-block h-2 w-2 rounded-full bg-ed-ok" />
              {CHOICE_OK}
            </button>
            <button
              type="button"
              aria-pressed={choice === "fix"}
              disabled={locked}
              onClick={() => setChoice("fix")}
              className={`inline-flex min-h-[46px] items-center justify-center gap-2 rounded-xl border-[1.5px] text-[13.5px] font-semibold disabled:opacity-[0.48] ${FOCUS} ${choice === "fix" ? "border-ed-bad bg-ed-sel text-ed-text" : "border-ed-line2 bg-ed-sub text-ed-muted"}`}
            >
              <span aria-hidden="true" className="inline-block h-2 w-2 rounded-full bg-ed-bad" />
              {CHOICE_FIX}
            </button>
          </div>

          {choice === "fix" && !rejecting ? (
            <div className="flex flex-col gap-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-ed-text">
                  {REASON_LABEL} <span className="text-ed-bad">*</span>
                </span>
                <span className={MUTED}>{REASON_SIDE}</span>
              </div>
              <div role="group" aria-label={REASON_CHIPS_ARIA} className="flex flex-wrap gap-1.5">
                {chips.map((reason) => (
                  <button
                    key={reason}
                    type="button"
                    aria-pressed={reasons.includes(reason)}
                    disabled={locked}
                    onClick={() => toggleReason(reason)}
                    className={`min-h-8 rounded-full border px-2.5 text-xs font-medium disabled:opacity-[0.48] ${FOCUS} ${reasons.includes(reason) ? "border-ed-bad bg-ed-bad/20 text-ed-text" : "border-ed-line2 bg-transparent text-ed-muted"}`}
                  >
                    {reason}
                  </button>
                ))}
              </div>
              <label htmlFor="build-fix-note" className={MUTED}>
                {NOTE_LABEL}
              </label>
              <textarea
                id="build-fix-note"
                rows={3}
                value={note}
                disabled={locked}
                placeholder={NOTE_PLACEHOLDER}
                onChange={(event) => setNote(event.target.value)}
                className={`${INPUT} resize-none py-2 leading-snug`}
              />
              <p className={`m-0 min-h-[18px] text-xs ${reasonsOk ? "text-ed-ok" : "text-ed-warn"}`}>{reasonsOk ? REQUEST_READY : REQUEST_NEED}</p>
              <p className={`m-0 mt-2 ${MUTED}`}>{REVISE_HINT}</p>
            </div>
          ) : null}

          {choice === "ok" && !rejecting ? (
            <div className="flex flex-col gap-2">
              <div className="flex flex-col gap-1 rounded-[10px] border border-ed-ok/40 bg-ed-ok/10 px-3 py-2.5">
                <div className="text-[12.5px] font-semibold text-ed-ok">{OK_READY_TITLE}</div>
                <div className="text-[12.5px] text-ed-text">{OK_READY_NOTE}</div>
              </div>
              {dishUnclear > 0 ? (
                <p role="note" data-testid="unclear-dish-warning" className={`m-0 ${NOTICE_WARN}`}>
                  {unclearDishWarning(dishUnclear)}
                </p>
              ) : null}
              <label htmlFor="build-approve-note" className={MUTED}>
                {APPROVE_NOTE_LABEL}
              </label>
              <input id="build-approve-note" type="text" value={approveNote} disabled={locked} onChange={(event) => setApproveNote(event.target.value)} className={`${INPUT} h-9`} />
            </div>
          ) : null}

          {rejecting ? (
            <div className="flex flex-col gap-2">
              <label htmlFor="build-reject-note" className="text-xs font-medium text-ed-text">
                {REJECT_LABEL}
              </label>
              <textarea id="build-reject-note" rows={3} value={rejectNote} disabled={locked} onChange={(event) => setRejectNote(event.target.value)} className={`${INPUT} resize-none py-2`} />
              <div className="flex justify-end gap-2">
                <button type="button" onClick={() => setRejecting(false)} className={BTN}>
                  {REJECT_CANCEL}
                </button>
                <button type="button" disabled={locked || !rejectNote.trim()} onClick={() => review.reject(rejectNote)} className={BTN_PRIMARY}>
                  {REJECT_SEND}
                </button>
              </div>
            </div>
          ) : null}
        </>
      ) : null}

      {review.error ? <Notice message={review.error} /> : null}
      {review.revising ? (
        <p role="status" className="m-0 text-[13px] text-ed-accent">
          {REVISING_TEXT}
        </p>
      ) : null}
      {review.followLost && review.followKind === "revision" ? (
        <div className="flex flex-col gap-2">
          <Notice message={{ text: POLL_LOST, menuLink: false }} />
          <button type="button" onClick={review.restartFollow} className={BTN}>
            {POLL_RETRY}
          </button>
        </div>
      ) : null}
      {review.followKind === "revision" && review.followJob?.status === "succeeded" && !resultTimelineId(review.followJob) ? (
        <p className="m-0 text-[13px] text-ed-text">
          {REVISION_DONE_BEFORE}
          <Link href="/videos" className="text-ed-accent underline">
            {REVISION_DONE_LINK}
          </Link>
          .
        </p>
      ) : null}
      {review.followKind === "revision" && review.followJob && review.followJob.status !== "succeeded" && isJobFinished(review.followJob) ? (
        <Notice message={friendlyJobError(review.followJob, REVISION_FAILED)} />
      ) : null}

      {awaiting ? (
        <div className="mt-auto flex flex-col gap-1.5 border-t border-ed-line pt-2">
          {choice === "ok" && !rejecting ? (
            <button type="button" disabled={locked} onClick={() => review.approve(approveNote)} className={BTN_OK}>
              {APPROVE_SEND}
            </button>
          ) : null}
          {choice === "fix" && !rejecting ? (
            <button type="button" disabled={locked || !reasonsOk} onClick={() => review.revise(revisionNote(reasons, note))} className={BTN_PRIMARY}>
              {REQUEST_SEND}
            </button>
          ) : null}
          <p className={`m-0 text-center ${MUTED}`}>{choice === "ok" && !rejecting ? APPROVE_FOOT : REQUEST_FOOT}</p>
          {!rejecting ? (
            <button type="button" disabled={locked} onClick={() => setRejecting(true)} className={`border-0 bg-transparent p-0 text-xs text-ed-muted underline disabled:opacity-[0.48] ${FOCUS}`}>
              {REJECT_LINK}
            </button>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}

function CaptionBlock({ detail }: { detail: ReviewDetail | null }) {
  if (!detail) return null;
  return (
    <details className="rounded-[10px] border border-ed-line bg-ed-sub px-3 py-2">
      <summary className={`cursor-pointer text-[13px] font-semibold text-ed-text ${FOCUS}`}>{CAPTION_TITLE}</summary>
      <p className="m-0 mt-1.5 whitespace-pre-line text-[13px] text-ed-text">{detail.caption || CAPTION_EMPTY}</p>
      {detail.hashtags.length > 0 ? (
        <ul aria-label={HASHTAGS_ARIA} className="m-0 mt-2 flex list-none flex-wrap gap-1.5 p-0">
          {detail.hashtags.map((tag) => (
            <li key={tag} className="rounded-full bg-ed-sub px-2 py-0.5 text-xs text-ed-muted">
              {tag.startsWith("#") ? tag : `#${tag}`}
            </li>
          ))}
        </ul>
      ) : null}
    </details>
  );
}

function DownloadBlock({ renderId, detail, review }: { renderId: string; detail: ReviewDetail | null; review: ReviewDecisionState }) {
  const [coverFailedUrl, setCoverFailedUrl] = useState<string | null>(null);
  const videoUrl = detail?.download_url || getReviewVideoUrl(renderId);
  const captionUrl = detail?.caption_url || getReviewCaptionUrl(renderId);
  const coverUrl = detail?.cover_url || getReviewCoverUrl(renderId);
  const coverFailed = coverFailedUrl === coverUrl;
  return (
    <section aria-label={DOWNLOAD_TITLE} className="flex flex-col gap-2.5 rounded-[14px] border border-[rgba(107,191,115,0.35)] bg-ed-panel px-3.5 py-3">
      <h3 className="m-0 text-[13px] font-semibold text-ed-ok">{DOWNLOAD_TITLE}</h3>
      {review.exporting ? (
        <p role="status" className="m-0 text-[13px] text-ed-text">
          {EXPORTING_TEXT}
        </p>
      ) : review.exportFailed && review.followJob ? (
        <Notice message={friendlyJobError(review.followJob, EXPORT_FAILED)} />
      ) : (
        <>
          {review.followLost && review.followKind === "export" ? (
            <>
              <Notice message={{ text: POLL_LOST, menuLink: false }} />
              <button type="button" onClick={review.restartFollow} className={BTN}>
                {POLL_RETRY}
              </button>
              <p className={`m-0 ${MUTED}`}>{EXPORT_UNKNOWN}</p>
            </>
          ) : null}
          {!coverFailed ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={coverUrl} alt={COVER_ALT} onError={() => setCoverFailedUrl(coverUrl)} className="w-20 rounded-lg border border-ed-line2" />
          ) : null}
          <div className="flex flex-wrap gap-2">
            <a href={videoUrl} download={`vian-${renderId}.mp4`} className={`${BTN_PRIMARY} no-underline`}>
              {DOWNLOAD_VIDEO}
            </a>
            <a href={captionUrl} download={`vian-${renderId}-chu-thich.txt`} className={`${BTN} no-underline`}>
              {DOWNLOAD_CAPTION}
            </a>
            {coverFailed ? null : (
              <a href={coverUrl} download={`vian-${renderId}-anh-bia.jpg`} className={`${BTN} no-underline`}>
                {DOWNLOAD_COVER}
              </a>
            )}
          </div>
          {coverFailed ? <p className={`m-0 ${MUTED}`}>{COVER_MISSING}</p> : null}
        </>
      )}
    </section>
  );
}
