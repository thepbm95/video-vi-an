"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  getMediaUrl,
  getMenuItems,
  reportTimeline,
  type FeedbackKind,
  type FeedbackSceneIn,
  type JobOut,
  type MenuItemOut,
  type TimelineDetail,
} from "@/lib/api";
import {
  FEEDBACK_KIND_LABELS,
  FEEDBACK_KIND_ORDER,
  FEEDBACK_REASON_MAX,
  IN_FLIGHT_STATUSES,
  LESSONS_SETTINGS_HREF,
  REPORT_BAD_IDEA_TEXT,
  REPORT_DEMOTE_TEXT,
  REPORT_MENU_FAILED_TEXT,
  REPORT_NO_DISH_TEXT,
  REPORT_NO_JOB_TEXT,
  REPORT_NO_SCENES_TEXT,
  REPORT_REDO_RUNNING_TEXT,
  UNKNOWN_DISH_LABEL,
  friendlyError,
  type FriendlyMessage,
} from "@/lib/labels";
import Notice from "./Notice";

export const UNKNOWN_DISH = "__unknown__";
type Action = "none" | "redo" | "delete";

export interface ReportDialogProps {
  detail: TimelineDetail;
  /** The kind already chosen when the box opens (the idea question in step 3 opens it as bad_idea). */
  initialKind?: FeedbackKind;
  onClose: () => void;
  /** "Gửi và làm lại": the job rewriting the script of this idea. */
  onRedoQueued: (conceptId: string, job: JobOut) => void;
  onDeleted: () => void;
  /** "Chỉ gửi". */
  onSent: () => void;
}

interface SceneChoice {
  sceneId: string;
  number: number;
  thumb?: string;
  dishes: string[];
}

/** One entry per scene (a scene used twice appears once), numbered like the scene strip. */
export function scenesOf(detail: TimelineDetail): SceneChoice[] {
  const seen = new Set<string>();
  const out: SceneChoice[] = [];
  for (const clip of detail.lineage?.clips ?? []) {
    if (seen.has(clip.scene_id)) continue;
    seen.add(clip.scene_id);
    out.push({
      sceneId: clip.scene_id,
      number: clip.index + 1,
      thumb: clip.scene?.keyframe_urls?.[0],
      dishes: clip.scene?.dishes ?? [],
    });
  }
  return out;
}

/** The server refuses the same cases (approved, being rendered): the button is not even offered. */
export function canDelete(detail: TimelineDetail): boolean {
  const status = detail.render_status;
  return status !== "approved" && !(status && IN_FLIGHT_STATUSES.includes(status));
}

/** Shown in step 3 and 4 after "Chỉ gửi". */
export function ReportedNote() {
  return (
    <p role="status" className="text-xs text-emerald-300">
      Đã ghi bài học. Xem ở{" "}
      <Link href={LESSONS_SETTINGS_HREF} className="underline">
        {"Cài đặt > Bài học đã ghi"}
      </Link>
      .
    </p>
  );
}

const chip = (on: boolean) =>
  `px-3 py-1.5 rounded-xl text-sm font-semibold border ${on ? "bg-orange-600 border-orange-500 text-white" : "bg-slate-800 border-slate-700 text-slate-200"}`;

