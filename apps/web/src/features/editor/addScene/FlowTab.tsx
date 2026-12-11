"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { TimelineDetail } from "@/lib/api";
import CostConfirm from "../CostConfirm";
import {
  cancelFlowJob,
  createTimelineFlowJob,
  getFlowOptions,
  getTimeline,
  getTimelineFlowJobs,
  importFlowClip,
  type FlowJob,
  type FlowOptions,
} from "./addSceneApi";
import {
  apiErrorText,
  buildTimelineFlowJobIn,
  FLOW_POLL_MAX,
  FLOW_POLL_MS,
  isPlaceBetweenScenes,
  jobsToApply,
  placeFrames,
  placeFramesHavePictures,
  usedSceneIds,
  type LineageClip,
} from "./addSceneModel";
import {
  AI_SCENE_LABEL,
  AI_SCENE_NOTE,
  FLOW_CREATED_TEXT,
  FLOW_CREATE_FAILED,
  FLOW_CREATING,
  FLOW_FRAMES_LABEL,
  FLOW_FRAME_END,
  FLOW_FRAME_START,
  FLOW_INSERT_WAIT_ENDED,
  FLOW_JOBS_ARIA,
  FLOW_JOBS_TITLE,
  FLOW_LOADING,
  FLOW_LOAD_FAILED,
  FLOW_NEEDS_NEIGHBOURS,
  FLOW_NOT_PICKED,
  FLOW_NO_PICTURE,
  FLOW_PLACE_WAITING,
  FLOW_REFRESH,
  FLOW_RETRY,
  FLOW_SITUATION_LABEL,
  FLOW_SITUATION_PLACEHOLDER,
  FLOW_VIDEO_RELOAD_FAILED,
  flowCostQuestion,
  flowCreateButton,
  flowPlaceText,
} from "./addSceneText";
import FlowJobCard from "./FlowJobCard";
import { friendlyText } from "@/lib/labels";
import { BTN, BTN_PRIMARY, ERROR_LINE, INPUT, LABEL, NOTE_LINE } from "./addSceneStyles";

type Load = { status: "loading" } | { status: "error" } | { status: "ready"; options: FlowOptions; jobs: FlowJob[] };

interface FlowTabProps {
  /** Mã video: gói Flow nằm theo CHỖ trong video này (W3), cảnh mới tự vào đúng chỗ khi clip nhập xong. */
  timelineId: string;
  clips: readonly LineageClip[];
  /** Vị trí chèn trong video (khe đang chọn trên dải cảnh): cảnh ngay trước và ngay sau chỗ này làm khung đầu / khung cuối. */
  index: number;
  /** Máy chủ đã chèn cảnh AI vào video: bản video mới và mã các cảnh mới (theo thứ tự). */
  onInserted?: (timeline: TimelineDetail, sceneIds: string[]) => void;
}

const plain = (text: string): string => friendlyText(text, "").text;

/**
 * Tab Cảnh AI Flow. Flow chạy trong Chrome của chủ, nên ở đây chỉ CHUẨN BỊ gói (lời lệnh + hai khung hình thật + chi phí) cho chỗ
 * đang chọn trên dải cảnh, rồi chờ chủ chạy và nhập lại clip đã lưu; máy chủ tự chèn cảnh khi clip đã vào Kho. Sau khi gửi clip,
 * tab hiện "Đang chèn cảnh…", đọc lại gói mỗi vài giây và báo lên trên để làm mới video khi cảnh đã vào.
 * Tốn lượt: chưa đồng ý thì KHÔNG gọi API nào tạo gói; "Thôi" cũng không gọi.
 */
