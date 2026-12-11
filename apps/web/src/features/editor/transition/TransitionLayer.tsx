"use client";

import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { findBannedWords, friendlyError, transitionLabel } from "@/lib/labels";
import { detailTransitions } from "../editorModel";
import type { EditorTimelineDetail } from "../editorFixtures.types";
import type { TimelineEditor } from "../useTimelineEditor";
import TransitionPopover, { type OptionsStatus } from "./TransitionPopover";
import { getFormatTransitions, setTransitions, type EventRef, type FormatTransitions, type SetTransitionOp, type TransitionOp } from "./transitionApi";
import {
  APPLY_FAILED_TEXT,
  NOTICE_ARIA,
  NOTICE_DISMISS_ARIA,
  UNDOING_LABEL,
  UNDONE_NOTICE,
  UNDO_FAILED_TEXT,
  UNDO_LABEL,
  changedNotice,
} from "./transitionText";

/** Chuyển cảnh vừa đổi (kèm cái server hạ theo) để hoàn tác được. */
interface Change {
  kind: "changed" | "undone";
  index: number;
  from: string;
  to: string;
  softened: { index: number; from: string }[];
  messages: string[];
  /** Mã sự kiện của lần đổi này (E1-ids): có thì hoàn tác bằng `revert_event`; không có thì đặt lại giá trị cũ. */
  eventId: string | null;
}

/** Sự kiện chuyển cảnh do thao tác đầu của yêu cầu (op_index 0; thao tác duy nhất ở đây) sinh ra. */
function transitionEventId(events: readonly EventRef[] | undefined): string | null {
  const own = (events ?? []).filter((event) => event.kind === "transition_change");
  return (own.find((event) => (event.op_index ?? 0) === 0) ?? null)?.id ?? null;
}

export interface TransitionBind {
  onOpenTransition: (index: number, anchor: HTMLElement) => void;
  openTransition: number | null;
}

interface TransitionLayerProps {
  timelineId: string;
  /** Kiểu video của kịch bản (`TimelineDetail.format`); null thì không có danh sách để chọn. */
  format: string | null;
  editor: TimelineEditor;
  /** Ảnh đại diện từng cảnh (cho xem trước). */
  pictures: readonly (string | null)[];
  children: (bind: TransitionBind) => ReactNode;
}

const FOCUS = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent";

/** Chỉ giữ câu server đã viết bằng tiếng Việt dễ đọc: câu có chữ kỹ thuật thì bỏ (qua lọc từ cấm). */
const readable = (messages: readonly string[]): string[] => messages.filter((message) => message.trim() !== "" && findBannedWords(message).length === 0);

/**
 * Bọc dải cảnh: mở popover chuyển cảnh khi bấm hình thoi, áp qua `PATCH /timelines/{id}/edit` (set_transition), nhận bản
 * server đã chuẩn hoá, báo điều server tự sửa và cho HOÀN TÁC lần đổi gần nhất: bằng `revert_event` với mã sự kiện máy chủ
 * trả (E1-ids; máy chủ tự trả cả chuyển cảnh bị hạ theo); máy chủ cũ không trả mã thì đặt lại giá trị cũ bằng `set_transition`.
 */
