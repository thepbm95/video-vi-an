"use client";

/**
 * Màn con "Dựng & duyệt" mới của màn Biên tập (task U-render), thay màn cũ ③ Xem kịch bản + ④ Dựng & tải nhúng trong
 * `LegacyBuild` (màn cũ giữ sau cờ `editorBuildV3`). Bố cục theo mock của Neon: trái = xác nhận món + giọng đọc,
 * giữa = bản xem thử 9:16, phải = quyết định. Cùng logic và cùng API với màn cũ: dựng (`POST /scripts/{id}/render`),
 * theo dõi tiến độ, duyệt / yêu cầu sửa / từ chối, tick và sửa tên món (`/timelines/{id}/claims`), ghi âm lời đọc.
 * Chỉ hiện trạng thái thật của việc dựng; không có công tắc giả.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  approveClaim,
  editClaim,
  getClaims,
  getJobDetail,
  getJobs,
  getTimelineDetail,
  getVoices,
  renderScript,
  type ClaimView,
  type EditIn,
  type FeedbackKind,
  type JobOut,
  type TimelineDetail,
  type VoiceOut,
} from "@/lib/api";
import { aiCheckItems } from "@/features/create/aiCheck";
import { createHref, scriptJobHref } from "@/features/create/createUrl";
import ConfirmPanel from "@/features/create/ConfirmPanel";
import Notice from "@/features/create/Notice";
import { ideaNeedsReview, ideaReviewReason } from "@/features/create/renderGate";
import ReportDialog from "@/features/create/ReportDialog";
import { renderJobFailed, renderSettled, type RenderSnapshot } from "@/features/create/renderWatch";
import { MENU_CHECK_FAILED_TEXT, MENU_CHECKING_TEXT, MENU_RECHECK_LABEL, useMenuCheck } from "@/features/create/useMenuCheck";
import VoiceoverChoice, { type Recording } from "@/features/create/VoiceoverChoice";
import { readTimelinePlan } from "@/features/create/timelinePlan";
import ClaudeWaitNotice from "@/features/jobs/ClaudeWaitNotice";
import { featureFlags } from "@/lib/featureFlags";
import { isAiWaiting } from "@/lib/jobs";
import { friendlyError, friendlyJobError, friendlyText, MENU_SETTINGS_HREF, RENDER_STAGE_COUNT, renderProgress, videoStatusLabel, type FriendlyMessage } from "@/lib/labels";
import { usePoll } from "@/lib/usePoll";
import {
  buildBlockers,
  builtWithVoice,
  claimsFrozen,
  clockOf,
  dishCounts,
  dishItems,
  displayDurationMs,
  hasSound,
  readAudioPlan,
  viewableBuild,
  voiceInUse,
  type DishItem,
} from "./buildModel";
import {
  BUILDING_WAIT,
  BUILD_FAILED_FALLBACK,
  BUILD_FAILED_TITLE,
  BUILD_HELP_ARIA,
  BUILD_HELP_TEXT,
  BUILD_LABEL,
  BUILD_REQUEST_FAILED,
  BUILD_SENT_LABEL,
  DISH_SAVE_FAILED,
  DISH_TICK_FAILED,
  DISH_TICK_NOTE,
  FOOTER_BACK,
  FOOTER_BUILDING,
  FOOTER_DOWNLOAD,
  FOOTER_DOWNLOAD_PREVIOUS,
  FOOTER_VOICE_OFF,
  FOOTER_VOICE_ON,
  NOT_BUILT_NOTE,
  NOT_BUILT_TITLE,
  MENU_LINK_LABEL,
  POLL_LOST,
  POLL_RETRY,
  RETRY_BUILD_LABEL,
  REJECTED_REBUILD,
  RETRY_LABEL,
  STATUS_BUILDING,
  STATUS_BUILD_FAILED,
  STATUS_NOT_BUILT,
  SUMMARY_DISH_NONE,
  SUMMARY_VOICE_NONE,
  SUMMARY_VOICE_RECORDING,
  SUMMARY_VOICE_STUDIO,
  TOAST_APPROVED,
  TOAST_DISH_SAVED,
  TOAST_DISH_TICKED,
  TOAST_REBUILD_SENT,
  TOAST_REJECTED,
  TOAST_REPORTED,
  TOAST_REVISED,
  VIDEO_LOADING,
  VOICE_RECORDING_SUMMARY,
  buildingStep,
  buildingText,
  footerDetail,
  durationLabel,
  footerPrevious,
  footerTitle,
  stageAria,
  summaryDish,
} from "./buildText";
import { BTN, BTN_PRIMARY, FOCUS, MUTED } from "./buildStyle";
import DecisionPanel from "./DecisionPanel";
import DishPanel from "./DishPanel";
import { editorHref, type EditorView } from "../editorViews";
import HelpButton from "../HelpButton";
import Suggest3dBlock from "../suggest3d/Suggest3dBlock";
import { useMoreBelow } from "../useMoreBelow";
import { useReviewDecision, type Decision } from "./useReviewDecision";
import VideoStage, { StageFrame } from "./VideoStage";
import VoicePanel from "./VoicePanel";

export const BUILD_POLL_MS = 4000;

export interface BuildReviewProps {
  /** Kịch bản đang xem trong màn Biên tập. Trạng thái dựng thật được hỏi lại ở máy chủ. */
  detail: TimelineDetail;
  /** Đổi sang màn con khác của màn Biên tập (Quay lại chỉnh cảnh, Mở AI báo). */
  onOpenView: (view: EditorView) => void;
  /** Máy chủ ghi hiệu ứng 3D lên chính video này và bản mới đã đọc lại: nơi gọi làm mới bộ sửa. */
  onReloaded?: (detail: TimelineDetail) => void;
  /** Huy hiệu trạng thái đã hiện ở thanh trên của màn Biên tập: không lặp lại ở đầu cột giữa khi trùng chữ. */
  headerStatus?: string;
}

