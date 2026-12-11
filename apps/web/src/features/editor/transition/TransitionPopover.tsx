"use client";

import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { getMediaUrl } from "@/lib/api";
import { transitionDescription, transitionLabel, TRANSITION_LABELS } from "@/lib/labels";
import type { FormatTransitions, TransitionOption } from "./transitionApi";
import { PREVIEW_CSS, PREVIEW_SECONDS, previewOf } from "./transitionPreview";
import { adviceFor, strongOf } from "./transitionRules";
import {
  APPLYING_LABEL,
  APPLY_LABEL,
  CANCEL_LABEL,
  CLOSE_ARIA,
  LOADING_TEXT,
  LOAD_FAILED_TEXT,
  NO_FORMAT_TEXT,
  OPTIONS_ARIA,
  PREVIEW_NOTE,
  REPLACES_HINT,
  RETRY_LABEL,
  LIGHT_GROUP_TITLE,
  currentLine,
  popoverTitle,
  strongCounter,
  strongGroupTitle,
  swapWarning,
} from "./transitionText";

export type OptionsStatus = "loading" | "ready" | "error" | "none";

interface TransitionPopoverProps {
  /** Chỉ số cảnh đứng trước chỗ chuyển (0 = từ cảnh 1 sang cảnh 2). */
  index: number;
  /** Chuyển cảnh hiện có của MỌI cảnh (đã tính phần sửa), để đếm mạnh. */
  transitions: readonly string[];
  status: OptionsStatus;
  data: FormatTransitions | null;
  pictureA: string | null;
  pictureB: string | null;
  busy: boolean;
  error: string | null;
  /** Vị trí ngang của hộp và mũi nhọn trong khung dải cảnh (px). */
  left: number;
  caret: number;
  onApply: (id: string) => void;
  onCancel: () => void;
  onRetry: () => void;
}

const FOCUS = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent";

const nameOf = (option: TransitionOption): string => (Object.hasOwn(TRANSITION_LABELS, option.id) ? transitionLabel(option.id) : option.label);

/** Hai khung hình nhỏ: cảnh sau chạy một hoạt ảnh CSS đè lên cảnh trước (xấp xỉ, xem transitionPreview.ts). */
function PreviewBox({ id, a, b }: { id: string; a: string | null; b: string | null }) {
  const spec = previewOf(id);
  const frame = (src: string | null, tone: string, animated: boolean) => {
    const style = animated ? { animation: `${spec.anim} ${PREVIEW_SECONDS}s ease-in-out infinite` } : undefined;
    const className = `absolute inset-0 h-full w-full ${animated ? spec.className ?? "" : ""}`;
    const attrs = animated ? { "data-animated": "" } : {};
    return src ? (
      // eslint-disable-next-line @next/next/no-img-element
      <img src={getMediaUrl(src)} alt="" className={`${className} object-cover`} style={style} {...attrs} />
    ) : (
      <span aria-hidden="true" className={`${className} ${tone}`} style={style} {...attrs} />
    );
  };
  const below = spec.over === "b" ? frame(a, "bg-ed-sub", false) : frame(b, "bg-ed-primary", false);
  const above = spec.over === "b" ? frame(b, "bg-ed-primary", true) : frame(a, "bg-ed-sub", true);
  return (
    <span data-preview="" className="relative block h-9 w-14 flex-none overflow-hidden rounded-md bg-ed-sel">
      {below}
      {above}
      {spec.overlay ? (
        <span aria-hidden="true" className={spec.overlay.className} style={{ animation: `${spec.overlay.anim} ${PREVIEW_SECONDS}s ease-in-out infinite` }} />
      ) : null}
    </span>
  );
}

/**
 * Popover chuyển cảnh (task U6, thiết kế v3 Main.dc.html dòng 382-401): danh sách kiểu chuyển cảnh của kiểu video này,
 * mỗi mục có xem trước bằng CSS, đếm chuyển cảnh mạnh "x/2", cảnh báo khi chọn mạnh sẽ thay một chuyển cảnh mạnh khác.
 * Không gọi mạng: danh sách và hành động đi vào qua props (TransitionLayer lo phần gọi API).
 */
