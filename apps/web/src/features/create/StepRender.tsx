"use client";

import React, { useCallback, useState } from "react";
import { RefreshCw } from "lucide-react";
import { getJobDetail, getJobs, getTimelineDetail, type JobOut } from "@/lib/api";
import { isAiWaiting } from "@/lib/jobs";
import { usePoll } from "@/lib/usePoll";
import { RENDER_STAGE_COUNT, renderProgress } from "@/lib/labels";
import { aiFailureMessage, useAiProvider } from "@/lib/aiProvider";
import { renderJobFailed, renderSettled, type RenderSnapshot } from "./renderWatch";
import ReviewResult from "./ReviewResult";
import Notice from "./Notice";
import ClaudeWaitNotice from "@/features/jobs/ClaudeWaitNotice";
import ReportDialog, { ReportedNote } from "./ReportDialog";

export const RENDER_POLL_MS = 4000;

export interface StepRenderProps {
  timelineId: string;
  renderJobId: string | null;
  onBackToScript: () => void;
  onOpenTimeline: (timelineId: string) => void;
  onRedoQueued?: (conceptId: string, job: JobOut) => void;
  onDeleted?: () => void;
}

export default function StepRender({ timelineId, renderJobId, onBackToScript, onOpenTimeline, onRedoQueued, onDeleted }: StepRenderProps) {
  const [reporting, setReporting] = useState(false);
  const [reported, setReported] = useState(false);
  const fetchSnapshot = useCallback(async (): Promise<RenderSnapshot> => {
    const timeline = await getTimelineDetail(timelineId);
    const job = renderJobId ? await getJobDetail(renderJobId) : null;
    if (timeline.render_status !== "editorial_qc") return { timeline, job };
    const queued = await getJobs({ kind: "editorial_qc", status: "queued", limit: 20 });
    return { timeline, job, aiWaits: (queued?.items ?? []).filter(isAiWaiting) };
  }, [timelineId, renderJobId]);

  const poll = usePoll<RenderSnapshot>(`${timelineId}:${renderJobId ?? ""}`, fetchSnapshot, renderSettled, RENDER_POLL_MS);
  // usePoll shows the previous key's data for one render after a key change: only trust this video's own.
  const snap = poll.data && poll.data.timeline.id === timelineId ? poll.data : null;
  const provider = useAiProvider(Boolean(snap?.job?.error_code));

  const heading = (
    <div className="flex items-center justify-between gap-3">
      <h2 className="text-lg font-bold text-white">Dựng &amp; tải</h2>
      {snap && (
        <button
          type="button"
          onClick={() => setReporting(true)}
          className="px-3.5 py-2 rounded-xl bg-slate-800 border border-slate-700 text-white text-xs font-semibold"
        >
          Báo sai
        </button>
      )}
    </div>
  );
  const dialog = (
    <>
      {reported && <ReportedNote />}
      {snap && reporting ? (
        <ReportDialog
          detail={snap.timeline}
          onClose={() => setReporting(false)}
          onSent={() => {
            setReporting(false);
            setReported(true);
          }}
          onRedoQueued={(conceptId, job) => {
            setReporting(false);
            onRedoQueued?.(conceptId, job);
          }}
          onDeleted={() => {
            setReporting(false);
            onDeleted?.();
          }}
        />
      ) : null}
    </>
  );
  // usePoll stops after an error: say so, whether or not a first answer already came.
  const lost = poll.error ? (
    <div className="space-y-2">
      <Notice message={{ text: "Mất kết nối khi hỏi tiến độ.", menuLink: false }} />
      <button type="button" onClick={poll.restart} className="px-3.5 py-2 rounded-xl bg-slate-800 text-white text-xs font-semibold">
        Hỏi lại
      </button>
    </div>
  ) : null;

  if (!snap) {
    return (
      <section className="space-y-3">
        {heading}
        {poll.error ? lost : <p className="text-sm text-slate-400">Đang mở video…</p>}
      </section>
    );
  }

  if (!renderSettled(snap)) {
    const progress = renderProgress(snap.timeline.render_status) ?? {
      step: 0,
      total: RENDER_STAGE_COUNT,
      label: "Đang chờ tới lượt dựng",
    };
    return (
      <section className="space-y-3">
        {heading}
        {dialog}
        {lost}
        <div role="status" className="p-4 rounded-2xl bg-slate-900 border border-orange-500/30 space-y-2">
          <p className="text-sm font-semibold text-orange-300 flex items-center gap-2">
            <RefreshCw className="w-4 h-4 animate-spin" aria-hidden />
            {`Đang dựng video… ${progress.label}`}
          </p>
          <div className="h-2 rounded-full bg-slate-800 overflow-hidden">
            <div
              className="h-full bg-orange-500 transition-all"
              style={{
                width: `${Math.max(5, Math.round((progress.step / progress.total) * 100))}%`,
              }}
            />
          </div>
          <p className="text-xs text-slate-400">
            {progress.step > 0 ? `Chặng ${progress.step}/${progress.total}. ` : ""}
            {poll.error ? "Tạm ngừng cập nhật vì mất kết nối; chặng trên là lần hỏi cuối." : "Trang tự cập nhật, bạn không cần bấm gì."}
          </p>
        </div>
        <ClaudeWaitNotice jobs={snap.aiWaits ?? []} onRetried={poll.restart} />
      </section>
    );
  }

  if (renderJobFailed(snap) && snap.job) {
    return (
      <section className="space-y-3">
        {heading}
        {dialog}
        <p className="text-sm font-bold text-red-300">Lỗi khi dựng</p>
        <Notice message={aiFailureMessage(provider, snap.job, "Máy chưa dựng được video này.")} />
        <button type="button" onClick={onBackToScript} className="w-full sm:w-auto px-4 py-2 rounded-xl bg-orange-600 text-white text-sm font-bold">
          Về bước Xem kịch bản để dựng lại
        </button>
      </section>
    );
  }

  const status = snap.timeline.render_status;
  const renderId = snap.timeline.render_id;
  if (!status || !renderId) {
    return (
      <section className="space-y-3">
        {heading}
        {dialog}
        <p className="text-sm text-slate-300">Video này chưa được dựng.</p>
        <button type="button" onClick={onBackToScript} className="w-full sm:w-auto px-4 py-2 rounded-xl bg-orange-600 text-white text-sm font-bold">
          Về bước Xem kịch bản
        </button>
      </section>
    );
  }

  return (
    <section className="space-y-3">
      {heading}
      {dialog}
      {lost}
      <ReviewResult renderId={renderId} status={status} onChanged={poll.restart} onBackToScript={onBackToScript} onOpenTimeline={onOpenTimeline} />
    </section>
  );
}
