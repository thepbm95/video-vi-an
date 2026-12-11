"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Film } from "lucide-react";
import {
  getClaims,
  getTimelineDetail,
  renderScript,
  type ClaimView,
  type FeedbackKind,
  type JobOut,
  type TimelineDetail,
} from "@/lib/api";
import { friendlyError, MENU_SETTINGS_HREF, type FriendlyMessage } from "@/lib/labels";
import { readTimelineBeats, readTimelineEffects, readTimelinePlan } from "./timelinePlan";
import { ideaNeedsReview, ideaReviewReason, renderBlockers } from "./renderGate";
import SceneStrip from "./SceneStrip";
import ScriptTextEditor from "./ScriptTextEditor";
import ConfirmPanel from "./ConfirmPanel";
import VoiceoverChoice, { type Recording } from "./VoiceoverChoice";
import Notice from "./Notice";
import ReportDialog, { ReportedNote } from "./ReportDialog";
import { MENU_CHECK_FAILED_TEXT, MENU_CHECKING_TEXT, MENU_RECHECK_LABEL, useMenuCheck } from "./useMenuCheck";

export interface StepScriptProps {
  timelineId: string;
  onRenderQueued: (job: JobOut) => void;
  onOpenRender: () => void;
  onRedoQueued?: (conceptId: string, job: JobOut) => void;
  onDeleted?: () => void;
}

/** Keyed by script so a recording or a render request never leaks from one script to another. */
export default function StepScript(props: StepScriptProps) {
  return <StepScriptBody key={props.timelineId} {...props} />;
}

