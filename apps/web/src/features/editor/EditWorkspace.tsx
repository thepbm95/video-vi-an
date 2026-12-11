"use client";

import { useState } from "react";
import type { TimelineDetail } from "@/lib/api";
import { cutPicture } from "@/features/create/timelinePlan";
import { featureFlags } from "@/lib/featureFlags";
import EditorFrame, { type StatusTone } from "./EditorFrame";
import Segmented from "./Segmented";
import BuildReview from "./build/BuildReview";
import LegacyBuild from "./LegacyBuild";
import AddScenePanel from "./addScene/AddScenePanel";
import type { TimelineEditOut } from "./addScene/addSceneApi";
import AiReportTab from "./ai/AiReportTab";
import { NO_REVIEW, flaggedScenes, hasViewableBuild, type ReviewInfo } from "./ai/aiModel";
import type { EditorTimelineDetail } from "./editorFixtures.types";
import { clipIndexAtMs, type TransitionRules } from "./editorModel";
import { DEFAULT_EDITOR_VIEW, EDITOR_VIEWS, EDITOR_VIEWS_ARIA, type EditorView } from "./editorViews";
import EditorFooter from "./footer/EditorFooter";
import { PLACEHOLDER_STAGE_TEXT } from "./editorText";
import PlanPanel from "./plan/PlanPanel";
import ReviewTab from "./review/ReviewTab";
import ScenePanel from "./scene/ScenePanel";
import { clipsWithSourceText, hasSourceText } from "./sourceText";
import SceneStrip2 from "./strip/SceneStrip2";
import SteamLidSection from "./steam/SteamLidSection";
import { addSceneAria } from "./strip/stripText";
import TextView from "./text/TextView";
import TransitionLayer from "./transition/TransitionLayer";
import { useTimelineEditor } from "./useTimelineEditor";

interface EditWorkspaceProps {
  detail: TimelineDetail;
  title: string;
  statusLabel: string;
  statusTone?: StatusTone;
  /** Luật chuyển cảnh mạnh do server giữ (`GET /formats/{id}/transitions`). */
  rules?: TransitionRules | null;
  /** Cờ `editorBatchRevise`: bật thì nút "Gửi AI sửa tất cả" chạy thật. Mặc định theo cấu hình web (BẬT từ U13). */
  batchRevise?: boolean;
  /** Địa chỉ video bản đang xem cho "So trước / sau". Mặc định là video của bản dựng gần nhất (`review`). */
  currentVideoUrl?: string | null;
  /** Cờ `steamLid`: bật thì cảnh có nồi đậy vung hỏi "Vung mở ở giây nào?" và khoá nút bật khói tới khi có mốc. Mặc định theo cấu hình web (TẮT). */
  steamLid?: boolean;
  /** Video đã được duyệt: chỉ xem. */
  locked?: boolean;
  /** Kết quả AI kiểm và video của bản dựng gần nhất (`GET /reviews/{render_id}`); không có thì chưa có bản dựng. */
  review?: ReviewInfo;
  /** Màn con mở đầu (`?tab=`); mặc định "Chỉnh cảnh". */
  initialView?: EditorView;
}

/**
 * Thân màn biên tập sau khi đã có kịch bản: nối `useTimelineEditor` với khung, dải cảnh, panel cảnh, bộ đếm góp ý và các màn con
 * (task U13): Chỉnh cảnh, Lời & chữ, Xem & góp ý, AI báo, Dựng & duyệt. Dựng lại khi đổi kịch bản (nơi gọi đặt `key` theo mã
 * kịch bản).
 */
