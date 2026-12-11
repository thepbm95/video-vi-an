"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import {
  acceptSuggestion3d,
  approveScriptFor3d,
  askSuggestions3d,
  getSuggestions3d,
  rejectSuggestion3d,
  type Suggestion3dOut,
  type Suggestions3dOut,
} from "@/lib/api";
import { findBannedWords } from "@/lib/labels";
import { staffError } from "@/features/create/v3/staffError";
import { BTN, FOCUS } from "@/features/create/storyboard/ui";
import HelpButton from "../HelpButton";
import { editorHref } from "../editorViews";
import {
  S3D_APPROVE,
  S3D_APPROVE_FAILED,
  S3D_APPROVE_NOTE,
  S3D_APPROVING,
  S3D_ASK,
  S3D_ASKING,
  S3D_ASK_FAILED,
  S3D_COPY_MADE,
  S3D_DECIDE_FAILED,
  S3D_EMPTY,
  S3D_FREE,
  S3D_HELP,
  S3D_HELP_ARIA,
  S3D_INTRO,
  S3D_KIND_OVERLAY,
  S3D_KIND_TRANSITION,
  S3D_LIST_ARIA,
  S3D_OPEN_COPY,
  S3D_SAME_VIDEO,
  S3D_SKIP,
  S3D_SKIPPED,
  S3D_OLD_BUILDS,
  S3D_REMOVE,
  S3D_TAKEN_OFF_COPY,
  S3D_USED_TICK,
  S3D_SKIP_NOTE,
  S3D_TAKEN_OFF,
  S3D_TITLE,
  S3D_USE,
  S3D_USED,
  s3dScene,
} from "./suggest3dText";

export interface Suggest3dBlockProps {
  /** Video đang xem (bản đã duyệt hoặc bản có kịch bản đã duyệt). */
  timelineId: string;
  /** Máy chủ ghi hiệu ứng lên chính video này (không tạo bản sao): nơi gọi tải lại video. */
  onChanged?: () => void;
  /** Video này đã được duyệt (huy hiệu đầu trang "Đã duyệt"): khi đó không hỏi lại "Kịch bản này ổn", cho xin gợi ý luôn. */
  renderApproved?: boolean;
  /** Các gợi ý đang có: bảng phân cảnh ẩn mục trùng (cùng cảnh, cùng hiệu ứng) với khối này (K3). */
  onItems?: (items: Suggestion3dOut[]) => void;
}

type Phase = { kind: "loading" } | { kind: "hidden" } | { kind: "ready"; data: Suggestions3dOut | null };

const SECTION = "rounded-[14px] border border-ed-line bg-ed-panel px-3.5 py-3";
const BTN_PRIMARY = `${BTN} min-h-8 border-ed-primary bg-ed-primary px-3 text-xs font-semibold text-white disabled:opacity-[0.48] disabled:text-ed-text ${FOCUS}`;
const BTN_QUIET = `${BTN} min-h-8 border-ed-line2 bg-transparent px-3 text-xs text-ed-text disabled:opacity-[0.48] ${FOCUS}`;

const statusOf = (err: unknown): number | undefined => (err as { status?: unknown } | null)?.status as number | undefined;
const isSuggestions = (value: unknown): value is Suggestions3dOut =>
  typeof value === "object" && value !== null && Array.isArray((value as { suggestions?: unknown }).suggestions);

/** Khối đang hiện danh sách gợi ý: đã hỏi và không phải đang chờ chủ duyệt kịch bản (K3 vòng 3). */
const listShown = (data: Suggestions3dOut | null, renderApproved: boolean): boolean =>
  data !== null && data.asked === true && !(!renderApproved && !data.mode && !data.script_approved && !data.storyboard_approved);

