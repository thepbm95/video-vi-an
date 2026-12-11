"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Download, FileText, Image as ImageIcon } from "lucide-react";
import {
  approveReview,
  getJobDetail,
  getReviewCaptionUrl,
  getReviewCoverUrl,
  getReviewDetail,
  getReviewVideoUrl,
  rejectReview,
  reviseReview,
  type DecisionIn,
  type DecisionOut,
  type JobOut,
  type RenderStatus,
  type ReviewDetail,
} from "@/lib/api";
import { usePoll } from "@/lib/usePoll";
import { isJobFinished, resultTimelineId } from "@/lib/jobs";
import { friendlyError, friendlyJobError, friendlyText, REVISE_REPORT_HINT_TEXT, videoStatusLabel, type FriendlyMessage } from "@/lib/labels";
import { editorHref } from "@/features/editor/editorViews";
import { featureFlags } from "@/lib/featureFlags";
import { aiCheckItems, aiCheckSummary } from "./aiCheck";
import Notice from "./Notice";

type OpenDecision = "revise" | "reject" | null;
type FollowUp = { kind: "export" | "revision"; jobId: string } | null;

export interface ReviewResultProps {
  renderId: string;
  status: RenderStatus;
  onChanged: () => void;
  onBackToScript: () => void;
  onOpenTimeline: (timelineId: string) => void;
}

const STATUS_TONE: Partial<Record<RenderStatus, string>> = {
  approved: "bg-emerald-500/10 text-emerald-300 border-emerald-500/30",
  rejected: "bg-red-500/10 text-red-300 border-red-500/30",
  failed: "bg-red-500/10 text-red-300 border-red-500/30",
  revision_requested: "bg-orange-500/10 text-orange-300 border-orange-500/30",
};
// In flight or waiting for a person: amber.
const statusTone = (status: RenderStatus) => STATUS_TONE[status] ?? "bg-amber-500/10 text-amber-300 border-amber-500/30";

const button = "w-full sm:w-auto px-4 py-2 rounded-xl text-sm font-bold disabled:opacity-[0.48]";