export default function TransitionLayer({ timelineId, format, editor, pictures, children }: TransitionLayerProps) {
  const { scenes, actions } = editor;
  const wrap = useRef<HTMLDivElement | null>(null);
  const anchor = useRef<HTMLElement | null>(null);
  const alive = useRef(true);
  const cache = useRef(new Map<string, FormatTransitions>());
  const [open, setOpen] = useState<{ index: number; x: number; width: number } | null>(null);
  const [options, setOptions] = useState<{ status: OptionsStatus; data: FormatTransitions | null }>({ status: "loading", data: null });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [change, setChange] = useState<Change | null>(null);
  const [undoing, setUndoing] = useState(false);
  const [undoError, setUndoError] = useState<string | null>(null);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const loadOptions = useCallback(() => {
    if (!format) {
      setOptions({ status: "none", data: null });
      return;
    }
    const hit = cache.current.get(format);
    if (hit) {
      setOptions({ status: "ready", data: hit });
      return;
    }
    setOptions({ status: "loading", data: null });
    getFormatTransitions(format).then(
      (data) => {
        cache.current.set(format, data);
        if (alive.current) setOptions({ status: "ready", data });
      },
      () => {
        if (alive.current) setOptions({ status: "error", data: null });
      }
    );
  }, [format]);

  const close = useCallback(() => {
    setOpen(null);
    setError(null);
    const node = anchor.current;
    if (node?.isConnected) node.focus();
  }, []);

  const onOpenTransition = (index: number, node: HTMLElement) => {
    if (open?.index === index) {
      close();
      return;
    }
    anchor.current = node;
    const box = wrap.current?.getBoundingClientRect();
    const hit = node.getBoundingClientRect();
    setOpen({ index, x: box ? hit.left + hit.width / 2 - box.left : 0, width: box?.width ?? 0 });
    setError(null);
    if (options.status !== "ready") loadOptions();
  };

  const apply = async (id: string) => {
    if (!open || busy) return;
    const { index } = open;
    const before = scenes.map((scene) => scene.transitionOut);
    setBusy(true);
    setError(null);
    try {
      const out = await setTransitions(timelineId, [{ op: "set_transition", clip_index: index, transition: id }]);
      if (!alive.current) return;
      const detail = out.timeline as EditorTimelineDetail;
      const after = detailTransitions(detail);
      // Cảnh khác bị server hạ (đủ giới hạn chuyển cảnh mạnh): nhớ để báo và để hoàn tác trả lại.
      const softened = after.flatMap((transition, at) => (at !== index && at < before.length - 1 && transition !== before[at] ? [{ index: at, from: before[at] }] : []));
      actions.transitionsApplied(detail);
      setChange({ kind: "changed", index, from: before[index], to: after[index] ?? id, softened, messages: readable(out.fixes.map((fix) => fix.message)), eventId: transitionEventId(out.event_ids) });
      setUndoError(null);
      close();
    } catch (err) {
      if (alive.current) setError(friendlyError(err, APPLY_FAILED_TEXT).text);
    } finally {
      if (alive.current) setBusy(false);
    }
  };

  const undo = async () => {
    if (!change || change.kind !== "changed" || undoing) return;
    // Có mã sự kiện: một thao tác `revert_event` (máy chủ trả lại cả cái bị hạ). Không có: trả cái người dùng đổi trước, rồi mới
    // trả các cái bị hạ: cuối cùng luật mới thấy lại đúng số mạnh ban đầu.
    const ops: TransitionOp[] = change.eventId
      ? [{ op: "revert_event", event_id: change.eventId }]
      : [
          { op: "set_transition", clip_index: change.index, transition: change.from },
          ...change.softened.map((item): SetTransitionOp => ({ op: "set_transition", clip_index: item.index, transition: item.from })),
        ];
    setUndoing(true);
    setUndoError(null);
    try {
      const out = await setTransitions(timelineId, ops);
      if (!alive.current) return;
      actions.transitionsApplied(out.timeline as EditorTimelineDetail);
      setChange({ ...change, kind: "undone", messages: readable(out.fixes.map((fix) => fix.message)) });
    } catch (err) {
      if (alive.current) setUndoError(friendlyError(err, UNDO_FAILED_TEXT).text);
    } finally {
      if (alive.current) setUndoing(false);
    }
  };

  const left = open ? Math.max(8, Math.min(open.width - 478, open.x - 235)) : 0;

  return (
    <div ref={wrap} className="relative flex-none">
      {open ? (
        <TransitionPopover
          index={open.index}
          transitions={scenes.map((scene) => scene.transitionOut)}
          status={options.status}
          data={options.data}
          pictureA={pictures[open.index] ?? null}
          pictureB={pictures[open.index + 1] ?? null}
          busy={busy}
          error={error}
          left={left}
          caret={Math.max(14, Math.min(450, open.x - left - 6))}
          onApply={apply}
          onCancel={close}
          onRetry={loadOptions}
        />
      ) : null}
      {change ? (
        <div
          role="status"
          aria-label={NOTICE_ARIA}
          className={`mx-4 mb-2 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-[10px] border border-[rgba(221,197,165,0.28)] border-l-[3px] bg-ed-accent/[0.08] px-3 py-1.5 text-xs text-ed-accent ${
            change.kind === "changed" && (change.softened.length > 0 || change.messages.length > 0) ? "border-l-ed-warn" : "border-l-ed-free"
          }`}
        >
          <span className="min-w-0 flex-1">
            {change.kind === "changed" ? changedNotice(change.index + 1, transitionLabel(change.from), transitionLabel(change.to)) : UNDONE_NOTICE}
            {change.messages.map((message) => (
              <span key={message} className="ml-2 text-ed-warn">
                {message}
              </span>
            ))}
            {undoError ? <span className="ml-2 text-ed-bad">{undoError}</span> : null}
          </span>
          {change.kind === "changed" ? (
            <button
              type="button"
              disabled={undoing}
              onClick={undo}
              className={`min-h-9 rounded-[10px] border border-ed-line2 bg-ed-sub px-3 text-xs font-semibold text-ed-text hover:brightness-125 disabled:opacity-[0.48] ${FOCUS}`}
            >
              {undoing ? UNDOING_LABEL : UNDO_LABEL}
            </button>
          ) : null}
          <button
            type="button"
            aria-label={NOTICE_DISMISS_ARIA}
            onClick={() => setChange(null)}
            className={`h-9 w-9 rounded-[10px] border border-ed-line2 bg-transparent text-sm text-ed-muted hover:brightness-125 ${FOCUS}`}
          >
            ×
          </button>
        </div>
      ) : null}
      {children({ onOpenTransition, openTransition: open?.index ?? null })}
    </div>
  );
}