function Item({
  item,
  busy,
  onChoose,
}: {
  item: Suggestion3dOut;
  busy: boolean;
  onChoose: (item: Suggestion3dOut, accept: boolean) => void;
}) {
  const transition = item.kind === "transition_3d";
  // Lý do do AI viết (máy chủ đã lọc); lọc thêm một lớp phòng khi chữ lạ lọt qua.
  const reason = findBannedWords(item.reason).length === 0 ? item.reason : "";
  return (
    <li className="rounded-[10px] border border-ed-line bg-ed-sub p-2.5">
      <div className="flex items-center justify-between gap-2">
        <span className="rounded-full border border-ed-free/45 bg-ed-free/10 px-2 text-xs leading-5 text-ed-free">
          {transition ? S3D_KIND_TRANSITION : S3D_KIND_OVERLAY}
        </span>
        <span className="text-xs text-ed-muted">{s3dScene(item.clip_index + 1)}</span>
      </div>
      <p className="my-1.5 text-[13px] font-medium">{item.label}</p>
      {reason ? <p className="m-0 mb-1.5 text-xs text-ed-muted">{reason}</p> : null}
      <p className="m-0 mb-2 text-xs text-ed-free">{item.cost_label}</p>
      <div className="flex flex-wrap items-center gap-2">
        {item.status === "hop" ? (
          <>
            <span className="flex-1 text-xs text-ed-accent">
              <span aria-hidden="true" className="mr-1 font-bold text-ed-ok">
                {S3D_USED_TICK}
              </span>
              {S3D_USED}
            </span>
            <button type="button" disabled={busy} onClick={() => onChoose(item, false)} className={BTN_QUIET}>
              {S3D_REMOVE}
            </button>
          </>
        ) : item.status === "bo" ? (
          <>
            <span className="flex-1 text-xs text-ed-muted">{S3D_SKIPPED}</span>
            <button type="button" disabled={busy} onClick={() => onChoose(item, true)} className={BTN_PRIMARY}>
              {S3D_USE}
            </button>
          </>
        ) : (
          <>
            <span className="flex-1" />
            <button type="button" disabled={busy} onClick={() => onChoose(item, true)} className={BTN_PRIMARY}>
              {S3D_USE}
            </button>
            <button type="button" disabled={busy} onClick={() => onChoose(item, false)} className={BTN_QUIET}>
              {S3D_SKIP}
            </button>
          </>
        )}
      </div>
    </li>
  );
}

/**
 * Khối "Gợi ý hiệu ứng 3D" (task J3-web): "Xin gợi ý" hỏi AI (`POST /timelines/{id}/ai-suggestions`), tối đa 3 gợi ý với
 * Dùng / Bỏ qua. Dùng ghi hiệu ứng lên một BẢN MỚI (bản đã duyệt giữ nguyên) và hiện nút mở bản mới; nếu máy chủ ghi lên
 * chính video này thì báo cần dựng lại. Ẩn cả khối khi máy chủ từ chối hỏi (409: chưa duyệt hoặc 3D đang tắt).
 */
