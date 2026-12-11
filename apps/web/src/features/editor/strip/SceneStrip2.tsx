"use client";

import { useEffect, useRef, useState } from "react";
import { getMediaUrl } from "@/lib/api";
import { transitionLabel } from "@/lib/labels";
import type { EditorSceneView, Verdict } from "../editorModel";
import HelpButton from "../HelpButton";
import type { TimelineEditor } from "../useTimelineEditor";
import {
  ADD_SCENE_MARK,
  FLAG_MARK,
  STRIP_ARIA,
  STRIP_EMPTY_TEXT,
  STRIP_FILTER_EMPTY_TEXT,
  STRIP_HELP_ARIA,
  STRIP_HELP_TEXT,
  STRIP_LIST_ARIA,
  PARTS_ARIA,
  TRANSITION_CHANGED_LABEL,
  addSceneAria,
  approveRestLabel,
  formatClock,
  onlyNeedsLabel,
  partAria,
  partBadge,
  sceneAria,
  stripTitle,
  transitionAria,
} from "./stripText";

export interface SceneStrip2Props {
  editor: TimelineEditor;
  /** Ảnh đại diện từng cảnh, theo chỉ số cảnh; null khi cảnh chưa có ảnh. */
  pictures: readonly (string | null)[];
  /** Chế độ Đầy đủ: hiện hình thoi chuyển cảnh giữa các cảnh. */
  full: boolean;
  /** Có hành động thì mới có nút +; nhận chỉ số cảnh đứng trước chỗ thêm. */
  onAddScene?: (afterIndex: number) => void;
  /** Cảnh đang được thêm vào sau nó (nút + sáng lên). */
  insertAfter?: number | null;
  /** Có hành động thì hình thoi là nút; không có thì chỉ hiện tên. */
  onOpenTransition?: (index: number, anchor: HTMLElement) => void;
  openTransition?: number | null;
}

const FOCUS = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent";

/** Ô chọn tối: 16px, bo 4, nền #2A221E viền nhạt; chọn thì nền #DDC5A5 và dấu tích #161210 (dấu tích nằm trong globals.css, lớp ed-check). */
const CHECKBOX_CLASS = `ed-check m-0 h-4 w-4 flex-none cursor-pointer appearance-none rounded border border-[rgba(221,197,165,0.35)] bg-ed-sub checked:border-ed-accent checked:bg-ed-accent ${FOCUS}`;

const DOT_CLASS: Record<Verdict, string> = {
  hop: "bg-ed-ok",
  doi: "bg-ed-warn",
  bo: "bg-ed-bad",
  chua: "bg-ed-accent",
};

function Thumb({ src, flagged }: { src: string | null; flagged: boolean }) {
  // Ảnh đại diện chưa tải được: khung chờ #2A221E với biểu tượng khung hình mảnh, không để biểu tượng ảnh rách của trình duyệt (U-polish mục 26).
  const [failed, setFailed] = useState<string | null>(null);
  const broken = src !== null && failed === src;
  return (
    <span className={`relative block h-[85px] w-12 flex-none overflow-hidden rounded-md ${broken ? "bg-ed-sub" : "bg-ed-sel"}`}>
      {src && !broken ? (
        // eslint-disable-next-line @next/next/no-img-element
        <img src={getMediaUrl(src)} alt="" onError={() => setFailed(src)} className="absolute inset-0 h-full w-full object-cover" />
      ) : null}
      {broken ? (
        <svg aria-hidden="true" data-testid="thumb-placeholder" viewBox="0 0 24 24" className="absolute left-1/2 top-1/2 h-5 w-5 -translate-x-1/2 -translate-y-1/2" fill="none" stroke="#BFB3A6" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
          <rect x="4" y="3" width="16" height="18" rx="2.5" />
          <path d="M4 16l4.5-4.5 3.5 3.5 3-3 5 5" />
          <circle cx="9" cy="8.5" r="1.2" />
        </svg>
      ) : null}
      {flagged ? (
        <span
          aria-hidden="true"
          data-testid="flag-badge"
          className="absolute left-0.5 top-0.5 h-[15px] w-[15px] rounded-full bg-ed-bg/85 text-center text-xs font-bold leading-[15px] text-ed-warn"
        >
          {FLAG_MARK}
        </span>
      ) : null}
    </span>
  );
}

