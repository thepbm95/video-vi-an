"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { isJobFinished, resultTimelineId } from "@/lib/jobs";
import { usePoll } from "@/lib/usePoll";
import type { ReviseBatchIn } from "../editorFixtures.types";
import { JOB_FAILED_FALLBACK } from "./footerText";
import { getRevisionJob, isBatchEmpty, readableJobError, reviseBatch, reviseErrorText } from "./reviseApi";

/** Chu kỳ hỏi "AI sửa xong chưa" (giây thứ 4 như StepRender). */
export const REVISE_POLL_MS = 4000;

type Phase =
  | { kind: "idle" }
  | { kind: "sending" }
  | { kind: "sent"; jobId: string; count: number }
  | { kind: "failed"; message: string };

/** Điều chân màn cần vẽ. */
export type SendView =
  | { kind: "idle" }
  | { kind: "sending" }
  /** Đã gửi, AI đang sửa (vẫn xem được cảnh khác). */
  | { kind: "working"; count: number }
  /** Hỏi trạng thái bị lỗi mạng: chưa biết xong chưa. */
  | { kind: "recheck"; count: number }
  | { kind: "done"; count: number; timelineId: string | null }
  /** Gửi hoặc việc viết lại hỏng: góp ý còn nguyên, gửi lại được. */
  | { kind: "failed"; message: string };

interface Options {
  timelineId: string;
  /** Cờ tính năng: tắt thì `send` không làm gì. */
  enabled: boolean;
  /** Nội dung gửi, lấy lúc bấm (`editor.batch`). */
  getBatch: () => ReviseBatchIn;
  /** Số góp ý ghi trên nút sau khi gửi. */
  count: number;
  /** Gọi một lần khi máy chủ đã nhận (đánh dấu "đã gửi" ở mô hình). */
  onSent: () => void;
}

/**
 * Gửi gom `POST /timelines/{id}/revise-batch` đúng một lần cho mỗi lần bấm (khoá bằng ref, nên bấm đúp
 * không gửi hai lần), rồi hỏi việc viết lại theo chu kỳ bằng `usePoll` cho tới khi xong hoặc hỏng.
 */
export function useReviseSend({ timelineId, enabled, getBatch, count, onSent }: Options) {
  const [phase, setPhase] = useState<Phase>({ kind: "idle" });
  const locked = useRef(false);
  const jobId = phase.kind === "sent" ? phase.jobId : null;
  const poll = usePoll(jobId, () => getRevisionJob(jobId as string), isJobFinished, REVISE_POLL_MS);
  // usePoll còn giữ giá trị của việc trước một nhịp sau khi đổi mã: chỉ tin việc của lần gửi này.
  const job = jobId !== null && poll.data?.id === jobId ? poll.data : null;

  const send = useCallback(async () => {
    if (!enabled || locked.current) return;
    const batch = getBatch();
    // Chỉ có chuyển cảnh / hiệu ứng (đã áp ngay): không gửi lô rỗng.
    if (isBatchEmpty(batch)) return;
    locked.current = true;
    setPhase({ kind: "sending" });
    try {
      const answer = await reviseBatch(timelineId, batch);
      setPhase({ kind: "sent", jobId: answer.job_id, count });
      onSent();
    } catch (err) {
      locked.current = false;
      setPhase({ kind: "failed", message: reviseErrorText(err) });
    }
  }, [enabled, timelineId, getBatch, count, onSent]);

  let view: SendView;
  if (phase.kind === "sent") {
    if (job && job.status === "succeeded") {
      view = { kind: "done", count: phase.count, timelineId: resultTimelineId(job) };
    } else if (job && isJobFinished(job)) {
      view = { kind: "failed", message: readableJobError(job, JOB_FAILED_FALLBACK) };
    } else if (poll.error) {
      view = { kind: "recheck", count: phase.count };
    } else {
      view = { kind: "working", count: phase.count };
    }
  } else {
    view = phase;
  }

  // Hỏng thì mở khoá để bấm gửi lại (góp ý còn nguyên).
  const failed = view.kind === "failed";
  useEffect(() => {
    if (failed) locked.current = false;
  }, [failed]);

  return { view, send, recheck: poll.restart };
}