export default function FlowTab({ timelineId, clips, index, onInserted }: FlowTabProps) {
  const [load, setLoad] = useState<Load>({ status: "loading" });
  const [situation, setSituation] = useState("");
  const [asking, setAsking] = useState(false);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<string | null>(null);
  const [created, setCreated] = useState(false);
  const [sent, setSent] = useState<ReadonlySet<string>>(() => new Set());
  const [watching, setWatching] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const alive = useRef(true);
  const attempts = useRef(0);
  const handled = useRef(new Set<string>());
  const clipsRef = useRef(clips);
  const onInsertedRef = useRef(onInserted);

  useEffect(() => {
    clipsRef.current = clips;
    onInsertedRef.current = onInserted;
  });

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  /** Gói đã chèn cảnh mà video đang xem chưa có: đọc lại video và báo lên trên (mỗi gói một lần). */
  const applyInserted = useCallback(
    (jobs: FlowJob[]) => {
      const due = jobsToApply(jobs, usedSceneIds(clipsRef.current), handled.current);
      if (due.length === 0) return;
      setWatching(false);
      for (const job of due) handled.current.add(job.id);
      getTimeline(timelineId).then(
        (timeline) => {
          if (!alive.current) return;
          const present = new Set(usedSceneIds(timeline.lineage.clips));
          // Chỉ báo những cảnh thật sự có trong video (chủ có thể đã xoá bớt), theo thứ tự máy chủ chèn.
          const ids = due.flatMap((job) => job.inserted ?? []).filter((id) => present.has(id));
          if (ids.length > 0) onInsertedRef.current?.(timeline, ids);
        },
        () => {
          if (alive.current) setNote(FLOW_VIDEO_RELOAD_FAILED);
        }
      );
    },
    [timelineId]
  );

  const reload = useCallback(
    (quiet: boolean) => {
      if (!quiet) setLoad({ status: "loading" });
      Promise.all([getFlowOptions(), getTimelineFlowJobs(timelineId)]).then(
        ([options, jobs]) => {
          if (!alive.current) return;
          setLoad({ status: "ready", options, jobs });
          applyInserted(jobs);
        },
        () => {
          if (alive.current && !quiet) setLoad({ status: "error" });
        }
      );
    },
    [timelineId, applyInserted]
  );

  useEffect(() => {
    reload(false);
  }, [reload]);

  useEffect(() => {
    if (!watching) return;
    const timer = setInterval(() => {
      attempts.current += 1;
      if (attempts.current > FLOW_POLL_MAX) {
        setWatching(false);
        setNote(FLOW_INSERT_WAIT_ENDED);
        return;
      }
      reload(true);
    }, FLOW_POLL_MS);
    return () => clearInterval(timer);
  }, [watching, reload]);

  const frames = useMemo(() => placeFrames(clips, index), [clips, index]);
  const placeProblem = !isPlaceBetweenScenes(clips.length, index) || !frames
    ? FLOW_NEEDS_NEIGHBOURS
    : !placeFramesHavePictures(frames)
      ? FLOW_NO_PICTURE
      : null;

  if (load.status === "loading") {
    return (
      <p role="status" className={NOTE_LINE}>
        {FLOW_LOADING}
      </p>
    );
  }
  if (load.status === "error") {
    return (
      <div className="flex flex-col gap-2">
        <p role="alert" className={ERROR_LINE}>
          {FLOW_LOAD_FAILED}
        </p>
        <div>
          <button type="button" onClick={() => reload(false)} className={BTN}>
            {FLOW_RETRY}
          </button>
        </div>
      </div>
    );
  }

  const { options, jobs } = load;
  const placeWaiting = jobs.some((job) => job.status === "waiting_owner" && job.insert_at === index);
  const chosenSituation = options.situations.find((item) => item.key === situation) ?? null;
  const canCreate = chosenSituation !== null && placeProblem === null && !placeWaiting && !creating;
  const blockNote = placeProblem ?? (placeWaiting ? FLOW_PLACE_WAITING : null);

  const ask = () => {
    if (!canCreate) return;
    setCreateError(null);
    setCreated(false);
    setAsking(true);
  };

  const confirm = async () => {
    if (!canCreate) return;
    setAsking(false);
    setCreating(true);
    setCreateError(null);
    try {
      const job = await createTimelineFlowJob(timelineId, buildTimelineFlowJobIn(index, situation));
      if (!alive.current) return;
      setLoad({ status: "ready", options, jobs: [...jobs, job] });
      setCreated(true);
      setSituation("");
    } catch (err) {
      if (alive.current) setCreateError(apiErrorText(err, FLOW_CREATE_FAILED));
    } finally {
      if (alive.current) setCreating(false);
    }
  };

  /** Gửi clip đã lưu; từ đây tab đọc lại gói mỗi vài giây cho tới khi cảnh vào video. */
  const importClip = async (job: FlowJob, file: File) => {
    await importFlowClip(job.concept_id, job.id, file);
    if (!alive.current) return;
    attempts.current = 0;
    setNote(null);
    setSent((current) => new Set([...current, job.id]));
    setWatching(true);
  };

  const cancelJob = async (job: FlowJob) => {
    const next = await cancelFlowJob(job.concept_id, job.id);
    if (alive.current) setLoad({ status: "ready", options, jobs: jobs.map((item) => (item.id === job.id ? next : item)) });
  };

  const isInserting = (job: FlowJob): boolean =>
    watching && job.timeline_id != null && (job.inserted ?? []).length === 0 && (job.status === "imported" || sent.has(job.id));

  return (
    <div className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <span className="rounded-full border border-ed-cost/50 px-2 py-0.5 text-xs font-medium text-ed-cost">{AI_SCENE_LABEL}</span>
        <span className={NOTE_LINE}>{AI_SCENE_NOTE}</span>
      </div>

      {jobs.length > 0 ? (
        <section aria-label={FLOW_JOBS_ARIA} className="flex flex-col gap-2">
          <div className="flex items-center gap-2">
            <h3 className="m-0 flex-1 text-[13px] font-semibold">{FLOW_JOBS_TITLE}</h3>
            <button type="button" onClick={() => reload(true)} className={BTN}>
              {FLOW_REFRESH}
            </button>
          </div>
          <ul className="m-0 flex flex-col gap-2 p-0">
            {jobs.map((job) => (
              <FlowJobCard key={job.id} job={job} inserting={isInserting(job)} onImport={importClip} onCancel={cancelJob} />
            ))}
          </ul>
        </section>
      ) : null}
      {note ? (
        <p role="status" className={NOTE_LINE}>
          {note}
        </p>
      ) : null}

      <div className="flex flex-col gap-2.5">
        {placeProblem === FLOW_NEEDS_NEIGHBOURS ? null : <p className={NOTE_LINE}>{flowPlaceText(index)}</p>}

        <div>
          <label htmlFor="flow-situation" className={LABEL}>
            {FLOW_SITUATION_LABEL}
          </label>
          <select id="flow-situation" value={situation} onChange={(event) => setSituation(event.target.value)} className={INPUT}>
            <option value="">{FLOW_SITUATION_PLACEHOLDER}</option>
            {options.situations.map((item) => (
              <option key={item.key} value={item.key}>
                {item.label} ({item.seconds} giây)
              </option>
            ))}
          </select>
          {chosenSituation ? <p className={`${NOTE_LINE} mt-1`}>{plain(chosenSituation.use_when)}</p> : null}
        </div>

        <div>
          <p className={LABEL}>{FLOW_FRAMES_LABEL}</p>
          {frames && placeProblem === null ? (
            <div className="flex gap-2">
              {(
                [
                  [FLOW_FRAME_START, frames.start],
                  [FLOW_FRAME_END, frames.end],
                ] as const
              ).map(([label, frame]) => (
                <figure key={label} className="m-0 w-16">
                  {frame.picture ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img src={frame.picture} alt={label} className="aspect-[9/16] w-full rounded-md bg-ed-sub object-cover" />
                  ) : null}
                  <figcaption className="mt-0.5 text-xs text-ed-muted">{label}</figcaption>
                </figure>
              ))}
            </div>
          ) : (
            <p className={NOTE_LINE}>{placeProblem ?? FLOW_NO_PICTURE}</p>
          )}
        </div>

        {asking ? (
          <CostConfirm cost={options.cost_credits} question={flowCostQuestion(options.cost_label)} onConfirm={() => void confirm()} onCancel={() => setAsking(false)} />
        ) : (
          <div className="flex flex-col items-start gap-1.5">
            <button type="button" disabled={!canCreate} onClick={ask} className={BTN_PRIMARY}>
              {creating ? FLOW_CREATING : flowCreateButton(options.cost_credits)}
            </button>
            {blockNote && placeProblem === null ? <p className={NOTE_LINE}>{blockNote}</p> : null}
            {!canCreate && !creating && blockNote === null ? <p className={NOTE_LINE}>{FLOW_NOT_PICKED}</p> : null}
          </div>
        )}
      </div>

      {createError ? (
        <p role="alert" className={ERROR_LINE}>
          {createError}
        </p>
      ) : null}
      {created ? (
        <p role="status" className={NOTE_LINE}>
          {FLOW_CREATED_TEXT}
        </p>
      ) : null}
    </div>
  );
}
