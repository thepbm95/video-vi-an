"use client";

import { useEffect, useState, type KeyboardEvent } from "react";
import { getMediaUrl } from "@/lib/api";
import {
  COMPARE_AFTER,
  COMPARE_AFTER_ARIA,
  COMPARE_AFTER_MISSING,
  COMPARE_BEFORE,
  COMPARE_BEFORE_ARIA,
  COMPARE_BEFORE_MISSING,
  COMPARE_LABEL,
  DIFF_CLOSE_LABEL,
  DIFF_FAILED_FALLBACK,
  DIFF_GROUPS,
  DIFF_LOADING_TEXT,
  DIFF_NO_REVISION_TEXT,
  DIFF_PREVIOUS_MISSING_TEXT,
  DIFF_RELATION_TEXT,
  DIFF_RETRY_LABEL,
  DIFF_TITLE,
  DIFF_UNCHANGED_TEXT,
  DIFF_UNSAFE_LINE,
  diffTotalText,
} from "./footerText";
import { getTimelineDiff, readableError, readableLine, type TimelineDiff } from "./reviseApi";

interface DiffPanelProps {
  timelineId: string;
  /** Địa chỉ video bản đang xem (`review_url`); null khi chưa có. Nơi ghép (EditWorkspace) truyền video của bản dựng gần nhất. */
  currentVideoUrl?: string | null;
  onClose: () => void;
}

type Load = { kind: "loading" } | { kind: "ready"; diff: TimelineDiff } | { kind: "error"; message: string };

// Màu viền / nền / chữ tách khỏi phần chung: hai lớp cùng thuộc tính (vd. bg-ed-sub và bg-[...]) thì lớp nào thắng do thứ tự CSS, không do thứ tự viết.
const BUTTON_BASE =
  "min-h-9 rounded-[10px] border px-3 text-[13px] font-medium transition hover:brightness-125 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent";
const BUTTON = `${BUTTON_BASE} border-ed-line2 bg-ed-sub text-ed-text`;
/** "So trước / sau" đang bật: nền xanh ngọc 14%, viền #4FB3A6, chữ sáng (Neon K1). */
const BUTTON_ON = `${BUTTON_BASE} border-ed-free bg-[rgba(79,179,166,0.14)] text-ed-text`;

/** Câu của máy chủ đã viết bằng tiếng Việt; vẫn qua lọc từ cấm và chữ kỹ thuật như mọi chữ hiện ra. */
const line = (message: string) => readableLine(message, DIFF_UNSAFE_LINE);

interface Group {
  title: string;
  items: { message: string; picture?: string | null }[];
}

function groupsOf(diff: TimelineDiff): Group[] {
  const groups: Group[] = [
    { title: DIFF_GROUPS.scenes, items: diff.scenes.map((c) => ({ message: c.message, picture: c.keyframe_url })) },
    { title: DIFF_GROUPS.texts, items: diff.texts.map((c) => ({ message: c.message })) },
    { title: DIFF_GROUPS.transitions, items: diff.transitions.map((c) => ({ message: c.message })) },
    { title: DIFF_GROUPS.effects, items: diff.effects.map((c) => ({ message: c.message })) },
    { title: DIFF_GROUPS.fields, items: diff.fields.map((c) => ({ message: c.message })) },
  ];
  return groups.filter((group) => group.items.length > 0);
}

function Side({ title, label, src, missing }: { title: string; label: string; src: string | null; missing: string }) {
  return (
    <div className="min-w-0">
      <p className="m-0 mb-1 text-xs font-semibold text-ed-accent">{title}</p>
      {src ? (
        <video aria-label={label} src={src} controls muted playsInline className="aspect-[9/16] max-h-[38vh] w-full rounded-[10px] bg-[#0F0C0A] object-contain" />
      ) : (
        <p className="m-0 flex aspect-[9/16] max-h-[38vh] w-full items-center justify-center rounded-[10px] bg-[#0F0C0A] px-3 text-center text-xs text-ed-faint">{missing}</p>
      )}
    </div>
  );
}

/**
 * Bảng "AI đã đổi gì" (task U9): câu tiếng Việt do máy chủ viết (`GET /timelines/{id}/diff`), theo nhóm cảnh / chữ /
 * chuyển cảnh / hiệu ứng, và nút "So trước / sau" đặt video bản trước (nếu có) cạnh video bản này.
 */