/**
 * Dải cảnh của màn biên tập (task U2): lọc theo phần, "chỉ hiện cảnh cần xem", "duyệt hết cảnh còn lại",
 * chấm tình trạng, hình thoi chuyển cảnh (chế độ Đầy đủ) và nút + thêm cảnh. Không giữ trạng thái duyệt:
 * mọi thứ đọc từ và ghi vào `useTimelineEditor`.
 */
export default function SceneStrip2({ editor, pictures, full, onAddScene, insertAfter = null, onOpenTransition, openTransition = null }: SceneStrip2Props) {
  const { state, scenes, parts, visible, actions } = editor;
  const selectedCard = useRef<HTMLButtonElement | null>(null);

  // Giữ thẻ đang chọn trong tầm nhìn khi chọn bằng phím ←/→ hoặc từ nơi khác.
  useEffect(() => {
    const node = selectedCard.current;
    if (node && typeof node.scrollIntoView === "function") node.scrollIntoView({ block: "nearest", inline: "nearest" });
  }, [state.selectedIndex]);

  if (scenes.length === 0) {
    return (
      <section aria-label={STRIP_ARIA} className="mx-4 mb-2 flex-none rounded-[14px] border border-ed-line bg-ed-panel px-3 py-3">
        <p className="m-0 text-xs text-ed-muted">{STRIP_EMPTY_TEXT}</p>
      </section>
    );
  }

  // "Tất cả" luôn là mục đầu và mang tổng; cùng một hàm đếm với huy hiệu từng phần.
  const needCount = parts[0]?.review ?? 0;
  const total = scenes.reduce((sum, scene) => sum + scene.durationMs, 0);
  const here = parts.find((part) => part.part === state.filterPart);
  const leftHere = here?.left ?? 0;
  const strongTransition = (code: string): boolean => state.rules !== null && !state.rules.softTransitions.includes(code);
  const partName = (part: number): string => parts.find((info) => info.part === part)?.label ?? "";
  const shown = new Set(visible);
  let lastPart: number | null = null;

  return (
    <section aria-label={STRIP_ARIA} className="mx-4 mb-2 flex-none rounded-[14px] border border-ed-line bg-ed-panel px-3 pb-1 pt-1.5">
      <div className="flex flex-wrap items-center gap-1.5 whitespace-nowrap">
        <span className="mr-1 text-[13px] font-semibold">{stripTitle(scenes.length, formatClock(total))}</span>
        <div role="group" aria-label={PARTS_ARIA} className="flex min-w-0 gap-1 overflow-x-auto">
          {parts.map((part) => {
            const on = part.part === state.filterPart;
            return (
              <button
                key={part.part ?? "all"}
                type="button"
                aria-pressed={on}
                aria-label={partAria(part.label, part.review)}
                onClick={() => actions.setPart(part.part)}
                className={`inline-flex min-h-8 flex-none items-center gap-1.5 rounded-full border px-2.5 text-xs font-medium ${FOCUS} ${
                  on ? "border-ed-accent bg-ed-sel text-ed-text" : "border-ed-line2 bg-transparent text-ed-muted"
                }`}
              >
                {part.label}
                {part.review > 0 || part.done ? (
                  <span className={`text-xs ${part.review > 0 ? "text-ed-warn" : "text-ed-ok"}`}>{partBadge(part.review, part.done)}</span>
                ) : null}
              </button>
            );
          })}
        </div>
        <span className="flex-1" />
        <label className="inline-flex min-h-8 cursor-pointer items-center gap-1.5 text-xs">
          <input
            type="checkbox"
            checked={state.onlyNeedsReview}
            onChange={(event) => actions.setOnlyNeedsReview(event.target.checked)}
            className={CHECKBOX_CLASS}
          />
          {onlyNeedsLabel(needCount)}
        </label>
        {leftHere > 0 ? (
          <button
            type="button"
            onClick={actions.approveRemaining}
            className={`min-h-8 rounded-[9px] border border-ed-line2 bg-ed-sub px-2.5 text-xs font-medium text-ed-text hover:brightness-125 ${FOCUS}`}
          >
            {approveRestLabel(leftHere, state.filterPart !== null)}
          </button>
        ) : null}
        <HelpButton label={STRIP_HELP_ARIA}>{STRIP_HELP_TEXT}</HelpButton>
      </div>

      {visible.length === 0 ? (
        <p className="m-0 flex h-[118px] items-center text-xs text-ed-muted">{STRIP_FILTER_EMPTY_TEXT}</p>
      ) : (
        <ul aria-label={STRIP_LIST_ARIA} className="m-0 flex h-[118px] list-none items-center gap-1 overflow-x-auto overflow-y-hidden p-0 pb-1 pt-0.5">
          {visible.map((index) => {
            const scene: EditorSceneView = scenes[index];
            const on = index === state.selectedIndex;
            const isLast = index === scenes.length - 1;
            const hasDiamond = full && !isLast && shown.has(index + 1);
            const divider = state.filterPart === null && scene.part !== lastPart;
            const firstDivider = lastPart === null;
            lastPart = scene.part;
            const diamondName = transitionLabel(scene.transitionOut);
            const strong = strongTransition(scene.transitionOut);
            const diamondMark = (
              <>
                <span
                  aria-hidden="true"
                  className={`inline-block h-2.5 w-2.5 rotate-45 rounded-sm ${strong ? "bg-ed-accent" : "border-[1.5px] border-ed-faint"}`}
                />
                <span className="block w-full text-center">{diamondName}</span>
                {scene.transitionChanged ? <span className="block w-full text-center text-ed-free">{TRANSITION_CHANGED_LABEL}</span> : null}
              </>
            );
            return (
              <li key={index} className="flex flex-none items-center gap-1">
                {divider ? (
                  // Vỏ ngoài giữ vạch và căn giữa; chỉ chữ bên trong mới xoay, để vạch không bị lật sang phải.
                  <span
                    data-testid="part-divider"
                    className={`flex flex-none items-center justify-center self-stretch pl-2.5 pr-1.5 ${
                      firstDivider ? "" : "ml-1 border-l border-[rgba(221,197,165,0.25)]"
                    }`}
                  >
                    <span className="text-xs font-semibold text-ed-accent [transform:rotate(180deg)] [writing-mode:vertical-rl]">
                      {partName(scene.part)}
                    </span>
                  </span>
                ) : null}
                <button
                  ref={on ? selectedCard : undefined}
                  type="button"
                  aria-label={sceneAria(index + 1, scene.verdict, scene.flagged)}
                  aria-pressed={on}
                  onClick={() => actions.select(index)}
                  className={`flex-none rounded-[9px] border-2 p-[3px] text-left text-ed-text ${FOCUS} ${
                    on ? "border-ed-accent bg-ed-sel" : "border-transparent bg-ed-sub"
                  }`}
                >
                  <Thumb src={pictures[index] ?? null} flagged={scene.flagged} />
                  <span className="mt-0.5 flex items-center gap-[3px] whitespace-nowrap text-xs">
                    <span aria-hidden="true" data-dot={scene.verdict} className={`inline-block h-2 w-2 flex-none rounded-full ${DOT_CLASS[scene.verdict]}`} />
                    {index + 1}
                  </span>
                </button>
                <div className={`flex flex-none flex-col items-center gap-0.5 ${hasDiamond ? "w-[72px]" : "w-[38px]"}`}>
                  {hasDiamond ? (
                    onOpenTransition ? (
                      <button
                        type="button"
                        data-testid="transition-diamond"
                        data-strong={strong}
                        aria-label={transitionAria(index + 1, index + 2, diamondName)}
                        aria-expanded={openTransition === index}
                        onClick={(event) => onOpenTransition(index, event.currentTarget)}
                        aria-haspopup="dialog"
                        className={`flex min-h-9 w-[72px] flex-col items-center gap-0.5 border-0 bg-transparent px-0 py-0.5 text-center text-xs font-medium leading-[1.15] ${FOCUS} ${
                          strong ? "text-ed-accent" : "text-ed-muted"
                        }`}
                      >
                        {diamondMark}
                      </button>
                    ) : (
                      <span
                        data-testid="transition-diamond"
                        data-strong={strong}
                        className={`flex min-h-9 w-[72px] flex-col items-center gap-0.5 py-0.5 text-center text-xs font-medium leading-[1.15] ${strong ? "text-ed-accent" : "text-ed-muted"}`}
                      >
                        {diamondMark}
                      </span>
                    )
                  ) : null}
                  {onAddScene ? (
                    <button
                      type="button"
                      aria-label={addSceneAria(index + 1, isLast)}
                      onClick={() => onAddScene(index)}
                      className={`h-9 w-9 flex-none rounded-full text-[17px] leading-none ${FOCUS} ${
                        insertAfter === index ? "border-0 bg-ed-accent text-ed-bg" : "border border-dashed border-ed-line2 bg-transparent text-ed-muted"
                      }`}
                    >
                      {ADD_SCENE_MARK}
                    </button>
                  ) : null}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
