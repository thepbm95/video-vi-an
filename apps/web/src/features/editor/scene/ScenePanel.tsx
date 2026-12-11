"use client";

import { formatSeconds } from "@/lib/labels";
import { REASON_LABELS, VERDICT_LABELS, type Verdict } from "../editorModel";
import HelpButton from "../HelpButton";
import { STATUS_LABELS, formatClock } from "../strip/stripText";
import type { TimelineEditor } from "../useTimelineEditor";
import {
  AI_NOTICE_SOURCE_TEXT,
  AI_NOTICE_SWAP_ARIA,
  AI_NOTICE_SWAP_LABEL,
  DROP_HINT,
  NEXT_SCENE_ARIA,
  NOTE_LABEL,
  NOTE_PLACEHOLDER,
  PREVIOUS_SCENE_ARIA,
  REASONS_ARIA,
  REASONS_LABEL,
  SCENE_EMPTY_TEXT,
  SCENE_HELP_ARIA,
  SCENE_HELP_TEXT,
  SOURCE_TEXT_REASON,
  SWAP_HINT,
  VERDICT_GROUP_ARIA,
  aiNoticeTitle,
  sceneTitle,
} from "./sceneText";
import { useArrowKeys } from "./useArrowKeys";

interface ScenePanelProps {
  editor: TimelineEditor;
  /** Clip gốc của cảnh đang chọn có sẵn chữ (`LineageScene.has_source_text` của máy chủ). */
  sourceText?: boolean;
}

const FOCUS = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent";

const CHOICES: { verdict: Exclude<Verdict, "chua">; dot: string; on: string }[] = [
  { verdict: "hop", dot: "bg-ed-ok", on: "border-ed-ok" },
  { verdict: "doi", dot: "bg-ed-warn", on: "border-ed-warn" },
  { verdict: "bo", dot: "bg-ed-bad", on: "border-ed-bad" },
];

/** Màu chữ tình trạng theo quyết định: Hợp #6BBF73, Cần đổi #E0A84F, Bỏ #D9774A, Chưa xem #DDC5A5. */
const STATUS_COLOR: Record<Verdict, string> = { hop: "text-ed-ok", doi: "text-ed-warn", bo: "text-ed-bad", chua: "text-ed-accent" };

/**
 * Panel cảnh (task U3): Cảnh hợp / Đổi cảnh / Bỏ cảnh, chip lý do, ô "Vì sao?", thẻ "AI lưu ý" khi clip gốc có chữ,
 * và phím ← → chuyển cảnh. Mọi trạng thái nằm ở `useTimelineEditor`; ở đây không giữ gì.
 */