const TOAST_BY_DECISION: Record<Decision, string> = { approve: TOAST_APPROVED, revise: TOAST_REVISED, reject: TOAST_REJECTED };

const PILL_TONE = {
  waiting: "border-ed-warn/45 text-ed-warn",
  done: "border-ed-ok/45 text-ed-ok",
  bad: "border-ed-bad/45 text-ed-bad",
  neutral: "border-ed-line2 text-ed-muted",
} as const;

export default function BuildReview({ detail, onOpenView, onReloaded, headerStatus }: BuildReviewProps) {
  const router = useRouter();
  const timelineId = detail.id;
  const { menu, recheck: checkMenu } = useMenuCheck();
  // Cột trái cuộn: dải mờ báo còn món / giọng đọc ở dưới (U-polish P3).
  const [leftRef, leftMore] = useMoreBelow<HTMLDivElement>();

  const [claims, setClaims] = useState<ClaimView[]>([]);
  const [voices, setVoices] = useState<VoiceOut[]>([]);
  const [jobId, setJobId] = useState<string | null>(null);
  const [requested, setRequested] = useState(false);
  const requestingRef = useRef(false);
  const [buildError, setBuildError] = useState<FriendlyMessage | null>(null);
  const [recording, setRecording] = useState<Recording | null>(null);
  const [uploading, setUploading] = useState(false);
  const [dishBusy, setDishBusy] = useState(false);
  const [dishError, setDishError] = useState<FriendlyMessage | null>(null);
  // Tên món vừa đổi hoặc món vừa xác nhận khi video đã có bản dựng: chữ trên video chưa theo kịp.
  const [textStale, setTextStale] = useState(false);
  const [toast, setToast] = useState("");
  // Độ dài thật của video đang xem (theo mã bản dựng): để khung xem, thanh đáy và thanh phát nói cùng một số.
  const [measured, setMeasured] = useState<{ id: string; ms: number } | null>(null);
  const [reporting, setReporting] = useState(false);
  const [reportKind, setReportKind] = useState<FeedbackKind | undefined>(undefined);

  /* ---- Trạng thái dựng thật: hỏi máy chủ tới khi dựng xong ---- */
  const fetchSnapshot = useCallback(async (): Promise<RenderSnapshot> => {
    const timeline = await getTimelineDetail(timelineId);
    const job = jobId ? await getJobDetail(jobId) : null;
    if (timeline.render_status !== "editorial_qc") return { timeline, job };
    const queued = await getJobs({ kind: "editorial_qc", status: "queued", limit: 20 });
    return { timeline, job, aiWaits: (queued?.items ?? []).filter(isAiWaiting) };
  }, [timelineId, jobId]);
  const poll = usePoll<RenderSnapshot>(`${timelineId}:${jobId ?? ""}`, fetchSnapshot, renderSettled, BUILD_POLL_MS);
  // usePoll còn giữ dữ liệu của khoá trước một nhịp: chỉ tin dữ liệu của video này.
  const snap = poll.data && poll.data.timeline.id === timelineId ? poll.data : null;
  const timeline = snap?.timeline ?? detail;
  const status = timeline.render_status ?? null;
  const renderId = timeline.render_id ?? null;
  const jobFailed = snap ? renderJobFailed(snap) && snap.job : null;
  // Vừa bấm dựng mà chưa có câu trả lời nào của lần hỏi mới: coi là đang chờ tới lượt.
  const building = snap ? !renderSettled(snap) : jobId !== null || !renderSettled({ timeline: detail, job: null });
  const settled = !building;

  const loadClaims = useCallback(async () => {
    try {
      setClaims((await getClaims(timelineId)) ?? []);
    } catch {
      /* giữ danh sách cũ: màn vẫn dùng được */
    }
  }, [timelineId]);
  useEffect(() => {
    void loadClaims();
  }, [loadClaims]);

  const plan = readAudioPlan(timeline);
  useEffect(() => {
    if (!plan.voiceover) return;
    let cancelled = false;
    getVoices()
      .then((list) => {
        if (!cancelled) setVoices(list ?? []);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, [plan.voiceover]);

  const reloadTimeline = () => {
    poll.restart();
    if (!onReloaded) return;
    void Promise.resolve(getTimelineDetail(timelineId)).then(
      (next) => {
        if (next) onReloaded(next);
      },
      () => undefined
    );
  };

  const review = useReviewDecision(settled ? renderId : null, status, {
    onChanged: poll.restart,
    onOpenTimeline: (id) => router.replace(editorHref(id)),
    onDecided: (kind) => setToast(TOAST_BY_DECISION[kind]),
  });
  const reviewDetail = review.detail;

  /* ---- Món cần xác nhận ---- */
  const items = dishItems(claims);
  const counts = dishCounts(items);
  const frozen = claimsFrozen(status, building);
  const hasBuild = status !== null;

  const changeClaims = async (action: () => Promise<ClaimView[]>, done: string, failed: string) => {
    setDishBusy(true);
    setDishError(null);
    try {
      setClaims((await action()) ?? []);
      setToast(done);
      if (hasBuild) setTextStale(true);
    } catch (err) {
      setDishError(friendlyError(err, failed));
      void loadClaims();
    } finally {
      setDishBusy(false);
    }
  };
  // Tick xác nhận đi đúng đường của màn cũ: chủ vouch cho câu của kịch bản; máy chủ ghi sự kiện claim_edit (lý do "dish_name").
  const tick = (item: DishItem) => changeClaims(() => approveClaim(timelineId, item.index, { note: DISH_TICK_NOTE }), TOAST_DISH_TICKED, DISH_TICK_FAILED);
  const rename = (item: DishItem, name: string) => {
    // Đổi tên món chỉ đổi tên, giữ nguyên câu trong kịch bản: máy chủ ghi đó là "sửa tên món" (lý do dish_name), tách khỏi sửa lời.
    const payload: EditIn = item.isDish ? { text: item.text, dish_name: name } : { text: name };
    return changeClaims(() => editClaim(timelineId, item.index, payload), TOAST_DISH_SAVED, DISH_SAVE_FAILED);
  };

  /* ---- Dựng ---- */
  const ideaPending = ideaNeedsReview(timeline.validation_report);
  const blockers = buildBlockers({ menu, menuCheckingText: MENU_CHECKING_TEXT, menuFailedText: MENU_CHECK_FAILED_TEXT, uploading, claims, ideaPending });
  const canBuild = blockers.length === 0 && !requested && !building;

  const build = async () => {
    if (requestingRef.current || !canBuild) return;
    requestingRef.current = true;
    setRequested(true);
    setBuildError(null);
    try {
      const job: JobOut = recording ? await renderScript(timeline.script_id, { voiceover_upload_id: recording.uploadId }) : await renderScript(timeline.script_id);
      setJobId(job.id);
      setTextStale(false);
      setToast(TOAST_REBUILD_SENT);
      requestingRef.current = false;
      setRequested(false);
    } catch (err) {
      requestingRef.current = false;
      setRequested(false);
      setBuildError(friendlyError(err, BUILD_REQUEST_FAILED));
      // Điều gì đó chặn dựng thì cổng đang hiện có thể đã cũ: hỏi lại.
      void loadClaims();
      poll.restart();
    }
  };

  /* ---- Khung giữa ---- */
  const videoUrl = reviewDetail ? reviewDetail.review_url || reviewDetail.preview_url || null : null;
  const failedText = jobFailed
    ? friendlyJobError(jobFailed, BUILD_FAILED_FALLBACK).text
    : status === "failed"
      ? friendlyText(reviewDetail?.last_error, BUILD_FAILED_FALLBACK).text
      : null;
  const progress = renderProgress(status) ?? { step: 0, total: RENDER_STAGE_COUNT, label: "" };
  // Món vừa đổi tên / xác nhận sau khi đã dựng thì chữ trên video cũ: cũng dựng lại được từ nút ở đầu cột giữa (không nhân đôi nút trong cột trái).
  const rebuildable = !building && (status === "rejected" || status === "revision_requested" || (textStale && hasBuild));

  const pill = building
    ? { label: STATUS_BUILDING, tone: "waiting" as const }
    : failedText !== null
      ? { label: STATUS_BUILD_FAILED, tone: "bad" as const }
      : !status
        ? { label: STATUS_NOT_BUILT, tone: "neutral" as const }
        : { label: videoStatusLabel(status), tone: status === "approved" ? ("done" as const) : status === "rejected" ? ("bad" as const) : ("waiting" as const) };

  const sound = hasSound(plan, reviewDetail?.warnings ?? []);
  const voiceOn = builtWithVoice(plan, reviewDetail?.warnings ?? []);
  const used = voiceInUse(voices, plan);
  // MỘT nguồn thời lượng: video đang xem nếu đã biết độ dài thật, không thì kịch bản.
  const videoMs = reviewDetail && measured?.id === reviewDetail.id ? measured.ms : null;
  const durationMs = displayDurationMs(videoMs, timeline.duration_ms);
  // Bản dựng mới nhất lỗi (và chưa có bản xem được) thì không ghi "Bản dựng thử" và không cho tải.
  const viewKind = viewableBuild({ hasVideoUrl: Boolean(videoUrl), status, jobFailed: Boolean(jobFailed) });
  // Chỉ bản đang xem là bản đã duyệt mới được gọi là "Bản đã duyệt" và tải "Tải video".
  const approvedView = viewKind === "current" && status === "approved";
  const clock = viewKind === "none" ? null : clockOf(durationMs);
  const barEmpty = pill.label === headerStatus && clock === null && !rebuildable;

  const stage = (() => {
    if (building) {
      return (
        <StageFrame>
          <div role="status" className="flex h-full w-full flex-col items-center justify-center gap-3 bg-ed-bg/90 p-6 text-center">
            <span aria-hidden="true" className="inline-block h-10 w-10 animate-spin rounded-full border-[3px] border-ed-line2 border-t-ed-warn" />
            <p className="m-0 text-[15px] font-semibold text-ed-text">{progress.step > 0 ? buildingText(progress.label) : BUILDING_WAIT}</p>
            <div className="h-2 w-[82%] overflow-hidden rounded-full border border-ed-line bg-ed-sub">
              <div className="h-full rounded-full bg-gradient-to-r from-ed-primary to-ed-warn transition-all" style={{ width: `${Math.max(5, Math.round((progress.step / progress.total) * 100))}%` }} />
            </div>
            {progress.step > 0 ? <p className={`m-0 ${MUTED}`}>{buildingStep(progress.step, progress.total)}</p> : null}
            {poll.error ? (
              <div className="flex flex-col items-center gap-2">
                <Notice message={{ text: POLL_LOST, menuLink: false }} />
                <button type="button" onClick={poll.restart} className={BTN}>
                  {POLL_RETRY}
                </button>
              </div>
            ) : null}
            <ClaudeWaitNotice jobs={snap?.aiWaits ?? []} onRetried={poll.restart} />
          </div>
        </StageFrame>
      );
    }
    if (failedText !== null) {
      return (
        <StageFrame>
          <div className="flex h-full w-full flex-col items-center justify-center gap-3 bg-ed-bg/90 p-6 text-center">
            <span aria-hidden="true" className="flex h-11 w-11 items-center justify-center rounded-full border-[1.5px] border-ed-bad bg-ed-bad/15 text-xl font-bold text-ed-bad">
              !
            </span>
            <p className="m-0 text-[15px] font-semibold text-ed-bad">{BUILD_FAILED_TITLE}</p>
            <p className={`m-0 max-w-[260px] ${MUTED}`}>{failedText}</p>
            <button type="button" onClick={build} disabled={!canBuild} className={BTN_PRIMARY}>
              {RETRY_BUILD_LABEL}
            </button>
          </div>
        </StageFrame>
      );
    }
    if (!status || !renderId) {
      return (
        <StageFrame>
          <div className="flex h-full w-full flex-col items-center justify-center gap-3 p-6 text-center">
            <p className="m-0 text-[15px] font-semibold text-ed-text">{NOT_BUILT_TITLE}</p>
            <p className={`m-0 max-w-[260px] ${MUTED}`}>{NOT_BUILT_NOTE}</p>
            <button type="button" onClick={build} disabled={!canBuild} className={BTN_PRIMARY}>
              {requested ? BUILD_SENT_LABEL : BUILD_LABEL}
            </button>
            {blockers.length > 0 ? (
              <ul data-testid="render-blockers" className="m-0 list-disc pl-5 text-left text-xs text-ed-warn">
                {blockers.map((reason) => (
                  <li key={reason}>{reason}</li>
                ))}
              </ul>
            ) : null}
            {menu === "failed" ? (
              <button type="button" onClick={checkMenu} className={`border-0 bg-transparent p-0 text-xs font-semibold text-ed-accent underline ${FOCUS}`}>
                {MENU_RECHECK_LABEL}
              </button>
            ) : null}
            {menu === "missing" ? (
              <Link href={MENU_SETTINGS_HREF} className="text-xs font-semibold text-ed-accent no-underline hover:underline">
                {MENU_LINK_LABEL}
              </Link>
            ) : null}
          </div>
        </StageFrame>
      );
    }
    if (videoUrl && reviewDetail) {
      return <VideoStage key={reviewDetail.id} src={videoUrl} durationMs={durationMs} onDuration={(ms) => setMeasured({ id: reviewDetail.id, ms })} clips={timeline.lineage.clips} sound={sound} approved={approvedView} />;
    }
    return (
      <StageFrame>
        <div className="flex h-full w-full flex-col items-center justify-center gap-2 p-6 text-center">
          {review.loadError ? (
            <>
              <Notice message={review.loadError} />
              <button type="button" onClick={review.retryLoad} className={BTN}>
                {RETRY_LABEL}
              </button>
            </>
          ) : (
            <p className={`m-0 ${MUTED}`}>{VIDEO_LOADING}</p>
          )}
        </div>
      </StageFrame>
    );
  })();

  const voiceSummary = !plan.voiceover ? SUMMARY_VOICE_NONE : !voiceOn && reviewDetail ? SUMMARY_VOICE_NONE : used?.display_name ?? (recording ? SUMMARY_VOICE_RECORDING : SUMMARY_VOICE_STUDIO);
  const aiCount = reviewDetail ? aiCheckItems(reviewDetail).length : 0;

  const redoQueued = (conceptId: string, job: JobOut) => router.push(scriptJobHref(conceptId, job.id, featureFlags.createV3));
  const deleted = () => router.push(featureFlags.createV3 ? "/" : createHref({ step: "ideas" }));

  return (
    <div data-testid="build-review" className="ed-legacy flex h-full min-h-0 flex-col">
      <div className="grid min-h-0 flex-1 grid-cols-[386px_minmax(360px,1fr)_400px] gap-4 px-4 py-3">
        {/* ---- Cột trái ---- */}
        <div ref={leftRef} className={`ed-scroll-bar flex min-h-0 flex-col gap-3 overflow-y-auto pr-1 [&>*]:shrink-0 ${leftMore ? "ed-more-below" : ""}`}>
          <DishPanel
            approved={approvedView}
            items={items}
            frozen={frozen}
            busy={dishBusy}
            error={dishError}
            needsRebuild={textStale && hasBuild && !building}
            rebuildBlockers={blockers}
            onTick={tick}
            onRename={rename}
          />
          {ideaPending ? (
            <ConfirmPanel
              timelineId={timelineId}
              claims={[]}
              ideaPending
              ideaReason={ideaReviewReason(timeline.validation_report)}
              onReportBadIdea={() => {
                setReportKind("bad_idea");
                setReporting(true);
              }}
              onChanged={poll.restart}
            />
          ) : null}
          <VoicePanel
            plan={plan}
            voices={voices}
            used={used}
            recording={
              plan.voiceover ? (
                <details className="text-[13px]">
                  <summary className={`cursor-pointer text-ed-accent ${FOCUS}`}>{VOICE_RECORDING_SUMMARY}</summary>
                  <div className="pt-2">
                    <VoiceoverChoice timelineId={timelineId} voiceover={readTimelinePlan(timeline).voiceover} recording={recording} onRecording={setRecording} onUploading={setUploading} />
                  </div>
                </details>
              ) : null
            }
          />
          {status === "approved" && settled ? <Suggest3dBlock timelineId={timelineId} onChanged={reloadTimeline} renderApproved /> : null}
        </div>

        {/* ---- Cột giữa ---- */}
        <section aria-label={stageAria(approvedView)} className="flex min-h-0 flex-col items-center gap-2.5">
          {/* Thanh chẳng có gì để nói (không huy hiệu, không thời lượng, không nút dựng lại) thì bỏ khung, chỉ còn nút ? (U-polish vòng 3). */}
          <div className={`flex w-full flex-none flex-wrap items-center gap-2 ${barEmpty ? "justify-end" : "rounded-xl border border-ed-line bg-ed-panel px-2.5 py-1.5"}`}>
            <div className="flex flex-1 items-center gap-2">
              {/* Trạng thái trùng với huy hiệu ở thanh trên thì không nhắc lại ngay sát đó (U-polish mục 18). */}
              {pill.label !== headerStatus ? (
                <span data-testid="video-status" className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-[3px] text-xs font-medium ${PILL_TONE[pill.tone]}`}>
                  <span aria-hidden="true" className="inline-block h-2 w-2 rounded-full bg-current" />
                  {pill.label}
                </span>
              ) : null}
              {clock ? <span className={MUTED}>{durationLabel(clock)}</span> : null}
            </div>
            {rebuildable ? (
              <button type="button" onClick={build} disabled={!canBuild} className={BTN}>
                {REJECTED_REBUILD}
              </button>
            ) : null}
            <HelpButton label={BUILD_HELP_ARIA}>{BUILD_HELP_TEXT}</HelpButton>
          </div>
          {buildError ? <Notice message={buildError} /> : null}
          {stage}
        </section>

        {/* ---- Cột phải ---- */}
        <div className="flex min-h-0 flex-col">
          <DecisionPanel
            renderId={settled ? renderId : null}
            status={settled ? status : null}
            review={review}
            dishSummary={counts.total === 0 ? SUMMARY_DISH_NONE : summaryDish(counts.clear, counts.total)}
            dishUnclear={counts.unclear}
            voiceSummary={voiceSummary}
            voiceChip={plan.voiceover}
            aiCount={aiCount}
            detail={reviewDetail}
            onOpenAi={() => onOpenView("ai-bao")}
            onReport={() => {
              setReportKind(undefined);
              setReporting(true);
            }}
          />
        </div>
      </div>

      {reporting ? (
        <ReportDialog
          detail={timeline}
          initialKind={reportKind}
          onClose={() => setReporting(false)}
          onSent={() => {
            setReporting(false);
            setToast(TOAST_REPORTED);
          }}
          onRedoQueued={(conceptId, job) => {
            setReporting(false);
            redoQueued(conceptId, job);
          }}
          onDeleted={() => {
            setReporting(false);
            deleted();
          }}
        />
      ) : null}

      {/* ---- Chân màn ---- */}
      <footer className="flex h-[52px] flex-none items-center gap-3 whitespace-nowrap border-t border-ed-line bg-ed-panel px-4">
        <span aria-hidden="true" className={`inline-block h-2 w-2 flex-none rounded-full ${building ? "bg-ed-warn" : failedText !== null ? "bg-ed-bad" : viewKind === "current" ? "bg-ed-ok" : "bg-ed-faint"}`} />
        <span className="text-sm font-semibold">{building ? FOOTER_BUILDING : viewKind === "previous" && clock ? footerPrevious(clock) : footerTitle(clock, approvedView)}</span>
        <span className={MUTED}>{footerDetail(counts.clear, counts.total, plan.voiceover ? FOOTER_VOICE_ON : FOOTER_VOICE_OFF)}</span>
        <span role="status" aria-live="polite" className="text-[12.5px] font-medium text-ed-ok">
          {toast}
        </span>
        <span className="flex-1" />
        <button type="button" onClick={() => onOpenView("canh")} className={BTN}>
          {FOOTER_BACK}
        </button>
        {/* Đã duyệt thì không có nút tải ở chân màn: cột phải đã có "Video (MP4)" (nút tải đúng bản nét cao). */}
        {approvedView ? null : videoUrl && viewKind !== "none" ? (
          <a href={videoUrl} download={`vian-${reviewDetail?.id ?? "xem-thu"}-xem-thu.mp4`} className={`${BTN} no-underline`}>
            {viewKind === "previous" ? FOOTER_DOWNLOAD_PREVIOUS : FOOTER_DOWNLOAD}
          </a>
        ) : failedText !== null ? (
          <button type="button" disabled className={`${BTN} cursor-not-allowed opacity-50`}>
            {FOOTER_DOWNLOAD}
          </button>
        ) : null}
      </footer>
    </div>
  );
}