function StepScriptBody({ timelineId, onRenderQueued, onOpenRender, onRedoQueued, onDeleted }: StepScriptProps) {
  const [detail, setDetail] = useState<TimelineDetail | null>(null);
  const [claims, setClaims] = useState<ClaimView[]>([]);
  // Fails closed: "ok" is the only state that lets the button through.
  const { menu, recheck: checkMenu } = useMenuCheck();
  const [uploading, setUploading] = useState(false);
  const [loadError, setLoadError] = useState<FriendlyMessage | null>(null);
  const [recording, setRecording] = useState<Recording | null>(null);
  // A file uploaded during this visit stays on the server and is used when no id is sent.
  const [uploadedFile, setUploadedFile] = useState(false);
  const [oldRecordingInUse, setOldRecordingInUse] = useState(false);
  const [requested, setRequested] = useState(false);
  const requestingRef = useRef(false);
  const [renderError, setRenderError] = useState<FriendlyMessage | null>(null);
  const [reporting, setReporting] = useState(false);
  // "Không hợp, báo sai" opens the same box with this kind already chosen.
  const [reportKind, setReportKind] = useState<FeedbackKind | undefined>(undefined);
  const [reported, setReported] = useState(false);

  const load = useCallback(async () => {
    try {
      const [nextDetail, nextClaims] = await Promise.all([getTimelineDetail(timelineId), getClaims(timelineId)]);
      setDetail(nextDetail);
      setClaims(nextClaims ?? []);
      setLoadError(null);
    } catch (err) {
      setLoadError(friendlyError(err, "Không tải được kịch bản."));
    }
  }, [timelineId]);

  useEffect(() => {
    void load();
  }, [load]);

  if (!detail) {
    return loadError ? (
      <div className="space-y-2">
        <Notice message={loadError} />
        <button type="button" onClick={() => void load()} className="px-3.5 py-2 rounded-xl bg-slate-800 text-white text-xs font-semibold">
          Thử lại
        </button>
      </div>
    ) : (
      <p className="p-8 text-center text-sm text-slate-400">Đang tải kịch bản…</p>
    );
  }

  const plan = readTimelinePlan(detail);
  const ideaPending = ideaNeedsReview(detail.validation_report);
  const blockers = [
    ...(menu === "missing" ? ["Chưa có menu đã duyệt"] : []),
    ...(menu === "unknown" ? [MENU_CHECKING_TEXT] : []),
    ...(menu === "failed" ? [MENU_CHECK_FAILED_TEXT] : []),
    ...(uploading ? ["Đang tải file ghi âm…"] : []),
    ...renderBlockers({ claims, ideaPending, renderStatus: detail.render_status }),
  ];
  const canRender = blockers.length === 0 && !requested;

  const handleRender = async () => {
    if (requestingRef.current || !canRender) return;
    requestingRef.current = true;
    setRequested(true);
    setRenderError(null);
    try {
      const job = recording
        ? await renderScript(detail.script_id, { voiceover_upload_id: recording.uploadId })
        : await renderScript(detail.script_id);
      onRenderQueued(job);
    } catch (err) {
      requestingRef.current = false;
      setRequested(false);
      setRenderError(friendlyError(err, "Chưa gửi được yêu cầu dựng. Thử lại."));
      // Whatever refused the render, the gate shown may be stale: reload it.
      void load();
    }
  };

  return (
    <section className="space-y-5">
      {loadError && <Notice message={loadError} />}
      <div className="flex items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-white">Xem kịch bản</h2>
          {detail.title && <p className="text-sm text-slate-300">{detail.title}</p>}
        </div>
        <button type="button" onClick={() => {
            setReportKind(undefined);
            setReporting(true);
          }} className="px-3.5 py-2 rounded-xl bg-slate-800 border border-slate-700 text-white text-xs font-semibold">
          Báo sai
        </button>
      </div>
      {reported && <ReportedNote />}
      {reporting && (
        <ReportDialog
          detail={detail}
          initialKind={reportKind}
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
      )}

      <SceneStrip clips={detail.lineage?.clips ?? []} overlays={plan.overlays} effects={readTimelineEffects(detail)} beats={readTimelineBeats(detail)} />

      <ScriptTextEditor
        key={timelineId}
        timelineId={detail.id}
        hook={detail.hook}
        caption={detail.caption}
        voiceover={plan.voiceover}
        locked={detail.render_status === "approved"}
        onSaved={(next, changed) => {
          setDetail(next);
          void getClaims(timelineId).then((fresh) => setClaims(fresh ?? [])).catch(() => undefined);
          // The recording was made for the old wording: it is no longer sent with the render, but the
          // server still falls back to the latest uploaded file, so the step says so.
          if (changed.voiceover) {
            setRecording(null);
            if (uploadedFile) setOldRecordingInUse(true);
          }
        }}
      />

      <ConfirmPanel
        timelineId={detail.id}
        claims={claims}
        ideaPending={ideaPending}
        ideaReason={ideaReviewReason(detail.validation_report)}
        onReportBadIdea={() => {
          setReportKind("bad_idea");
          setReporting(true);
        }}
        onChanged={load}
      />

      <VoiceoverChoice
        timelineId={detail.id}
        voiceover={plan.voiceover}
        recording={recording}
        onRecording={(next) => {
          setRecording(next);
          if (next) {
            setUploadedFile(true);
            setOldRecordingInUse(false);
          }
        }}
        oldRecordingInUse={oldRecordingInUse}
        onUploading={setUploading}
      />

      <section aria-label="Dựng video" className="space-y-2 p-4 rounded-2xl bg-slate-900 border border-slate-800">
        <button
          type="button"
          onClick={handleRender}
          disabled={!canRender}
          className="w-full sm:w-auto inline-flex items-center justify-center gap-2 px-5 py-2.5 rounded-xl bg-orange-600 hover:bg-orange-500 disabled:bg-slate-800 disabled:text-slate-500 disabled:cursor-not-allowed text-white text-sm font-bold"
        >
          <Film className="w-4 h-4" aria-hidden />
          {requested ? "Đã gửi yêu cầu dựng" : "Dựng video"}
        </button>
        {blockers.length > 0 && (
          <ul data-testid="render-blockers" className="text-xs text-amber-300 list-disc pl-5 space-y-0.5">
            {blockers.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        )}
        {menu === "failed" && (
          <button type="button" onClick={checkMenu} className="block text-xs font-semibold text-orange-300 underline">
            {MENU_RECHECK_LABEL}
          </button>
        )}
        {menu === "missing" && (
          <Link href={MENU_SETTINGS_HREF} className="inline-block text-xs font-semibold text-orange-300 underline">
            {"Mở Cài đặt > Menu món"}
          </Link>
        )}
        {renderError && <Notice message={renderError} />}
        {detail.render_status && (
          <button type="button" onClick={onOpenRender} className="block text-xs font-semibold text-orange-300 underline">
            Xem bước Dựng &amp; tải
          </button>
        )}
      </section>
    </section>
  );
}