export default function ScenePanel({ editor, sourceText = false }: ScenePanelProps) {
  const { actions, scenes, visible, selected, parts } = editor;
  const scene = scenes[selected];
  const at = visible.indexOf(selected);
  const hasPrevious = at > 0;
  const hasNext = at >= 0 && at < visible.length - 1;
  useArrowKeys(actions.previous, actions.next, scene !== undefined);

  if (!scene) {
    return (
      <section>
        <p className="m-0 text-xs text-ed-muted">{SCENE_EMPTY_TEXT}</p>
      </section>
    );
  }

  const section = parts.find((part) => part.part === scene.part)?.label ?? "";
  const metaBefore = [section, formatSeconds(scene.durationMs)].filter((piece) => piece !== "").join(" · ");
  const askReasons = scene.verdict === "doi" || scene.verdict === "bo";
  const squareButton = `h-9 w-9 flex-none rounded-[10px] border border-ed-line2 bg-ed-sub text-base text-ed-text enabled:hover:brightness-125 disabled:opacity-[0.48] ${FOCUS}`;

  return (
    <section className="flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="min-w-0 flex-1">
          <h2 className="m-0 text-base font-semibold">{sceneTitle(selected + 1, scenes.length)}</h2>
          <p data-testid="scene-meta" className="m-0 text-xs text-ed-muted">
            {metaBefore === "" ? "" : `${metaBefore} · `}
            <span data-testid="scene-status" className={`font-medium ${STATUS_COLOR[scene.verdict]}`}>
              {STATUS_LABELS[scene.verdict]}
            </span>
          </p>
        </div>
        <HelpButton label={SCENE_HELP_ARIA}>{SCENE_HELP_TEXT}</HelpButton>
        <button type="button" aria-label={PREVIOUS_SCENE_ARIA} disabled={!hasPrevious} onClick={actions.previous} className={squareButton}>
          ‹
        </button>
        <button type="button" aria-label={NEXT_SCENE_ARIA} disabled={!hasNext} onClick={actions.next} className={squareButton}>
          ›
        </button>
      </div>

      {sourceText ? (
        <div role="note" className="rounded-[10px] border border-ed-warn/45 bg-ed-warn/10 px-3 py-2.5">
          <p className="m-0 text-[13px]">
            <span className="font-semibold text-ed-warn">{aiNoticeTitle(formatClock(scene.timelineInMs))}</span>
            <br />
            {AI_NOTICE_SOURCE_TEXT}
          </p>
          {scene.verdict !== "doi" ? (
            <button
              type="button"
              aria-label={AI_NOTICE_SWAP_ARIA}
              onClick={() => actions.setVerdict(selected, "doi", [...new Set([...scene.reasonCodes, SOURCE_TEXT_REASON])])}
              className={`mt-2 min-h-9 rounded-[10px] border border-ed-primary bg-ed-primary px-3.5 text-[13px] font-semibold text-white hover:brightness-110 ${FOCUS}`}
            >
              {AI_NOTICE_SWAP_LABEL}
            </button>
          ) : null}
        </div>
      ) : null}

      <div role="group" aria-label={VERDICT_GROUP_ARIA} className="grid grid-cols-3 gap-2">
        {CHOICES.map((choice) => {
          const on = scene.verdict === choice.verdict;
          return (
            <button
              key={choice.verdict}
              type="button"
              aria-pressed={on}
              onClick={() => actions.setVerdict(selected, on ? "chua" : choice.verdict)}
              className={`inline-flex min-h-[46px] items-center justify-center gap-2 rounded-xl text-sm font-semibold ${FOCUS} ${
                on ? `border-[1.5px] bg-ed-sel text-ed-text ${choice.on}` : "border border-[rgba(221,197,165,0.16)] bg-ed-sub text-ed-muted"
              }`}
            >
              <span aria-hidden="true" className={`inline-block h-2 w-2 flex-none rounded-full ${choice.dot}`} />
              {VERDICT_LABELS[choice.verdict]}
            </button>
          );
        })}
      </div>

      <div>
        {askReasons ? (
          <>
            <p className="m-0 text-xs text-ed-muted">{REASONS_LABEL}</p>
            <div role="group" aria-label={REASONS_ARIA} className="mt-1 flex flex-wrap gap-1.5">
              {REASON_LABELS.map((reason) => {
                const on = scene.reasonCodes.includes(reason.code);
                return (
                  <button
                    key={reason.code}
                    type="button"
                    aria-pressed={on}
                    onClick={() => actions.toggleReason(selected, reason.code)}
                    className={`min-h-8 rounded-full px-2.5 text-xs font-medium ${FOCUS} ${
                      on ? "border border-ed-warn bg-ed-warn/15 text-ed-text" : "border border-ed-line2 bg-transparent text-ed-muted"
                    }`}
                  >
                    {reason.label}
                  </button>
                );
              })}
            </div>
          </>
        ) : null}
        <label htmlFor="scene-note" className={`block text-xs text-ed-muted ${askReasons ? "mb-1 mt-2.5" : "mb-1"}`}>
          {NOTE_LABEL}
        </label>
        <textarea
          id="scene-note"
          rows={2}
          value={scene.note}
          onChange={(event) => actions.setNote(selected, event.target.value)}
          placeholder={NOTE_PLACEHOLDER}
          className={`box-border min-h-[38px] w-full resize-y rounded-[10px] border border-ed-line2 bg-ed-sub px-2.5 py-2 text-[13px] text-ed-text placeholder:text-ed-faint ${FOCUS}`}
        />
        {scene.verdict === "doi" ? <p className={`mb-0 mt-2 text-xs ${STATUS_COLOR.doi}`}>{SWAP_HINT}</p> : null}
        {scene.verdict === "bo" ? <p className={`mb-0 mt-2 text-xs ${STATUS_COLOR.bo}`}>{DROP_HINT}</p> : null}
      </div>
    </section>
  );
}