export default function EditWorkspace({
  detail,
  title,
  statusLabel,
  statusTone,
  rules = null,
  batchRevise = featureFlags.editorBatchRevise,
  currentVideoUrl = null,
  steamLid = featureFlags.steamLid,
  locked: lockedProp = false,
  review = NO_REVIEW,
  initialView = DEFAULT_EDITOR_VIEW,
}: EditWorkspaceProps) {
  // `TimelineDetail.data` không có kiểu trong generated.ts; mô hình đọc phòng thủ nên ép về kiểu biên tập.
  const editorDetail = detail as EditorTimelineDetail;
  // "AI báo": cảnh có chữ sẵn trong clip gốc + cảnh mà AI ghi nhận ở một mốc giờ của bản dựng.
  const [options] = useState(() => ({ rules, flagged: flaggedScenes(detail, review.points) }));
  const editor = useTimelineEditor(editorDetail, options, hasViewableBuild(review));
  // Bản kịch bản đang xem: đổi khi máy chủ chèn thêm cảnh hoặc lưu chữ (ảnh trên dải cảnh và thông tin cảnh theo bản này).
  const [current, setCurrent] = useState(detail);
  const [insert, setInsert] = useState<{ after: number; selected: number } | null>(null);
  const insertAfter = insert && insert.selected === editor.selected ? insert.after : null;
  const [view, setView] = useState<EditorView>(initialView);
  // Tab chữ giữ chữ đang sửa chưa lưu: đã mở thì để nguyên (ẩn) khi sang màn khác.
  const [textOpened, setTextOpened] = useState(initialView === "chu");
  // Mốc giờ đang xem ở "Xem & góp ý" (cho tab chữ) và mốc cần mở tới khi sang đó từ "AI báo".
  const [watchedMs, setWatchedMs] = useState<number | null>(null);
  const [startAt, setStartAt] = useState<number | null>(null);
  const [failedPicture, setFailedPicture] = useState<string | null>(null);

  const locked = lockedProp || current.render_status === "approved";
  const videoUrl = currentVideoUrl ?? review.videoUrl;
  const selectedClip = current.lineage.clips.find((clip) => clip.index === editor.selected);

  const show = (next: EditorView) => {
    if (next === "chu") setTextOpened(true);
    if (next !== "xem") setStartAt(null);
    setView(next);
  };
  const openScene = (clipIndex: number) => {
    editor.actions.select(clipIndex);
    setView("canh");
  };
  const seekAndWatch = (ms: number) => {
    setStartAt(ms);
    setWatchedMs(ms);
    setView("xem");
  };

  /** Máy chủ vừa ghi hiệu ứng 3D lên chính video này: đọc lại bản mới cho cả màn và bộ sửa (dải cảnh, chữ). */
  const onReloaded = (timeline: TimelineDetail) => {
    setCurrent(timeline);
    editor.actions.serverNormalized(timeline as EditorTimelineDetail);
  };

  const onInserted = (out: TimelineEditOut, sceneId: string, at: number) => {
    setCurrent(out.timeline);
    editor.actions.sceneInserted(at, sceneId, out.timeline as EditorTimelineDetail);
    setInsert(null);
  };

  /** Cảnh AI của Flow vừa được máy chủ chèn: lấy bản video mới, mỗi cảnh mới vào dải cảnh ở đúng chỗ của nó. */
  const onFlowInserted = (timeline: TimelineDetail, sceneIds: string[]) => {
    setCurrent(timeline);
    for (const sceneId of sceneIds) {
      const at = timeline.lineage.clips.findIndex((clip) => clip.scene_id === sceneId);
      if (at >= 0) editor.actions.sceneInserted(at, sceneId, timeline as EditorTimelineDetail);
    }
    setInsert(null);
  };

  const pictures: (string | null)[] = [];
  for (const clip of current.lineage.clips) pictures[clip.index] = cutPicture(clip.scene, clip.source_in_ms, clip.source_out_ms);

  // Tab chữ: chữ của cảnh đang chọn; mốc thêm chữ mới là mốc đang xem nếu nằm trong cảnh, không thì đầu cảnh.
  const sceneRange = selectedClip ? { startMs: selectedClip.timeline_in_ms, endMs: selectedClip.timeline_in_ms + selectedClip.duration_ms } : null;
  const textMs =
    sceneRange && watchedMs !== null && watchedMs >= sceneRange.startMs && watchedMs < sceneRange.endMs ? watchedMs : (sceneRange?.startMs ?? undefined);
  const seekFromText = (ms: number) => {
    const clips = editor.state.clips;
    if (clips.length > 0) editor.actions.select(clipIndexAtMs(clips, ms));
    setWatchedMs(ms);
  };

  const picture = pictures[editor.selected] ?? null;
  // Ảnh lỗi tải (clip gốc đã xoá, mạng): quay về khung trống thay vì hiện ảnh vỡ.
  const stagePicture = picture !== null && picture !== failedPicture ? picture : null;

  // Màn "Dựng & duyệt" mới tự lo bố cục và chân màn: không có dải cảnh, không có chân góp ý.
  const buildV3 = featureFlags.editorBuildV3;
  const ownScreen = view === "dung" && buildV3;

  const body =
    view === "canh" ? undefined : (
      <>
        {textOpened ? (
          <div hidden={view !== "chu"}>
            <TextView
              detail={current}
              onDetail={setCurrent}
              locked={locked}
              currentMs={textMs}
              sceneRange={sceneRange}
              onSeek={seekFromText}
              imageUrl={stagePicture}
            />
          </div>
        ) : null}
        {view === "xem" ? (
          <ReviewTab
            videoUrl={videoUrl}
            clips={editor.state.clips}
            marks={editor.state.marks}
            aiPoints={review.points}
            sceneImages={pictures}
            locked={locked}
            startAtMs={startAt}
            onAddMark={editor.actions.addMark}
            onSetMarkText={editor.actions.setMarkText}
            onRemoveMark={editor.actions.removeMark}
            onOpenScene={openScene}
            onWatched={editor.actions.markWatched}
            onTimeChange={setWatchedMs}
          />
        ) : null}
        {view === "ai-bao" ? (
          <AiReportTab
            hasRender={review.hasRender}
            failure={review.failure}
            summary={review.summary}
            items={review.items}
            points={review.points}
            sourceTextScenes={clipsWithSourceText(current)}
            clips={editor.state.clips}
            onOpenScene={openScene}
            onSeek={seekAndWatch}
          />
        ) : null}
        {view === "dung" ? (
          buildV3 ? (
            <BuildReview detail={current} onOpenView={show} onReloaded={onReloaded} headerStatus={statusLabel} />
          ) : (
            <LegacyBuild timelineId={current.id} hasRender={Boolean(current.render_status)} />
          )
        ) : null}
      </>
    );

  return (
    <EditorFrame
      title={title}
      statusLabel={statusLabel}
      statusTone={statusTone}
      guideStep={editor.guideStep}
      actions={<Segmented ariaLabel={EDITOR_VIEWS_ARIA} options={EDITOR_VIEWS} value={view} onChange={show} />}
      body={body}
      flush={ownScreen}
      left={<PlanPanel detail={current} onDetail={setCurrent} onReloaded={onReloaded} locked={locked} strong={editor.strong} />}
      stage={
        <div className="flex aspect-[9/16] h-full max-h-full items-center justify-center overflow-hidden rounded-[14px] border border-ed-line bg-[#0F0C0A] shadow-[0_12px_40px_rgba(0,0,0,0.45)] text-center text-[13px] text-ed-faint">
          {stagePicture ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img src={stagePicture} alt={`Cảnh ${editor.selected + 1}`} onError={() => setFailedPicture(stagePicture)} className="h-full w-full object-cover" />
          ) : (
            <span className="px-6">{PLACEHOLDER_STAGE_TEXT}</span>
          )}
        </div>
      }
      right={
        insertAfter !== null ? (
          <AddScenePanel
            title={addSceneAria(insertAfter + 1, insertAfter === editor.scenes.length - 1)}
            timelineId={current.id}
            clips={current.lineage.clips}
            index={insertAfter + 1}
            onClose={() => setInsert(null)}
            onInserted={onInserted}
            onFlowInserted={onFlowInserted}
          />
        ) : steamLid ? (
          <div className="flex flex-col gap-3">
            <ScenePanel editor={editor} sourceText={selectedClip ? hasSourceText(selectedClip) : false} />
            {editor.scenes[editor.selected] ? (
              <SteamLidSection
                timeline={current}
                clipIndex={editor.selected}
                durationMs={editor.scenes[editor.selected].durationMs}
                startMs={editor.scenes[editor.selected].timelineInMs}
                videoUrl={currentVideoUrl}
                readOnly={locked}
                onTimeline={setCurrent}
                onEffectEdit={editor.actions.noteEffectEdit}
              />
            ) : null}
          </div>
        ) : (
          <ScenePanel editor={editor} sourceText={selectedClip ? hasSourceText(selectedClip) : false} />
        )
      }
      footer={
        ownScreen
          ? undefined
          : (mode) => <EditorFooter timelineId={detail.id} editor={editor} full={mode === "full"} batchRevise={batchRevise} currentVideoUrl={videoUrl} />
      }
      strip={
        ownScreen
          ? undefined
          : (mode) => (
              <TransitionLayer timelineId={detail.id} format={detail.format ?? null} editor={editor} pictures={pictures}>
                {(transition) => (
                  <SceneStrip2
                    editor={editor}
                    pictures={pictures}
                    full={mode === "full"}
                    onAddScene={(after) => setInsert({ after, selected: editor.selected })}
                    insertAfter={insertAfter}
                    onOpenTransition={transition.onOpenTransition}
                    openTransition={transition.openTransition}
                  />
                )}
              </TransitionLayer>
            )
      }
    />
  );
}