export default function ReportDialog({ detail, initialKind, onClose, onRedoQueued, onDeleted, onSent }: ReportDialogProps) {
  const [kind, setKind] = useState<FeedbackKind | null>(initialKind ?? null);
  const [reason, setReason] = useState("");
  const [picked, setPicked] = useState<string[]>([]);
  const [rightDish, setRightDish] = useState<Record<string, string>>({});
  const [menu, setMenu] = useState<MenuItemOut[]>([]);
  const [menuState, setMenuState] = useState<"loading" | "ready" | "failed">("loading");
  const [recorded, setRecorded] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<FriendlyMessage | null>(null);
  // "Gửi và làm lại" while this idea's rewrite is already running: the lesson is saved, the running
  // rewrite cannot take the scenes just reported; say so before following it.
  const [runningJob, setRunningJob] = useState<JobOut | null>(null);
  const firstChoice = useRef<HTMLButtonElement>(null);
  const keepButton = useRef<HTMLButtonElement>(null);
  const sending = useRef(false);
  const scenes = useMemo(() => scenesOf(detail), [detail]);
  const deletable = canDelete(detail);

  useEffect(() => firstChoice.current?.focus(), []);
  useEffect(() => {
    if (confirmDelete) keepButton.current?.focus();
  }, [confirmDelete]);
  useEffect(() => {
    let alive = true;
    getMenuItems()
      .then((items) => {
        if (!alive) return;
        setMenu(items ?? []);
        setMenuState("ready");
      })
      .catch(() => {
        if (alive) setMenuState("failed");
      });
    return () => {
      alive = false;
    };
  }, []);

  const needsScenes = kind === "wrong_dish" || kind === "bad_cut";
  const needsDish = kind === "wrong_dish";
  const showsScenes = kind !== null && kind !== "bad_idea";
  // A rewrite scripts the SAME idea again: no answer to "Ý tưởng không hợp" (the server refuses it too).
  const redoable = kind !== "bad_idea";
  const missing: string[] = [];
  if (!kind) missing.push("Chọn loại lỗi");
  if (!reason.trim()) missing.push("Ghi lý do");
  if (needsScenes && picked.length === 0) missing.push("Chọn ít nhất một cảnh sai");
  if (kind === "wrong_dish" && picked.some((id) => !rightDish[id])) missing.push("Chọn món đúng hoặc “Không rõ” cho mỗi cảnh sai món");
  const ready = missing.length === 0 && !busy && !recorded;

  const toggle = (id: string) => setPicked((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));

  const payloadScenes = (): FeedbackSceneIn[] => {
    if (!showsScenes) return [];
    const ordered = scenes.filter((s) => picked.includes(s.sceneId)).map((s) => s.sceneId);
    return ordered.map((id) => {
      if (kind !== "wrong_dish") return { scene_id: id } as FeedbackSceneIn;
      const right = rightDish[id];
      return (right === UNKNOWN_DISH ? { scene_id: id, unknown: true } : { scene_id: id, right_dish: right }) as FeedbackSceneIn;
    });
  };

  const send = async (action: Action) => {
    if (!ready || !kind || sending.current) return;
    sending.current = true;
    setBusy(true);
    setError(null);
    try {
      const result = await reportTimeline(detail.id, {
        kind,
        reason: reason.trim(),
        scenes: payloadScenes(),
        action,
      });
      if (action === "redo") {
        if (result.job?.status === "running") {
          setRecorded(true);
          setBusy(false);
          setRunningJob(result.job);
        } else if (result.job) onRedoQueued(detail.concept_id, result.job);
        else {
          // The lesson is saved but nothing was queued: stay open, and do not send (and record) it twice.
          setRecorded(true);
          setBusy(false);
          setError({ text: REPORT_NO_JOB_TEXT, menuLink: false });
        }
      } else if (action === "delete") onDeleted();
      else onSent();
    } catch (err) {
      sending.current = false;
      setBusy(false);
      setConfirmDelete(false);
      setError(friendlyError(err, "Chưa gửi được. Thử lại."));
    }
  };

  // Modal. The dialog may sit inside a form: Enter on anything but a button, the reason box or a dish
  // picker must not submit it (the reason box takes Enter as a new line, and neither it nor a select
  // submits a form). Tab stays inside, Escape closes like Huỷ.
  const onKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (
      event.key === "Enter" &&
      !(event.target instanceof HTMLButtonElement) &&
      !(event.target instanceof HTMLTextAreaElement) &&
      !(event.target instanceof HTMLSelectElement)
    ) {
      event.preventDefault();
    }
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      onClose();
      return;
    }
    if (event.key !== "Tab") return;
    const focusable = Array.from(event.currentTarget.querySelectorAll<HTMLElement>("button:not([disabled]), textarea, select:not([disabled])"));
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    const edge = event.shiftKey ? first : last;
    if (edge && document.activeElement === edge) {
      event.preventDefault();
      (event.shiftKey ? last : first).focus();
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Báo sai"
        onKeyDown={onKeyDown}
        className="w-full max-w-2xl max-h-[90vh] overflow-y-auto rounded-2xl bg-slate-900 border border-slate-800 p-5 space-y-4"
      >
        <div className="flex items-center gap-3">
          <h2 className="flex-1 text-lg font-bold text-white">Báo sai</h2>
          <button
            type="button"
            aria-label="Đóng hộp báo sai"
            onClick={onClose}
            className="flex h-9 w-9 flex-none items-center justify-center rounded-[10px] border border-[rgba(221,197,165,0.18)] bg-[#2A221E] text-lg leading-none text-slate-300"
          >
            ×
          </button>
        </div>

        <fieldset className="space-y-2">
          <legend className="text-sm font-semibold text-slate-200">Loại lỗi</legend>
          <div className="flex flex-wrap gap-2">
            {FEEDBACK_KIND_ORDER.map((key, i) => (
              <button
                key={key}
                ref={i === 0 ? firstChoice : undefined}
                type="button"
                aria-pressed={kind === key}
                onClick={() => setKind(key)}
                className={chip(kind === key)}
              >
                {FEEDBACK_KIND_LABELS[key]}
              </button>
            ))}
          </div>
        </fieldset>

        <div className="space-y-1">
          <label htmlFor="report-reason" className="text-sm font-semibold text-slate-200">
            Lý do (bắt buộc)
          </label>
          <textarea
            id="report-reason"
            value={reason}
            maxLength={FEEDBACK_REASON_MAX}
            rows={3}
            onChange={(e) => setReason(e.target.value)}
            className="w-full rounded-xl bg-slate-800 border border-slate-700 p-2 text-sm text-white"
          />
          <p className="text-xs text-slate-400">{`${reason.length}/${FEEDBACK_REASON_MAX} ký tự`}</p>
        </div>

        {showsScenes && (
          <div className="space-y-2">
            <p className="text-sm font-semibold text-slate-200">
              {needsScenes ? "Bấm chọn cảnh sai (ít nhất một cảnh)" : "Bấm chọn cảnh sai (nếu có)"}
            </p>
            <ol aria-label="Chọn cảnh sai" className="flex gap-2 overflow-x-auto pb-2">
              {scenes.map((scene) => {
                const on = picked.includes(scene.sceneId);
                return (
                  <li key={scene.sceneId} className="shrink-0 w-24 space-y-1">
                    <button
                      type="button"
                      aria-pressed={on}
                      aria-label={`Cảnh ${scene.number}`}
                      onClick={() => toggle(scene.sceneId)}
                      className={`block w-full aspect-[9/16] rounded-xl overflow-hidden border-2 ${on ? "border-orange-500" : "border-slate-700"} bg-slate-800`}
                    >
                      {scene.thumb ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img src={getMediaUrl(scene.thumb)} alt="" className="w-full h-full object-cover" />
                      ) : (
                        <span className="text-xs text-slate-500">Chưa có ảnh</span>
                      )}
                    </button>
                    <p className="text-xs text-slate-400 text-center">{`Cảnh ${scene.number}`}</p>
                  </li>
                );
              })}
            </ol>
            {!needsDish && <p className="text-xs text-slate-400">{REPORT_DEMOTE_TEXT}</p>}
          </div>
        )}

        {needsScenes && scenes.length === 0 && <p className="text-xs text-amber-300">{REPORT_NO_SCENES_TEXT}</p>}

        {kind === "wrong_dish" && menuState === "failed" && picked.length > 0 && <p className="text-xs text-amber-300">{REPORT_MENU_FAILED_TEXT}</p>}
        {kind === "wrong_dish" && picked.length > 0 && (
          <ul className="space-y-2">
            {scenes
              .filter((scene) => picked.includes(scene.sceneId))
              .map((scene) => (
                <li key={scene.sceneId} className="flex flex-wrap items-center gap-2 text-sm">
                  <label htmlFor={`right-${scene.sceneId}`} className="text-slate-200">{`Món đúng của cảnh ${scene.number}`}</label>
                  <select
                    id={`right-${scene.sceneId}`}
                    value={rightDish[scene.sceneId] ?? ""}
                    disabled={menuState !== "ready"}
                    onChange={(e) =>
                      setRightDish((prev) => ({
                        ...prev,
                        [scene.sceneId]: e.target.value,
                      }))
                    }
                    className="rounded-xl bg-slate-800 border border-slate-700 px-2 py-1 text-white"
                  >
                    <option value="">Chọn món…</option>
                    {menu.map((item) => (
                      <option key={item.id} value={item.canonical_name}>
                        {item.canonical_name}
                      </option>
                    ))}
                    <option value={UNKNOWN_DISH}>{UNKNOWN_DISH_LABEL}</option>
                  </select>
                  {scene.dishes.length > 0 && <span className="text-xs text-slate-400">{`Đang được coi là: ${scene.dishes.join(", ")}`}</span>}
                  {/* Nothing recognised and no right dish: the lesson would teach nothing about this scene. */}
                  {scene.dishes.length === 0 && (!rightDish[scene.sceneId] || rightDish[scene.sceneId] === UNKNOWN_DISH) && (
                    <span className="w-full text-xs text-amber-300">{REPORT_NO_DISH_TEXT(scene.number)}</span>
                  )}
                </li>
              ))}
          </ul>
        )}

        {missing.length > 0 && (
          <ul data-testid="report-missing" className="text-xs text-slate-400 list-disc pl-5 space-y-0.5">
            {missing.map((text) => (
              <li key={text}>{text}</li>
            ))}
          </ul>
        )}
        {error && <Notice message={error} />}
        {runningJob && (
          <div className="flex flex-wrap items-center gap-2">
            <p role="status" className="text-sm text-amber-200">
              {REPORT_REDO_RUNNING_TEXT}
            </p>
            <button
              type="button"
              onClick={() => onRedoQueued(detail.concept_id, runningJob)}
              className="px-4 py-2 rounded-xl bg-orange-600 text-white text-sm font-bold"
            >
              Xem bản đang làm lại
            </button>
          </div>
        )}

        {confirmDelete ? (
          <div className="space-y-2 p-3 rounded-xl bg-red-500/10 border border-red-500/30">
            <p className="text-sm text-red-200">Xoá hẳn kịch bản này? Không lấy lại được. Bài học vẫn được giữ.</p>
            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => void send("delete")}
                disabled={!ready}
                className="px-4 py-2 rounded-xl bg-red-600 text-white text-sm font-bold disabled:opacity-[0.48]"
              >
                Xoá kịch bản
              </button>
              <button
                ref={keepButton}
                type="button"
                onClick={() => setConfirmDelete(false)}
                className="px-4 py-2 rounded-xl bg-slate-800 text-white text-sm font-semibold"
              >
                Không xoá
              </button>
            </div>
          </div>
        ) : (
          <div className="flex flex-wrap justify-end gap-2">
            <button type="button" onClick={onClose} className="px-4 py-2 rounded-xl bg-slate-800 text-slate-400 text-sm font-medium">
              Huỷ
            </button>
            <button
              type="button"
              onClick={() => void send("none")}
              disabled={!ready}
              className="px-4 py-2 rounded-xl bg-slate-700 text-white text-sm font-semibold disabled:opacity-[0.48]"
            >
              Chỉ gửi
            </button>
            {deletable && (
              <button
                type="button"
                onClick={() => setConfirmDelete(true)}
                disabled={!ready}
                className="px-4 py-2 rounded-xl bg-red-700 text-white text-sm font-semibold disabled:opacity-[0.48]"
              >
                Gửi và xoá kịch bản
              </button>
            )}
            {redoable && (
              <button
                type="button"
                onClick={() => void send("redo")}
                disabled={!ready}
                className="px-4 py-2 rounded-xl bg-orange-600 text-white text-sm font-bold disabled:opacity-[0.48]"
              >
                Gửi và làm lại
              </button>
            )}
          </div>
        )}
        {!redoable && <p className="text-xs text-slate-400 border-t border-slate-800 pt-2.5">{REPORT_BAD_IDEA_TEXT}</p>}
        {!deletable && (
          <p className={`text-xs text-slate-400${redoable ? " border-t border-slate-800 pt-2.5" : ""}`}>
            {detail.render_status === "approved"
              ? "Kịch bản đã có video được duyệt nên không xoá được; vẫn báo sai được để hệ thống học."
              : "Video đang được dựng nên chưa xoá được kịch bản."}
          </p>
        )}
      </div>
    </div>
  );
}