export default function Suggest3dBlock({ timelineId, onChanged, renderApproved = false, onItems }: Suggest3dBlockProps) {
  const [phase, setPhase] = useState<Phase>({ kind: "loading" });
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false);
  const [approving, setApproving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const busyRef = useRef(false);

  // Chỉ đẩy mục đang hiện trong khối (đã hỏi, không đang chờ chủ duyệt kịch bản, tối đa 3): bảng phân cảnh chỉ ẩn trùng với đúng những mục này.
  useEffect(() => {
    const data = phase.kind === "ready" ? phase.data : null;
    onItems?.(data !== null && listShown(data, renderApproved) ? data.suggestions.slice(0, 3) : []);
  }, [phase, renderApproved, onItems]);

  useEffect(() => {
    let cancelled = false;
    setPhase({ kind: "loading" });
    setError(null);
    setNote(null);
    Promise.resolve()
      .then(() => getSuggestions3d(timelineId))
      .then(
        (data) => {
          if (!cancelled) setPhase({ kind: "ready", data: isSuggestions(data) ? data : null });
        },
        (err: unknown) => {
          // 404: video không còn. Lỗi khác: vẫn cho bấm "Xin gợi ý" để máy chủ trả lời thật.
          if (!cancelled) setPhase(statusOf(err) === 404 ? { kind: "hidden" } : { kind: "ready", data: null });
        }
      );
    return () => {
      cancelled = true;
    };
  }, [timelineId]);

  // Bản sao chỉ có khi máy chủ ghi lên bản sao ("copy"); "in_place" là ghi lên chính video này.
  const copyOf = (data: Suggestions3dOut): string | null =>
    data.mode !== "in_place" && data.copy_timeline_id && data.copy_timeline_id !== timelineId ? data.copy_timeline_id : null;

  const ask = useCallback(async () => {
    if (busyRef.current) return;
    busyRef.current = true;
    setAsking(true);
    setError(null);
    try {
      const data = await askSuggestions3d(timelineId);
      setPhase({ kind: "ready", data: isSuggestions(data) ? data : null });
    } catch (err) {
      if (statusOf(err) === 409) setPhase({ kind: "hidden" });
      else setError(staffError(err, S3D_ASK_FAILED).text);
    } finally {
      busyRef.current = false;
      setAsking(false);
    }
  }, [timelineId]);

  // Chủ thấy kịch bản ổn: từ đây máy chủ cho hỏi gợi ý (làm một lần).
  const approveScript = async () => {
    if (busyRef.current) return;
    busyRef.current = true;
    setApproving(true);
    setError(null);
    try {
      const data = await approveScriptFor3d(timelineId);
      setPhase({ kind: "ready", data: isSuggestions(data) ? data : null });
    } catch (err) {
      setError(staffError(err, S3D_APPROVE_FAILED).text);
    } finally {
      busyRef.current = false;
      setApproving(false);
    }
  };

  const choose = async (item: Suggestion3dOut, accept: boolean) => {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(null);
    try {
      const data = accept ? await acceptSuggestion3d(timelineId, item.index) : await rejectSuggestion3d(timelineId, item.index);
      const valid = isSuggestions(data);
      if (valid) setPhase({ kind: "ready", data });
      const copy = valid ? copyOf(data) : null;
      const old = valid && data.invalidated_renders?.length > 0 ? ` ${S3D_OLD_BUILDS}` : "";
      if (accept) {
        setNote(copy ? S3D_COPY_MADE : S3D_SAME_VIDEO + old);
        if (!copy) onChanged?.();
      } else if (item.status === "hop" && valid && data.mode === "in_place") {
        setNote(S3D_TAKEN_OFF + old);
        onChanged?.();
      } else if (item.status === "hop") {
        setNote(S3D_TAKEN_OFF_COPY);
      } else {
        setNote(S3D_SKIP_NOTE);
      }
    } catch (err) {
      setNote(null);
      setError(staffError(err, S3D_DECIDE_FAILED).text);
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };

  if (phase.kind !== "ready") return null;
  const data = phase.data;
  const asked = data?.asked === true;
  // Máy chủ báo chưa có duyệt nào (mode rỗng): hỏi chủ một câu trước khi cho xin gợi ý.
  const needsScriptOk = !renderApproved && data !== null && !data.mode && !data.script_approved && !data.storyboard_approved;
  const items = data?.suggestions ?? [];
  const copyId = data ? copyOf(data) : null;

  return (
    <section className={SECTION} aria-label={S3D_TITLE}>
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="m-0 flex-1 text-sm font-semibold">{S3D_TITLE}</h2>
        <HelpButton label={S3D_HELP_ARIA}>{S3D_HELP}</HelpButton>
      </div>
      {needsScriptOk ? (
        <>
          <p className="mb-0 mt-2 text-xs text-ed-muted">{S3D_APPROVE_NOTE}</p>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <button type="button" disabled={approving} onClick={() => void approveScript()} className={BTN_PRIMARY}>
              {approving ? S3D_APPROVING : S3D_APPROVE}
            </button>
          </div>
        </>
      ) : !asked ? (
        <>
          <p className="mb-0 mt-2 text-xs text-ed-muted">{S3D_INTRO}</p>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <button type="button" disabled={asking} onClick={() => void ask()} className={BTN_PRIMARY}>
              {asking ? S3D_ASKING : S3D_ASK}
            </button>
            <span className="text-xs text-ed-free">{data?.cost_label ?? S3D_FREE}</span>
          </div>
        </>
      ) : items.length === 0 ? (
        <p className="mb-0 mt-2 text-xs text-ed-muted">{S3D_EMPTY}</p>
      ) : (
        <ul aria-label={S3D_LIST_ARIA} className="m-0 mt-2 flex list-none flex-col gap-2 p-0">
          {items.slice(0, 3).map((item) => (
            <Item key={item.index} item={item} busy={busy} onChoose={choose} />
          ))}
        </ul>
      )}
      {note && !(copyId && note === S3D_COPY_MADE) ? (
        <p role="status" className="mb-0 mt-2 text-xs text-ed-ok">
          {note}
        </p>
      ) : null}
      {copyId ? (
        <div className="mt-2 flex flex-col items-start gap-1.5">
          {/* Dòng giải thích luôn đi kèm nút (cả khi mở lại video, lúc "note" của phiên đã mất). */}
          <p role="status" className="m-0 text-xs text-ed-ok">
            {S3D_COPY_MADE}
          </p>
          <Link href={editorHref(copyId)} className={`${BTN_PRIMARY} no-underline`}>
            {S3D_OPEN_COPY}
          </Link>
        </div>
      ) : null}
      {error ? (
        <p role="alert" className="mb-0 mt-2 text-xs text-ed-bad">
          {error}
        </p>
      ) : null}
    </section>
  );
}
