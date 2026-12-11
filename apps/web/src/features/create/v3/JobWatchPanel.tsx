"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { getJobDetail, retryJob, type JobOut } from "@/lib/api";
import ClaudeWaitNotice from "@/features/jobs/ClaudeWaitNotice";
import { isAiWaiting, isJobFinished } from "@/lib/jobs";
import { formatWait, type FriendlyMessage } from "@/lib/labels";
import { aiFailureMessage, useAiProvider } from "@/lib/aiProvider";
import { useElapsedSeconds } from "@/lib/useElapsedSeconds";
import { usePoll } from "@/lib/usePoll";
import { staffError } from "./staffError";
import {
  IDEAS_WAIT_NOTE,
  BOARD_WAIT_TITLE,
  IDEAS_WAIT_TITLE,
  REVISE_IDEA_WAIT_NOTE,
  REVISE_IDEA_WAIT_TITLE,
  JOB_DONE_TEXT,
  JOB_FAILED_TEXT,
  OPEN_EDITOR_LABEL,
  OPEN_EDITOR_WAIT_LABEL,
  POLL_AGAIN_LABEL,
  POLL_FAILED_TEXT,
  RETRY_FAILED_TEXT,
  REVISE_WAIT_NOTE,
  REVISE_WAIT_TITLE,
  RETRY_LABEL,
  STOP_WAIT_LABEL,
  STOP_WAIT_NOTE,
  WRITE_DONE_TITLE,
  WRITING_NOTE,
  WRITING_TITLE,
  waitedFor,
} from "./createText";
import { jobOutcome, type JobOutcome, type WatchMode } from "./jobResult";

export const JOB_POLL_MS = 4000;

const WAIT_TITLE: Record<WatchMode, string> = {
  write: WRITING_TITLE,
  ideas: IDEAS_WAIT_TITLE,
  revise: REVISE_WAIT_TITLE,
  reviseIdea: REVISE_IDEA_WAIT_TITLE,
  board: BOARD_WAIT_TITLE,
};
const WAIT_NOTE: Record<WatchMode, string> = {
  write: WRITING_NOTE,
  ideas: IDEAS_WAIT_NOTE,
  revise: REVISE_WAIT_NOTE,
  reviseIdea: REVISE_IDEA_WAIT_NOTE,
  board: IDEAS_WAIT_NOTE,
};

const FOCUS = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent";

export interface JobWatchPanelProps {
  jobId: string;
  mode: WatchMode;
  /** Gọi một lần khi việc xong (thành công). */
  onSucceeded: (job: JobOut, outcome: JobOutcome) => void;
  /** "Thử lại" lập việc mới: màn nên theo dõi việc đó. */
  onRetried: (job: JobOut) => void;
  /** "Thôi, xem ý tưởng trước": thôi chờ, việc vẫn chạy tiếp. */
  onStop: () => void;
}

function Card({ children }: { children: React.ReactNode }) {
  return <div className="flex flex-1 flex-col items-center justify-center gap-3 p-6 text-center">{children}</div>;
}

