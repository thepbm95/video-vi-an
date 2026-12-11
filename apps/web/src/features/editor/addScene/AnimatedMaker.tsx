"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { SourceDetail } from "@/lib/api";
import { friendlyText } from "@/lib/labels";
import {
  createAnimatedScene,
  excludeAnimatedScene,
  getAnimatedJob,
  getAnimatedOptions,
  getAnimatedSource,
  restoreAnimatedScene,
  type AnimatedOptions,
  type AnimatedSceneIn,
  type AnimatedTemplateInfo,
} from "./addSceneApi";
import {
  ANIMATION_SECONDS,
  ANIM_POLL_MAX,
  ANIM_POLL_MS,
  animCandidateGroups,
  animDishesOf,
  animErrorText,
  animLockReason,
  animJobStep,
  animSourceStep,
  defaultAnimSeconds,
  firstAvailableTemplate,
  isAnimatedDisabled,
} from "./addSceneModel";
import {
  ANIM_CANDIDATES_FOR,
  ANIM_CANDIDATES_NOTE,
  ANIM_CANDIDATES_PICK_DISH,
  ANIM_DISABLED_TEXT,
  ANIM_DISH_LABEL,
  ANIM_DISH_NOT_PICKED,
  ANIM_DISH_PLACEHOLDER,
  ANIM_DRAWING,
  ANIM_FOOTER,
  ANIM_LENGTH_LABEL,
  ANIM_EXCLUDED_BADGE,
  ANIM_EXCLUDE_BUTTON,
  ANIM_EXCLUDE_FAILED,
  ANIM_FAILED,
  ANIM_IMPORTING,
  ANIM_INSERTING,
  ANIM_LENGTH_ARIA,
  ANIM_LOADING,
  ANIM_LOAD_FAILED,
  ANIM_NONE_AVAILABLE,
  ANIM_REASON_FALLBACK,
  ANIM_RESTORE_BUTTON,
  ANIM_SHOT_LABEL,
  ANIM_SOURCE_FAILED,
  ANIM_TEMPLATES_ARIA,
  ANIM_TEMPLATE_FALLBACK,
  ANIM_WAIT_ENDED,
  ANIM_WARNING_FALLBACK,
  FLOW_RETRY,
  animCandidateAlt,
  animCandidatesListAria,
  animSecondsLabel,
} from "./addSceneText";
import TemplateArt from "./TemplateArt";
import { BTN, BTN_PRIMARY, ERROR_LINE, FOCUS, INPUT, LABEL, NOTE_LINE } from "./addSceneStyles";

type Load = { status: "loading" } | { status: "error" } | { status: "ready"; options: AnimatedOptions };
type Phase = "idle" | "drawing" | "importing" | "finishing";

/** Hai nơi dùng: tab Hoạt hoạ của panel Thêm cảnh (chèn vào khe đang chọn) và bảng phân cảnh khi kho thiếu cảnh (kiểm kho lại). */
export interface AnimatedMakerProps {
  /** Ý tưởng có cảnh thiếu: máy chủ kiểm kho lại ý tưởng này sau khi clip được lập chỉ mục. Không có thì clip chỉ vào Kho. */
  conceptId?: string;
  /** Chữ trên nút tạo. */
  actionLabel: string;
  /** Câu hiện trong lúc `onMade` chạy (chèn cảnh, kiểm kho lại). */
  finishingText: string;
  /** Câu báo lỗi khi `onMade` ném lỗi mà không có câu riêng. */
  finishFailedText: string;
  /** Xếp mẫu thành 3 cột thay vì 2 (chỗ rộng, như bảng phân cảnh). */
  wide?: boolean;
  /** Các cảnh thiếu của ý tưởng: clip tạo ra được gắn thẳng vào MỘT cảnh trong danh sách (mặc định cảnh đầu); từ 2 cảnh trở lên hiện ô chọn. */
  shots?: ReadonlyArray<{ index: number; label: string }>;
  /** Cảnh "thiếu" của bảng phân cảnh mà clip được làm cho (nút trên chính cảnh đó): gửi board_shot_index, không có ô chọn cảnh. */
  boardShot?: number;
  /** Clip đã vào Kho, đã phân tích và có cảnh. Nơi gọi chèn cảnh hoặc kiểm kho lại; ném lỗi thì khối hiện câu lỗi. */
  onMade: (source: SourceDetail) => Promise<void> | void;
}