export default function DiffPanel({ timelineId, currentVideoUrl = null, onClose }: DiffPanelProps) {
  const [load, setLoad] = useState<Load>({ kind: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [compare, setCompare] = useState(false);

  useEffect(() => {
    let cancelled = false;
    setLoad({ kind: "loading" });
    getTimelineDiff(timelineId).then(
      (diff) => {
        if (!cancelled) setLoad({ kind: "ready", diff });
      },
      (err: unknown) => {
        if (!cancelled) setLoad({ kind: "error", message: readableError(err, DIFF_FAILED_FALLBACK) });
      }
    );
    return () => {
      cancelled = true;
    };
  }, [timelineId, attempt]);

  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key === "Escape") onClose();
  };

  let body: React.ReactNode;
  if (load.kind === "loading") {
    body = <p className="m-0 text-xs text-ed-muted">{DIFF_LOADING_TEXT}</p>;
  } else if (load.kind === "error") {
    body = (
      <div className="flex flex-col items-start gap-2">
        <p role="alert" className="m-0 text-xs text-ed-bad">
          {load.message}
        </p>
        <button type="button" onClick={() => setAttempt((value) => value + 1)} className={BUTTON}>
          {DIFF_RETRY_LABEL}
        </button>
      </div>
    );
  } else {
    const { diff } = load;
    const groups = groupsOf(diff);
    const beforeUrl = diff.previous_review_url || diff.previous_preview_url || null;
    body = (
      <div className="flex flex-col gap-2.5">
        {diff.relation === null || diff.relation === undefined ? (
          <p className="m-0 text-xs text-ed-muted">{DIFF_NO_REVISION_TEXT}</p>
        ) : (
          <>
            <p className="m-0 text-xs text-ed-accent">{DIFF_RELATION_TEXT[diff.relation]}</p>
            {diff.previous_missing ? <p className="m-0 text-xs text-ed-warn">{DIFF_PREVIOUS_MISSING_TEXT}</p> : null}
            {!diff.previous_missing && !diff.changed ? <p className="m-0 text-xs text-ed-muted">{DIFF_UNCHANGED_TEXT}</p> : null}
            {diff.changed ? <p className="m-0 text-[13px] font-semibold">{diffTotalText(diff.total_changes)}</p> : null}
            {groups.map((group) => (
              <section key={group.title}>
                <h3 className="m-0 mb-1 text-xs font-semibold text-ed-accent">{group.title}</h3>
                <ul className="m-0 flex list-none flex-col gap-1 p-0">
                  {group.items.map((item, index) => (
                    <li key={index} className="flex items-center gap-2 rounded-lg bg-ed-sub px-2.5 py-1.5 text-xs text-ed-text">
                      {item.picture ? (
                        // eslint-disable-next-line @next/next/no-img-element
                        <img src={getMediaUrl(item.picture)} alt="" className="h-16 w-9 flex-none rounded-md object-cover" />
                      ) : null}
                      <span className="min-w-0">{line(item.message)}</span>
                    </li>
                  ))}
                </ul>
              </section>
            ))}
            {!diff.previous_missing ? (
              <>
                <button type="button" aria-pressed={compare} onClick={() => setCompare((value) => !value)} className={`self-start ${compare ? BUTTON_ON : BUTTON}`}>
                  {COMPARE_LABEL}
                </button>
                {compare ? (
                  <div className="grid grid-cols-2 gap-2.5">
                    <Side title={COMPARE_BEFORE} label={COMPARE_BEFORE_ARIA} src={beforeUrl} missing={COMPARE_BEFORE_MISSING} />
                    <Side title={COMPARE_AFTER} label={COMPARE_AFTER_ARIA} src={currentVideoUrl} missing={COMPARE_AFTER_MISSING} />
                  </div>
                ) : null}
              </>
            ) : null}
          </>
        )}
      </div>
    );
  }

  return (
    <div
      role="dialog"
      aria-label={DIFF_TITLE}
      onKeyDown={onKeyDown}
      className="absolute bottom-full right-4 z-20 mb-2 max-h-[calc(100vh-120px)] w-[min(460px,calc(100vw-32px))] overflow-y-auto whitespace-normal rounded-[14px] border border-[rgba(221,197,165,0.35)] bg-ed-panel p-3.5 pb-4 text-ed-text shadow-[0_18px_50px_rgba(0,0,0,0.65)]"
    >
      <div className="mb-2 flex items-center gap-2">
        <h2 className="m-0 flex-1 text-sm font-semibold">{DIFF_TITLE}</h2>
        <button
          type="button"
          aria-label={DIFF_CLOSE_LABEL}
          onClick={onClose}
          className="h-9 w-9 flex-none rounded-[10px] border border-ed-line2 bg-ed-sub text-base leading-none text-ed-text transition hover:brightness-125 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent"
        >
          <span aria-hidden="true">×</span>
        </button>
      </div>
      {body}
    </div>
  );
}