/** Màn chờ ở cột phải: AI đang viết kịch bản (Viết luôn) hoặc đang lên ý tưởng (Xem ý tưởng trước). */
export default function JobWatchPanel({ jobId, mode, onSucceeded, onRetried, onStop }: JobWatchPanelProps) {
  const [pollErrorJobId, setPollErrorJobId] = useState<string | null>(null);
  const [retrying, setRetrying] = useState(false);
  const [actionError, setActionError] = useState<FriendlyMessage | null>(null);
  const retryingRef = useRef(false);
  const handledRef = useRef<string | null>(null);

  const fetchJob = useCallback(async () => {
    try {
      return await getJobDetail(jobId);
    } catch (err) {
      setPollErrorJobId(jobId);
      throw err;
    }
  }, [jobId]);
  const poll = usePoll<JobOut>(jobId, fetchJob, isJobFinished, JOB_POLL_MS);
  // usePoll keeps the previous key's data for a render after the key changes: never act on another job.
  const job = poll.data && poll.data.id === jobId ? poll.data : null;
  const provider = useAiProvider(Boolean(job?.error_code));
  const pollFailed = Boolean(poll.error) && pollErrorJobId === jobId;
  const running = !pollFailed && (!job || !isJobFinished(job));
  const failed = Boolean(job && (job.status === "failed" || job.status === "cancelled"));
  const aiWait = running && job && isAiWaiting(job) ? job : null;
  const elapsed = useElapsedSeconds(running && job ? job.created_at : null);
  const outcome = job && job.status === "succeeded" ? jobOutcome(job) : null;

  useEffect(() => {
    if (!job || job.status !== "succeeded" || handledRef.current === job.id) return;
    handledRef.current = job.id;
    onSucceeded(job, jobOutcome(job));
  }, [job, onSucceeded]);

  const retry = async () => {
    if (retryingRef.current) return;
    retryingRef.current = true;
    setRetrying(true);
    setActionError(null);
    try {
      const next = await retryJob(jobId);
      if (next.id !== jobId) onRetried(next);
      else poll.restart();
    } catch (err) {
      const { status, code } = (err ?? {}) as { status?: unknown; code?: unknown };
      if (status === 409 && code === "job_active") poll.restart();
      else setActionError(staffError(err, RETRY_FAILED_TEXT));
    } finally {
      retryingRef.current = false;
      setRetrying(false);
    }
  };

  const writing = mode === "write";

  if (outcome?.timelineId) {
    return (
      <Card>
        <div role="status" className="text-lg font-semibold">
          {WRITE_DONE_TITLE}
        </div>
        <Link
          href={`/edit?timeline=${encodeURIComponent(outcome.timelineId)}`}
          className={`inline-flex min-h-10 items-center rounded-[10px] bg-ed-primary px-4 text-[13px] font-semibold text-white no-underline hover:brightness-110 ${FOCUS}`}
        >
          {OPEN_EDITOR_LABEL}
        </Link>
      </Card>
    );
  }

  return (
    <Card>
      {outcome ? <div className="text-sm text-ed-muted">{JOB_DONE_TEXT}</div> : null}
      {aiWait ? (
        <div className="w-full max-w-md text-left">
          <ClaudeWaitNotice jobs={[aiWait]} onRetried={poll.restart} />
        </div>
      ) : null}

      {running && !aiWait ? (
        <>
          <span aria-hidden="true" className="h-3 w-3 animate-pulse rounded-full bg-ed-accent" />
          <div role="status" className="text-lg font-semibold">
            {WAIT_TITLE[mode]}
          </div>
          <div className="max-w-[420px] text-[13px] text-ed-muted">
            {waitedFor(formatWait(elapsed))}
            {writing ? WRITING_NOTE : WAIT_NOTE[mode]}
          </div>
        </>
      ) : null}

      {pollFailed ? (
        <div className="space-y-2">
          <div role="alert" className="text-sm text-ed-bad">
            {POLL_FAILED_TEXT}
          </div>
          <button
            type="button"
            onClick={poll.restart}
            className={`min-h-10 rounded-[10px] border border-ed-line2 bg-transparent px-3.5 text-[13px] text-ed-text ${FOCUS}`}
          >
            {POLL_AGAIN_LABEL}
          </button>
        </div>
      ) : null}

      {failed && job ? (
        <div className="max-w-md space-y-2">
          <div role="alert" className="text-sm text-ed-bad">
            {aiFailureMessage(provider, job, JOB_FAILED_TEXT).text}
          </div>
          <button
            type="button"
            onClick={retry}
            disabled={retrying}
            aria-busy={retrying}
            className={`min-h-10 rounded-[10px] bg-ed-primary px-4 text-[13px] font-semibold text-white disabled:opacity-[0.48] disabled:text-ed-text ${FOCUS}`}
          >
            {RETRY_LABEL}
          </button>
        </div>
      ) : null}
      {actionError ? (
        <div role="alert" className="text-sm text-ed-bad">
          {actionError.text}
        </div>
      ) : null}

      {writing ? (
        <>
          <div className="flex flex-wrap items-center justify-center gap-2">
            {running ? (
              <button
                type="button"
                disabled
                className="min-h-10 rounded-[10px] bg-ed-primary px-4 text-[13px] font-semibold text-white opacity-[0.48]"
              >
                {OPEN_EDITOR_WAIT_LABEL}
              </button>
            ) : null}
            <button
              type="button"
              onClick={onStop}
              className={`min-h-10 rounded-[10px] border border-ed-line2 bg-transparent px-3.5 text-[13px] text-ed-text transition hover:brightness-125 ${FOCUS}`}
            >
              {STOP_WAIT_LABEL}
            </button>
          </div>
          <p className="m-0 max-w-[420px] text-xs text-ed-faint">{STOP_WAIT_NOTE}</p>
        </>
      ) : null}
    </Card>
  );
}