/** Lỗi đã có câu tiếng Việt sẵn để hiện. */
class JobFailed extends Error {}

const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));
const safe = (text: string | null | undefined, fallback: string): string => friendlyText(text, fallback).text;

/**
 * Chọn mẫu hoạt hoạ (id, nhãn, mẫu thiếu dữ liệu và lý do đều do MÁY CHỦ trả), độ dài, món (nếu mẫu cần), rồi tạo: job dựng ->
 * clip nguồn nhãn "Cảnh hoạt hoạ do máy dựng" -> chờ phân tích -> `onMade`. Máy chủ báo cờ tắt (`enabled=false` hoặc 409
 * `animated_disabled`) thì khối bị khoá với câu "Chưa bật cảnh hoạt hoạ". Miễn phí: không cần xác nhận lượt.
 */
export default function AnimatedMaker({ conceptId, actionLabel, finishingText, finishFailedText, wide = false, shots, boardShot, onMade }: AnimatedMakerProps) {
  const [load, setLoad] = useState<Load>({ status: "loading" });
  const [picked, setPicked] = useState<string | null>(null);
  const [seconds, setSeconds] = useState<number | null>(null);
  const [dish, setDish] = useState("");
  const [shotPick, setShotPick] = useState<number | null>(null);
  const [phase, setPhase] = useState<Phase>("idle");
  const [error, setError] = useState<string | null>(null);
  const [locked, setLocked] = useState(false);
  // "Bỏ cảnh này": lựa chọn vừa lưu mà danh sách mẫu chưa đọc lại, thẻ đang chờ máy chủ, và câu lỗi của lần bấm cuối.
  const [overrides, setOverrides] = useState<ReadonlyMap<string, boolean>>(() => new Map());
  const [pending, setPending] = useState<ReadonlySet<string>>(() => new Set());
  const [excludeError, setExcludeError] = useState<string | null>(null);
  const alive = useRef(true);
  const onMadeRef = useRef(onMade);

  useEffect(() => {
    onMadeRef.current = onMade;
  });

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const reload = useCallback(() => {
    setLoad({ status: "loading" });
    getAnimatedOptions().then(
      (options) => {
        if (alive.current) setLoad({ status: "ready", options });
      },
      () => {
        if (alive.current) setLoad({ status: "error" });
      }
    );
  }, []);

  useEffect(() => {
    reload();
  }, [reload]);

  /** Đọc lại mẫu sau khi bỏ/dùng lại một cảnh (mẫu có thể thành thiếu nguồn hoặc dựng được); không hiện "đang đọc", giữ món và mẫu đang chọn. */
  const refresh = useCallback(() => {
    getAnimatedOptions().then(
      (options) => {
        if (!alive.current) return;
        setLoad({ status: "ready", options });
        const server = new Map<string, boolean>();
        for (const template of options.templates) for (const item of template.candidates ?? []) server.set(item.scene_id, item.excluded);
        // Lựa chọn đã khớp với máy chủ thì bỏ; còn lệch (máy chủ trả bản cũ) thì giữ tới lần đọc lại sau.
        setOverrides((prev) => new Map([...prev].filter(([id, value]) => server.get(id) !== value)));
      },
      () => undefined
    );
  }, []);

  const changeExclusion = async (templateId: string, sceneId: string, exclude: boolean) => {
    if (pending.has(sceneId)) return;
    setExcludeError(null);
    setPending((prev) => new Set(prev).add(sceneId));
    try {
      await (exclude ? excludeAnimatedScene : restoreAnimatedScene)(templateId, sceneId);
      if (!alive.current) return;
      setOverrides((prev) => new Map(prev).set(sceneId, exclude));
      refresh();
    } catch (err) {
      if (alive.current) setExcludeError(animErrorText(err, ANIM_EXCLUDE_FAILED));
    } finally {
      if (alive.current) {
        setPending((prev) => {
          const next = new Set(prev);
          next.delete(sceneId);
          return next;
        });
      }
    }
  };

  const options = load.status === "ready" ? load.options : null;
  const templates = options?.templates ?? [];
  const lengths = options && options.seconds.length > 0 ? options.seconds : ANIMATION_SECONDS;
  const chosen: AnimatedTemplateInfo | null =
    (picked ? templates.find((item) => item.id === picked && item.available) : null) ?? (options ? firstAvailableTemplate(options) : null);
  const dishes = useMemo(() => animDishesOf(chosen), [chosen]);
  const needsDish = Boolean(chosen?.needs_dish);
  const dishOk = !needsDish || (dish !== "" && dishes.includes(dish));
  const length = seconds !== null && lengths.includes(seconds) ? seconds : defaultAnimSeconds(lengths);
  const busy = phase !== "idle";
  // Cảnh được làm cho: lựa chọn còn trong danh sách, không thì cảnh đầu (danh sách ngắn lại sau mỗi lần kiểm kho).
  const shotList = boardShot === undefined ? (shots ?? []) : [];
  const shotFor = shotList.find((item) => item.index === shotPick) ?? shotList[0] ?? null;
  const disabledAll = locked || (options !== null && !options.enabled);

  /** Đọc job rồi clip nguồn mỗi vài giây; `budget` là số lần đọc còn lại chung cho cả hai bước. */
  const make = async () => {
    if (!chosen || !dishOk || busy || disabledAll) return;
    const finish = onMadeRef.current;
    setError(null);
    setPhase("drawing");
    let budget = ANIM_POLL_MAX;
    try {
      const queued = await createAnimatedScene({
        template: chosen.id as AnimatedSceneIn["template"],
        seconds: length as 2 | 3 | 5,
        ...(needsDish ? { dish } : {}),
        ...(conceptId ? { concept_id: conceptId } : {}),
        ...(conceptId && boardShot !== undefined ? { board_shot_index: boardShot } : {}),
        ...(conceptId && shotFor ? { shot_index: shotFor.index } : {}),
      });
      let sourceId: string | null = null;
      let job = queued;
      while (alive.current) {
        const step = animJobStep(job);
        if (step.kind === "failed") throw new JobFailed(safe(job.last_error, ANIM_FAILED));
        if (step.kind === "done") {
          sourceId = step.sourceId;
          break;
        }
        if (budget-- <= 0) throw new JobFailed(ANIM_WAIT_ENDED);
        await wait(ANIM_POLL_MS);
        if (!alive.current) return;
        job = await getAnimatedJob(queued.id);
      }
      if (!alive.current || sourceId === null) return;
      setPhase("importing");
      let source = await getAnimatedSource(sourceId);
      for (;;) {
        const step = animSourceStep(source);
        if (step === "failed") throw new JobFailed(ANIM_SOURCE_FAILED);
        if (step === "ready") break;
        if (budget-- <= 0) throw new JobFailed(ANIM_WAIT_ENDED);
        await wait(ANIM_POLL_MS);
        if (!alive.current) return;
        source = await getAnimatedSource(sourceId);
      }
      if (!alive.current) return;
      setPhase("finishing");
      try {
        await finish(source);
      } catch (err) {
        throw new JobFailed(animErrorText(err, finishFailedText));
      }
    } catch (err) {
      if (!alive.current) return;
      if (isAnimatedDisabled(err)) setLocked(true);
      setError(err instanceof JobFailed ? err.message : animErrorText(err, ANIM_FAILED));
    } finally {
      if (alive.current) setPhase("idle");
    }
  };

  const pill = (on: boolean) =>
    `min-h-9 rounded-full border px-3 text-xs transition hover:brightness-125 disabled:cursor-not-allowed disabled:opacity-[0.48] ${FOCUS} ${
      on ? "border-ed-accent bg-ed-sel text-ed-text" : "border-ed-line2 bg-transparent text-ed-muted"
    }`;

  if (load.status === "loading") {
    return (
      <p role="status" className={NOTE_LINE}>
        {ANIM_LOADING}
      </p>
    );
  }
  if (load.status === "error") {
    return (
      <div className="flex flex-col items-start gap-2">
        <p role="alert" className={ERROR_LINE}>
          {ANIM_LOAD_FAILED}
        </p>
        <button type="button" onClick={reload} className={BTN}>
          {FLOW_RETRY}
        </button>
      </div>
    );
  }
  if (disabledAll) {
    return (
      <div role="status" data-testid="animated-locked" className="rounded-[10px] border border-ed-line bg-ed-sub px-3.5 py-3">
        <p className="m-0 text-[13px] font-medium text-ed-text">{ANIM_DISABLED_TEXT}</p>
      </div>
    );
  }

  const stageText = phase === "drawing" ? ANIM_DRAWING : phase === "importing" ? ANIM_IMPORTING : phase === "finishing" ? finishingText : null;

  return (
    <div className="flex flex-col gap-2.5">
      <div role="group" aria-label={ANIM_TEMPLATES_ARIA} className={`grid gap-1.5 ${wide ? "grid-cols-3" : "grid-cols-2"}`}>
        {templates.map((item) => {
          const on = chosen?.id === item.id;
          const reason = item.available ? null : animLockReason(safe(item.reason, ANIM_REASON_FALLBACK));
          return (
            <button
              key={item.id}
              type="button"
              aria-pressed={on}
              disabled={!item.available || busy}
              onClick={() => {
                setPicked(item.id);
                setDish("");
              }}
              className={`flex min-h-12 flex-col items-start gap-0.5 rounded-[10px] border px-2.5 py-2 text-left text-[13px] font-medium transition hover:brightness-125 disabled:cursor-not-allowed ${FOCUS} ${
                !item.available
                  ? "border-ed-line bg-ed-sub text-ed-faint"
                  : on
                    ? "border-[1.5px] border-ed-accent bg-ed-sel text-ed-text"
                    : "border-ed-line2 bg-ed-sub text-ed-text"
              }`}
            >
              {/* Khung minh hoạ của ô mẫu (nền #3A2823, cao 40px). */}
              <TemplateArt id={item.id} locked={!item.available} />
              <span>{safe(item.label, ANIM_TEMPLATE_FALLBACK)}</span>
              {reason ? <span className="text-xs font-normal text-ed-faint">{reason}</span> : null}
            </button>
          );
        })}
      </div>
      {chosen ? <p className={`${NOTE_LINE} mb-1.5 mt-2.5`}>{safe(chosen.note, "")}</p> : <p className={`${NOTE_LINE} mb-1.5 mt-2.5`}>{ANIM_NONE_AVAILABLE}</p>}
      {chosen?.warning ? (
        <p role="note" className="m-0 text-xs text-ed-warn">
          {safe(chosen.warning, ANIM_WARNING_FALLBACK)}
        </p>
      ) : null}
      {needsDish ? (
        <div>
          <label htmlFor="anim-dish" className={LABEL}>
            {ANIM_DISH_LABEL}
          </label>
          <select id="anim-dish" value={dish} disabled={busy} onChange={(event) => setDish(event.target.value)} className={INPUT}>
            <option value="">{ANIM_DISH_PLACEHOLDER}</option>
            {dishes.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
          </select>
        </div>
      ) : null}
      {chosen && needsDish && dish === "" && (chosen.candidates?.length ?? 0) > 0 ? <p className={NOTE_LINE}>{ANIM_CANDIDATES_PICK_DISH}</p> : null}
      {templates.map((item) => {
        const groups = animCandidateGroups(item, chosen?.id === item.id ? dish : "", overrides);
        if (groups.length === 0) return null;
        return (
          <section key={item.id} aria-label={ANIM_CANDIDATES_FOR(safe(item.label, ANIM_TEMPLATE_FALLBACK))} className="flex flex-col gap-2">
            <p className={NOTE_LINE}>{ANIM_CANDIDATES_NOTE}</p>
            {groups.map((group) => {
              const dishName = safe(group.dish, "");
              return (
                <div key={group.dish} className="flex flex-col gap-1">
                  <p className={`${LABEL} mb-0`}>{dishName}</p>
                  <ul aria-label={animCandidatesListAria(dishName)} className={`m-0 grid list-none gap-1.5 p-0 ${wide ? "grid-cols-4" : "grid-cols-3"}`}>
                    {group.items.map((candidate, position) => {
                      const waiting = pending.has(candidate.scene_id);
                      return (
                        <li
                          key={candidate.scene_id}
                          data-excluded={String(candidate.excluded)}
                          className="flex flex-col gap-1 rounded-[10px] border border-ed-line2 bg-ed-sub p-1"
                        >
                          <div className="relative">
                            {/* eslint-disable-next-line @next/next/no-img-element -- ảnh khung nhỏ của máy chủ, giống tab Kho */}
                            <img
                              src={candidate.thumbnail_url}
                              alt={animCandidateAlt(position + 1, dishName)}
                              loading="lazy"
                              className={`aspect-[9/16] w-full rounded-md bg-ed-bg object-cover transition ${candidate.excluded ? "opacity-40 grayscale" : ""}`}
                            />
                            {candidate.excluded ? (
                              <span className="absolute left-1 top-1 rounded bg-ed-bg/85 px-1.5 py-0.5 text-xs font-medium text-ed-muted">{ANIM_EXCLUDED_BADGE}</span>
                            ) : null}
                          </div>
                          <button
                            type="button"
                            disabled={waiting}
                            onClick={() => void changeExclusion(item.id, candidate.scene_id, !candidate.excluded)}
                            className={`${BTN} min-h-8 whitespace-nowrap px-2 text-xs`}
                          >
                            {candidate.excluded ? ANIM_RESTORE_BUTTON : ANIM_EXCLUDE_BUTTON}
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              );
            })}
          </section>
        );
      })}
      {excludeError ? (
        <p role="alert" className={ERROR_LINE}>
          {excludeError}
        </p>
      ) : null}
      {shotList.length > 1 ? (
        <div>
          <label htmlFor="anim-shot" className={LABEL}>
            {ANIM_SHOT_LABEL}
          </label>
          <select id="anim-shot" value={shotFor?.index ?? ""} disabled={busy} onChange={(event) => setShotPick(Number(event.target.value))} className={INPUT}>
            {shotList.map((item) => (
              <option key={item.index} value={item.index}>
                {item.label}
              </option>
            ))}
          </select>
        </div>
      ) : null}
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-xs font-medium text-ed-muted">{ANIM_LENGTH_LABEL}</span>
        <div role="group" aria-label={ANIM_LENGTH_ARIA} className="flex flex-wrap gap-1.5">
          {lengths.map((value) => (
            <button key={value} type="button" aria-pressed={value === length} disabled={busy} onClick={() => setSeconds(value)} className={pill(value === length)}>
              {animSecondsLabel(value)}
            </button>
          ))}
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" disabled={!chosen || !dishOk || busy} aria-busy={phase === "drawing"} onClick={() => void make()} className={`${BTN_PRIMARY} inline-flex items-center justify-center gap-2`}>
          {phase === "drawing" ? (
            <>
              <span aria-hidden="true" data-testid="anim-spinner" className="inline-block h-3.5 w-3.5 animate-spin rounded-full border-2 border-ed-accent/30 border-t-ed-accent" />
              {ANIM_DRAWING}
            </>
          ) : (
            actionLabel
          )}
        </button>
        {chosen && !dishOk && !busy ? <span className={NOTE_LINE}>{ANIM_DISH_NOT_PICKED}</span> : null}
      </div>
      {stageText && phase !== "drawing" ? (
        <p role="status" className={NOTE_LINE}>
          {stageText}
        </p>
      ) : null}
      {error ? (
        <p role="alert" className={ERROR_LINE}>
          {error}
        </p>
      ) : null}
      <p className={NOTE_LINE}>{ANIM_FOOTER}</p>
    </div>
  );
}