export default function ReviewResult({ renderId, status, onChanged, onBackToScript, onOpenTimeline }: ReviewResultProps) {
  const [detail, setDetail] = useState<ReviewDetail | null>(null);
  const [loadError, setLoadError] = useState<FriendlyMessage | null>(null);
  // Bumped by "Thử lại": the status poll above has stopped by now, so nothing else would reload.
  const [loadRound, setLoadRound] = useState(0);
  const [approveNote, setApproveNote] = useState("");
  const [open, setOpen] = useState<OpenDecision>(null);
  const [decisionNote, setDecisionNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<FriendlyMessage | null>(null);
  const [followUp, setFollowUp] = useState<FollowUp>(null);
  // Status at the moment a decision was accepted: keeps the buttons locked until the new status arrives.
  const [decidedAt, setDecidedAt] = useState<RenderStatus | null>(null);
  const [coverFailedUrl, setCoverFailedUrl] = useState<string | null>(null);
  const sending = useRef(false);
  const openedFor = useRef<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getReviewDetail(renderId)
      .then((next) => {
        if (!cancelled) {
          setDetail(next);
          setLoadError(null);
        }
      })
      .catch((err) => {
        if (!cancelled) setLoadError(friendlyError(err, "Không tải được video."));
      });
    return () => {
      cancelled = true;
    };
  }, [renderId, status, loadRound]);

  const fetchFollowUp = useCallback(
    () => (followUp ? getJobDetail(followUp.jobId) : Promise.reject(new Error("no follow-up"))),
    [followUp]
  );
  const follow = usePoll<JobOut>(followUp ? `${followUp.kind}:${followUp.jobId}` : null, fetchFollowUp, isJobFinished, 4000);
  // usePoll shows the previous key's data for one render after a key change: only trust this job's own.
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

  const decide = async (action: () => Promise<DecisionOut>, kind: "approve" | "revise" | "reject") => {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setError(null);
    try {
      const out = await action();
      setOpen(null);
      setDecisionNote("");
      setApproveNote("");
      setDecidedAt(status);
      if (out.job_id && kind !== "reject") {
        setFollowUp({ kind: kind === "approve" ? "export" : "revision", jobId: out.job_id });
      }
      onChanged();
    } catch (err) {
      setError(friendlyError(err, "Chưa gửi được quyết định. Thử lại."));
    } finally {
      sending.current = false;
      setBusy(false);
    }
  };

  const approve = () => {
    const note = approveNote.trim();
    const payload: DecisionIn = note ? { notes: note } : {};
    void decide(() => approveReview(renderId, payload), "approve");
  };

  const sendDecision = () => {
    const note = decisionNote.trim();
    if (!note || !open) return;
    if (open === "revise") void decide(() => reviseReview(renderId, { notes: note }), "revise");
    else void decide(() => rejectReview(renderId, { notes: note }), "reject");
  };

  if (!detail || detail.id !== renderId) {
    return loadError ? (
      <div className="space-y-2">
        <Notice message={loadError} />
        <button
          type="button"
          onClick={() => {
            setLoadError(null);
            setLoadRound((value) => value + 1);
          }}
          className={`${button} bg-slate-800 text-slate-200`}
        >
          Thử lại
        </button>
      </div>
    ) : (
      <p className="text-sm text-slate-400">Đang tải video…</p>
    );
  }

  const locked = busy || decidedAt === status;
  const checks = aiCheckItems(detail);
  const summary = aiCheckSummary(detail);
  // usePoll stops on an error: without this the "preparing / writing" waits would never end.
  const followLost = !!followUp && !!follow.error && !(followJob && isJobFinished(followJob));
  const exporting = followUp?.kind === "export" && !followLost && (!followJob || !isJobFinished(followJob));
  const exportFailed = followUp?.kind === "export" && followJob && followJob.status !== "succeeded" && isJobFinished(followJob);
  const revising = followUp?.kind === "revision" && !followLost && (!followJob || !isJobFinished(followJob));
  const retryFollow = (
    <div className="space-y-2">
      <Notice message={{ text: "Mất kết nối khi hỏi tiến độ.", menuLink: false }} />
      <button type="button" onClick={follow.restart} className={`${button} bg-slate-800 text-slate-200`}>
        Hỏi lại
      </button>
    </div>
  );
  const videoUrl = detail.download_url || getReviewVideoUrl(renderId);
  const captionUrl = detail.caption_url || getReviewCaptionUrl(renderId);
  const coverUrl = detail.cover_url || getReviewCoverUrl(renderId);
  const coverFailed = coverFailedUrl === coverUrl;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2">
        <span data-testid="video-status" className={`px-2.5 py-0.5 rounded-full text-xs font-bold border ${statusTone(status)}`}>
          {videoStatusLabel(status)}
        </span>
        {detail.title && <h3 className="text-base font-bold text-white">{detail.title}</h3>}
      </div>

      {status === "failed" ? (
        <div className="space-y-2">
          <Notice message={friendlyText(detail.last_error, "Máy chưa dựng được video này.")} />
          <button type="button" onClick={onBackToScript} className={`${button} bg-orange-600 text-white`}>
            Về bước Xem kịch bản để dựng lại
          </button>
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          <video
            data-testid="review-video-player"
            src={detail.review_url || detail.preview_url || undefined}
            controls
            playsInline
            className="w-full max-h-[70vh] aspect-[9/16] bg-black rounded-2xl"
          />
          <div className="space-y-4">
            <section className="space-y-1">
              <h4 className="text-sm font-bold text-white">Chú thích đăng bài</h4>
              <p className="text-sm text-slate-200 whitespace-pre-line">{detail.caption || "Chưa có chú thích."}</p>
              {detail.hashtags.length > 0 && <p className="text-xs text-orange-300">{detail.hashtags.join(" ")}</p>}
            </section>

            {status === "awaiting_human_review" && (
              <section aria-label="Quyết định" className="space-y-3 p-4 rounded-2xl bg-slate-900 border border-slate-800">
                <label htmlFor="review-approve-note" className="block text-xs font-semibold text-slate-300">
                  Ghi chú duyệt (không bắt buộc)
                </label>
                <input
                  id="review-approve-note"
                  type="text"
                  value={approveNote}
                  onChange={(e) => setApproveNote(e.target.value)}
                  className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-white text-sm"
                />
                <div className="flex flex-col sm:flex-row gap-2">
                  <button type="button" disabled={locked} onClick={approve} className={`${button} bg-emerald-600 hover:bg-emerald-500 text-white`}>
                    Duyệt
                  </button>
                  <button type="button" disabled={locked} onClick={() => { setOpen("revise"); setDecisionNote(""); }} className={`${button} bg-slate-800 text-orange-300 border border-orange-500/40`}>
                    Yêu cầu sửa
                  </button>
                  <button type="button" disabled={locked} onClick={() => { setOpen("reject"); setDecisionNote(""); }} className={`${button} bg-red-950/60 text-red-200 border border-red-800`}>
                    Từ chối
                  </button>
                </div>
                {open && (
                  <div className="space-y-2">
                    <label htmlFor="review-decision-note" className="block text-xs font-semibold text-slate-300">
                      {open === "revise" ? "Cần sửa gì? (bắt buộc)" : "Lý do từ chối (bắt buộc)"}
                    </label>
                    {open === "revise" && <p className="text-xs text-slate-400">{REVISE_REPORT_HINT_TEXT}</p>}
                    <textarea
                      id="review-decision-note"
                      rows={3}
                      value={decisionNote}
                      onChange={(e) => setDecisionNote(e.target.value)}
                      className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-white text-sm"
                    />
                    <div className="flex flex-col sm:flex-row gap-2 sm:justify-end">
                      <button type="button" onClick={() => setOpen(null)} className={`${button} bg-slate-800 text-slate-200`}>
                        Huỷ
                      </button>
                      <button type="button" disabled={locked || !decisionNote.trim()} onClick={sendDecision} className={`${button} bg-orange-600 text-white`}>
                        {open === "revise" ? "Gửi yêu cầu sửa" : "Xác nhận từ chối"}
                      </button>
                    </div>
                  </div>
                )}
              </section>
            )}

            {error && <Notice message={error} />}

            {revising && <p role="status" className="text-sm text-orange-300">AI đang viết kịch bản mới theo yêu cầu sửa…</p>}
            {followLost && followUp?.kind === "revision" && retryFollow}
            {followUp?.kind === "revision" && followJob?.status === "succeeded" && !resultTimelineId(followJob) && (
              <p className="text-sm text-slate-300">
                Kịch bản mới đã xong. Xem ở <Link href="/videos" className="underline text-orange-300">Video của tôi</Link>.
              </p>
            )}
            {followUp?.kind === "revision" && followJob && followJob.status !== "succeeded" && isJobFinished(followJob) && (
              <Notice message={friendlyJobError(followJob, "AI chưa viết được kịch bản mới.")} />
            )}

            {status === "revision_requested" && !followUp && (
              <div className="space-y-2">
                <p className="text-sm text-slate-300">
                  Video cần sửa. Lý do ở “Kết quả AI kiểm tra” bên dưới; kịch bản mới (nếu có) nằm ở{" "}
                  <Link href="/videos" className="underline text-orange-300">Video của tôi</Link>.
                </p>
                {featureFlags.editorV3 && (
                  <Link
                    href={editorHref(detail.timeline_id, "ai-bao")}
                    className={`${button} inline-flex items-center justify-center bg-orange-600 text-white`}
                  >
                    Mở AI báo để sửa video
                  </Link>
                )}
              </div>
            )}
            {status === "rejected" && (
              <div className="space-y-2">
                <p className="text-sm text-slate-300">Video đã bị từ chối.</p>
                <button type="button" onClick={onBackToScript} className={`${button} bg-slate-800 text-slate-200`}>
                  Về bước Xem kịch bản
                </button>
              </div>
            )}

            {status === "approved" && (
              <section aria-label="Tải về" className="space-y-3 p-4 rounded-2xl bg-emerald-950/40 border border-emerald-800/80">
                <h4 className="text-sm font-bold text-emerald-300">Tải về</h4>
                {exporting ? (
                  <p role="status" className="text-sm text-emerald-200">Đang chuẩn bị tệp tải về…</p>
                ) : exportFailed && followJob ? (
                  <Notice message={friendlyJobError(followJob, "Chưa chuẩn bị được tệp tải về.")} />
                ) : (
                  <>
                    {followLost && followUp?.kind === "export" && (
                      <>
                        {retryFollow}
                        <p className="text-xs text-emerald-200">Chưa biết tệp đã chuẩn bị xong chưa. Bạn vẫn có thể thử tải bên dưới.</p>
                      </>
                    )}
                    {!coverFailed && (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img
                        src={coverUrl}
                        alt="Ảnh bìa video"
                        onError={() => setCoverFailedUrl(coverUrl)}
                        className="w-24 rounded-lg border border-emerald-800"
                      />
                    )}
                    <div className="flex flex-col sm:flex-row gap-2">
                      <a href={videoUrl} download={`vian-${renderId}.mp4`} className={`${button} inline-flex items-center gap-2 bg-emerald-600 text-white`}>
                        <Download className="w-4 h-4" aria-hidden />
                        Video (MP4)
                      </a>
                      <a href={captionUrl} download={`vian-${renderId}-chu-thich.txt`} className={`${button} inline-flex items-center gap-2 bg-slate-900 text-slate-200 border border-slate-700`}>
                        <FileText className="w-4 h-4" aria-hidden />
                        Chú thích
                      </a>
                      {coverFailed ? (
                        <p className="text-sm text-slate-400 self-center">Chưa có ảnh bìa.</p>
                      ) : (
                        <a href={coverUrl} download={`vian-${renderId}-anh-bia.jpg`} className={`${button} inline-flex items-center gap-2 bg-slate-900 text-slate-200 border border-slate-700`}>
                          <ImageIcon className="w-4 h-4" aria-hidden />
                          Ảnh bìa
                        </a>
                      )}
                    </div>
                  </>
                )}
              </section>
            )}
          </div>
        </div>
      )}

      <details data-testid="ai-check" className="p-4 rounded-2xl bg-slate-900 border border-slate-800">
        <summary className="cursor-pointer text-sm font-bold text-white">{`Kết quả AI kiểm tra (${checks.length})`}</summary>
        <div className="pt-3 space-y-2 text-sm">
          {summary && <p className="text-slate-300">{summary}</p>}
          {checks.length === 0 ? (
            <p className="text-slate-400">AI không ghi nhận vấn đề nào.</p>
          ) : (
            <ul className="space-y-1">
              {checks.map((item) => (
                <li key={item.text} className={item.serious ? "text-red-300" : "text-amber-300"}>
                  {item.text}
                </li>
              ))}
            </ul>
          )}
        </div>
      </details>
    </div>
  );
}