export default function TransitionPopover({
  index,
  transitions,
  status,
  data,
  pictureA,
  pictureB,
  busy,
  error,
  left,
  caret,
  onApply,
  onCancel,
  onRetry,
}: TransitionPopoverProps) {
  const current = transitions[index] ?? "cut";
  const [draft, setDraft] = useState(current);
  const firstOption = useRef<HTMLButtonElement | null>(null);
  const options = useMemo(() => data?.transitions ?? [], [data]);
  const lightId = useId();
  const strongId = useId();

  useEffect(() => {
    firstOption.current?.focus();
  }, [status]);

  const strong = useMemo(() => strongOf(options), [options]);
  const max = data?.max_strong ?? 0;
  const advice = adviceFor({ transitions, index, draft, strong, max });
  const lowerId = options.some((option) => option.id === "dissolve") ? "dissolve" : "cut";
  const lowerName = transitionLabel(lowerId);
  const swap = advice.swap.map((at) => ({ scene: at + 1, name: transitionLabel(transitions[at] ?? "cut") }));

  // Hai nhóm có tiêu đề (nhẹ rồi mạnh); nhóm rỗng thì bỏ. Thứ tự trong nhóm giữ như server trả.
  const groups = [
    { id: lightId, title: LIGHT_GROUP_TITLE, items: options.filter((option) => !option.strong) },
    { id: strongId, title: strongGroupTitle(max), items: options.filter((option) => option.strong) },
  ].filter((group) => group.items.length > 0);
  const firstId = groups[0]?.items[0]?.id;

  const renderOption = (option: TransitionOption) => {
    const on = draft === option.id;
    const description = transitionDescription(option.id);
    return (
      <button
        key={option.id}
        ref={option.id === firstId ? firstOption : undefined}
        type="button"
        aria-pressed={on}
        disabled={busy}
        onClick={() => setDraft(option.id)}
        className={`flex min-h-[52px] items-center gap-2 rounded-[10px] border p-1.5 text-left disabled:opacity-[0.48] ${FOCUS} ${
          on ? "border-ed-accent bg-ed-sel" : "border-ed-line bg-ed-sub"
        }`}
      >
        <PreviewBox id={option.id} a={pictureA} b={pictureB} />
        <span className="min-w-0">
          <span className="block text-xs font-semibold text-ed-text">{nameOf(option)}</span>
          {description ? <span className="block text-xs leading-[1.35] text-ed-muted">{description}</span> : null}
        </span>
      </button>
    );
  };

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape") {
      event.stopPropagation();
      onCancel();
    } else if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      // Phím mũi tên ở đây không được đổi cảnh đang chọn ở màn phía sau.
      event.stopPropagation();
    }
  };

  const apply = () => {
    if (draft === current) onCancel();
    else onApply(draft);
  };

  return (
    <div
      role="dialog"
      aria-label={popoverTitle(index + 1)}
      onKeyDown={onKeyDown}
      className="absolute bottom-[calc(100%-4px)] z-30 w-[470px] max-w-[calc(100vw-16px)] rounded-[14px] border border-ed-accent/35 bg-ed-panel p-3.5 shadow-[0_18px_50px_rgba(0,0,0,0.6)]"
      style={{ left }}
    >
      <style>{PREVIEW_CSS}</style>
      <span
        aria-hidden="true"
        data-testid="popover-caret"
        className="absolute -bottom-[7px] h-3 w-3 rotate-45 border-b border-r border-ed-accent/35 bg-ed-panel"
        style={{ left: caret }}
      />
      <div className="flex items-start gap-2">
        <div className="flex-1">
          <div className="text-[15px] font-semibold">{popoverTitle(index + 1)}</div>
          <div className="text-xs text-ed-muted">{currentLine(transitionLabel(current))}</div>
        </div>
        <button
          type="button"
          aria-label={CLOSE_ARIA}
          onClick={onCancel}
          className={`h-9 w-9 flex-none rounded-[10px] border border-ed-line2 bg-ed-sub text-base text-ed-text hover:brightness-125 ${FOCUS}`}
        >
          ×
        </button>
      </div>

      {status === "loading" ? <p className="mx-0 mb-1 mt-3 text-xs text-ed-muted">{LOADING_TEXT}</p> : null}
      {status === "none" ? <p className="mx-0 mb-1 mt-3 text-xs text-ed-muted">{NO_FORMAT_TEXT}</p> : null}
      {status === "error" ? (
        <div className="mt-3 flex items-center gap-2">
          <p role="alert" className="m-0 flex-1 text-xs text-ed-warn">
            {LOAD_FAILED_TEXT}
          </p>
          <button type="button" onClick={onRetry} className={`min-h-9 rounded-[10px] border border-ed-line2 bg-ed-sub px-3 text-xs font-medium hover:brightness-125 ${FOCUS}`}>
            {RETRY_LABEL}
          </button>
        </div>
      ) : null}

      {status === "ready" ? (
        <>
          <div
            role="group"
            aria-label={OPTIONS_ARIA}
            className="ed-scroll mt-2.5 max-h-[360px] overflow-y-auto border-y border-[rgba(221,197,165,0.12)] py-2.5 pr-1 [scrollbar-gutter:stable]"
          >
            {groups.map((group, at) => (
              <section key={group.id} role="group" aria-labelledby={group.id} className={at > 0 ? "mt-3" : ""}>
                <h3 id={group.id} className="m-0 mb-1.5 text-xs font-semibold text-ed-accent">
                  {group.title}
                </h3>
                <div className="grid grid-cols-2 gap-1.5">{group.items.map(renderOption)}</div>
              </section>
            ))}
          </div>
          <p className="m-0 mt-1.5 text-xs text-ed-faint">{PREVIEW_NOTE}</p>
          <div className="mt-2.5 text-xs text-ed-accent">
            {strongCounter(advice.used, advice.max)}
            {advice.replacesAnother ? REPLACES_HINT : ""}
          </div>
          {swap.length > 0 ? (
            <div role="alert" className="text-xs text-ed-warn">
              {swapWarning(swap, lowerName)}
            </div>
          ) : null}
        </>
      ) : null}

      {error ? (
        <p role="alert" className="m-0 mt-2 text-xs text-ed-bad">
          {error}
        </p>
      ) : null}

      <div className="mt-2.5 flex justify-end gap-2">
        <button
          type="button"
          onClick={onCancel}
          disabled={busy}
          className={`min-h-9 rounded-[10px] border border-ed-line2 bg-ed-sub px-3.5 text-[13px] font-medium text-ed-text hover:brightness-125 disabled:opacity-[0.48] ${FOCUS}`}
        >
          {CANCEL_LABEL}
        </button>
        <button
          type="button"
          onClick={apply}
          disabled={busy || status !== "ready"}
          className={`min-h-9 rounded-[10px] border border-ed-primary bg-ed-primary px-3.5 text-[13px] font-semibold text-white hover:brightness-110 disabled:opacity-[0.48] disabled:text-ed-text ${FOCUS}`}
        >
          {busy ? APPLYING_LABEL : APPLY_LABEL}
        </button>
      </div>
    </div>
  );
}
