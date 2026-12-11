"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  approveReview,
  getJobDetail,
  getReviewDetail,
  rejectReview,
  reviseReview,
  type DecisionIn,
  type DecisionOut,
  type JobOut,
  type RenderStatus,
  type ReviewDetail,
} from "@/lib/api";
import { isJobFinished, resultTimelineId } from "@/lib/jobs";
import { friendlyError, type FriendlyMessage } from "@/lib/labels";
import { usePoll } from "@/lib/usePoll";
import { DECISION_FAILED, VIDEO_LOAD_FAILED } from "./buildText";

type FollowUp = { kind: "export" | "revision"; jobId: string } | null;
export type Decision = "approve" | "revise" | "reject";

export interface ReviewDecisionOptions {
  /** Trạng thái video đổi sau một quyết định: nơi gọi hỏi lại máy chủ. */
  onChanged: () => void;
  /** Yêu cầu sửa xong và có kịch bản mới: mở kịch bản đó. */
  onOpenTimeline: (timelineId: string) => void;
  /** Báo ra ngoài (chân màn) một quyết định đã được máy chủ nhận. */
  onDecided?: (kind: Decision) => void;
}

/**
 * Chi tiết bản dựng + các quyết định Duyệt / Yêu cầu sửa / Từ chối và việc theo sau (chuẩn bị file tải về, viết lại kịch bản).
 * Cùng logic và cùng API với màn cũ (ReviewResult); chỉ tách ra để màn mới vẽ lại giao diện.
 */
export function useReviewDecision(renderId: string | null, status: RenderStatus | null, options: ReviewDecisionOptions) {
  const { onChanged, onOpenTimeline, onDecided } = options;
  const [detail, setDetail] = useState<ReviewDetail | null>(null);
  const [loadError, setLoadError] = useState<FriendlyMessage | null>(null);
  const [loadRound, setLoadRound] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<FriendlyMessage | null>(null);
  const [followUp, setFollowUp] = useState<FollowUp>(null);
  // Trạng thái lúc một quyết định được nhận: khoá nút tới khi trạng thái mới về.
  const [decidedAt, setDecidedAt] = useState<RenderStatus | null>(null);
  const sending = useRef(false);
  const openedFor = useRef<string | null>(null);

  useEffect(() => {
    if (!renderId) {
      setDetail(null);
      return;
    }
    let cancelled = false;
    getReviewDetail(renderId)
      .then((next) => {
        if (!cancelled) {
          setDetail(next);
          setLoadError(null);
        }
      })
      .catch((err) => {
        if (!cancelled) setLoadError(friendlyError(err, VIDEO_LOAD_FAILED));
      });
    return () => {
      cancelled = true;
    };
  }, [renderId, status, loadRound]);

  const fetchFollowUp = useCallback(() => (followUp ? getJobDetail(followUp.jobId) : Promise.reject(new Error("no follow-up"))), [followUp]);
  const follow = usePoll<JobOut>(followUp ? `${followUp.kind}:${followUp.jobId}` : null, fetchFollowUp, isJobFinished, 4000);
  // usePoll còn giữ dữ liệu của khoá trước một nhịp: chỉ tin việc của chính mình.
  const followJob = followUp && follow.data && follow.data.id === followUp.jobId ? follow.data : null;

  useEffect(() => {
    if (followUp?.kind !== "revision" || followJob?.status !== "succeeded") return;
    if (openedFor.current === followUp.jobId) return;
    const next = resultTimelineId(followJob);
    if (next) {
      openedFor.current = followUp.jobId;
      onOpenTimeline(next);
    }
  }, [followUp, followJob, onOpenTimeline]);

  const decide = useCallback(
    async (action: () => Promise<DecisionOut>, kind: Decision) => {
      if (sending.current) return;
      sending.current = true;
      setBusy(true);
      setError(null);
      try {
        const out = await action();
        setDecidedAt(status);
        if (out.job_id && kind !== "reject") setFollowUp({ kind: kind === "approve" ? "export" : "revision", jobId: out.job_id });
        onDecided?.(kind);
        onChanged();
      } catch (err) {
        setError(friendlyError(err, DECISION_FAILED));
      } finally {
        sending.current = false;
        setBusy(false);
      }
    },
    [status, onChanged, onDecided]
  );

  const approve = useCallback(
    (note: string) => {
      if (!renderId) return;
      const text = note.trim();
      const payload: DecisionIn = text ? { notes: text } : {};
      void decide(() => approveReview(renderId, payload), "approve");
    },
    [renderId, decide]
  );
  const revise = useCallback(
    (note: string) => {
      if (!renderId || !note.trim()) return;
      void decide(() => reviseReview(renderId, { notes: note.trim() }), "revise");
    },
    [renderId, decide]
  );
  const reject = useCallback(
    (note: string) => {
      if (!renderId || !note.trim()) return;
      void decide(() => rejectReview(renderId, { notes: note.trim() }), "reject");
    },
    [renderId, decide]
  );

  const followLost = !!followUp && !!follow.error && !(followJob && isJobFinished(followJob));
  return {
    detail: detail && detail.id === renderId ? detail : null,
    loadError,
    retryLoad: () => {
      setLoadError(null);
      setLoadRound((value) => value + 1);
    },
    busy,
    locked: busy || decidedAt === status,
    error,
    followKind: followUp?.kind ?? null,
    followJob,
    followLost,
    exporting: followUp?.kind === "export" && !followLost && (!followJob || !isJobFinished(followJob)),
    exportFailed: Boolean(followUp?.kind === "export" && followJob && followJob.status !== "succeeded" && isJobFinished(followJob)),
    revising: followUp?.kind === "revision" && !followLost && (!followJob || !isJobFinished(followJob)),
    restartFollow: follow.restart,
    approve,
    revise,
    reject,
  };
}

export type ReviewDecisionState = ReturnType<typeof useReviewDecision>;
