"use client";

/**
 * Màn "Lời & chữ" đã nối máy chủ (task U13): `TextTab` giữ bản chữ đang sửa; ở đây so với bản máy chủ đang giữ và có nút
 * "Lưu chữ đã sửa" (`saveOverlays`: PATCH /overlays + /edit). Lưu xong, tab dựng lại từ bản máy chủ vừa trả để mọi thứ khớp.
 * Chữ mở đầu, chú thích, lời đọc vẫn lưu bằng nút riêng của tab chữ (đường `/text`).
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { ScriptSaveState } from "@/features/create/ScriptTextEditor";
import type { TimelineDetail } from "@/lib/api";
import { friendlyError, findBannedWords } from "@/lib/labels";
import type { EditorTextOverlay, TextOption } from "../editorFixtures.types";
import { MissingUpdatedAt, getFormatAnimations, saveOverlays } from "./overlayApi";
import { describeOverlayWarning } from "./overlayWarnings";
import { hasOverlayWork, planOverlaySave } from "./overlaySync";
import EndCardSection from "./EndCardSection";
import TextTab, { type TextTabProps } from "./TextTab";
import { readEditorOverlays } from "./textModel";
import { revealsFromAnimations, textOptions } from "./textOptions";

export const TEXT_SAVE_ARIA = "Lưu chữ lên video";
export const TEXT_DIRTY = "Có chữ đã sửa, chưa lưu lên video.";
export const TEXT_BLANK = "Chữ để trống thì chưa lưu được: nhập chữ hoặc xoá dòng đó.";
export const TEXT_SAVE_LABEL = "Lưu chữ đã sửa";
export const TEXT_SAVING = "Đang lưu…";
export const TEXT_SAVED = "Đã lưu chữ lên video.";
export const TEXT_SAVE_FAILED = "Chưa lưu được chữ. Thử lại.";
export const TEXT_STALE = "Chưa lưu được vì video đã đổi ở nơi khác. Hãy tải lại trang rồi sửa lại.";

export interface TextViewProps extends Pick<TextTabProps, "currentMs" | "playing" | "sceneRange" | "onSeek" | "imageUrl" | "locked"> {
  /** Bản video máy chủ đang giữ (đổi khi lưu xong hoặc khi chữ mở đầu / chú thích được lưu). */
  detail: TimelineDetail;
  /** Có bản máy chủ mới hơn: nơi ghép giữ làm bản hiện tại. */
  onDetail: (detail: TimelineDetail) => void;
}

const readable = (messages: readonly string[]): string[] =>
  messages.filter((message) => message.trim() !== "" && findBannedWords(message).length === 0);

export default function TextView({ detail, onDetail, locked = false, ...tab }: TextViewProps) {
  const [local, setLocal] = useState<EditorTextOverlay[]>(() => readEditorOverlays(detail));
  // Đổi khi lưu xong: dựng lại tab chữ từ bản máy chủ vừa trả.
  const [round, setRound] = useState(0);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<{ warnings: string[] } | null>(null);
  // Ô chú thích / lời đọc không có nút lưu riêng: trạng thái của nó báo về đây, nút "Lưu chữ đã sửa" lưu chung.
  const script = useRef<ScriptSaveState | null>(null);
  const [scriptFlags, setScriptFlags] = useState({ dirty: false, blank: false });
  const onScript = useCallback((state: ScriptSaveState) => {
    script.current = state;
    setScriptFlags((prev) => (prev.dirty === state.dirty && prev.blank === state.blank ? prev : { dirty: state.dirty, blank: state.blank }));
  }, []);

  // "Chữ hiện ra": danh sách theo kiểu video của kịch bản, đọc từ máy chủ; chưa đọc được thì ô này ẩn (không đoán).
  const [reveals, setReveals] = useState<TextOption[]>([]);
  const none = (list: TextOption[]) => (list.length === 0 ? list : []); // không có danh sách: giữ nguyên thì không dựng lại
  const format = detail.format ?? null;
  useEffect(() => {
    if (!format) {
      setReveals(none);
      return;
    }
    let cancelled = false;
    Promise.resolve()
      .then(() => getFormatAnimations(format))
      .then(
        (out) => {
          if (!cancelled) setReveals(revealsFromAnimations(out?.animations));
        },
        () => {
          if (!cancelled) setReveals(none);
        }
      );
    return () => {
      cancelled = true;
    };
  }, [format]);
  const options = useMemo(() => textOptions(reveals), [reveals]);
  const plan = useMemo(() => planOverlaySave(readEditorOverlays(detail), local), [detail, local]);
  const overlayDirty = hasOverlayWork(plan);
  const dirty = overlayDirty || scriptFlags.dirty;
  const blank = plan.blank || scriptFlags.blank;

  const save = async () => {
    if (saving || !dirty || blank || locked) return;
    setSaving(true);
    setError(null);
    setSaved(null);
    try {
      // Chú thích / lời đọc lưu trước (đường /text); bản máy chủ nó trả là gốc cho lần lưu chữ trên khung ngay sau đó.
      let base: TimelineDetail = detail;
      if (scriptFlags.dirty && script.current) {
        const next = await script.current.save();
        if (next === null) return; // ô chú thích đã tự báo lỗi của nó
        base = next;
        onDetail(next);
      }
      if (overlayDirty) {
        const out = await saveOverlays(detail.id, base, local);
        onDetail(out.detail);
        setLocal(readEditorOverlays(out.detail));
        setRound((value) => value + 1);
        const overlays = readEditorOverlays(out.detail);
        const clips = out.detail.lineage?.clips ?? [];
        setSaved({ warnings: readable(out.warnings.map((warning) => describeOverlayWarning(warning, overlays, clips))) });
      } else {
        setSaved({ warnings: [] });
      }
    } catch (err) {
      setError(err instanceof MissingUpdatedAt ? TEXT_STALE : friendlyError(err, TEXT_SAVE_FAILED).text);
    } finally {
      setSaving(false);
    }
  };

  const status = error ?? (saved ? TEXT_SAVED : blank ? TEXT_BLANK : dirty ? TEXT_DIRTY : null);
  const statusTone = error ? "text-ed-bad" : saved ? "text-ed-free" : "text-ed-warn";

  // Một thanh lưu duy nhất, ghim cuối cột phải (không nổi đè lên nội dung).
  const bar = (
    <section aria-label={TEXT_SAVE_ARIA} className="mt-3 flex flex-none flex-col gap-2 border-t border-ed-line pt-3">
      {status ? (
        <div className="flex flex-col gap-1">
          <p role={error ? "alert" : "status"} className={`m-0 text-xs ${statusTone}`}>
            {status}
          </p>
          {!error && saved
            ? saved.warnings.map((warning) => (
                <p key={warning} className="m-0 text-xs text-ed-warn">
                  {warning}
                </p>
              ))
            : null}
        </div>
      ) : null}
      <button
        type="button"
        disabled={saving || !dirty || blank || locked}
        onClick={() => void save()}
        className="min-h-9 w-full rounded-[10px] border border-ed-primary bg-ed-primary px-3.5 text-[13px] font-semibold text-white disabled:cursor-not-allowed disabled:opacity-[0.48] disabled:text-ed-text"
      >
        {saving ? TEXT_SAVING : TEXT_SAVE_LABEL}
      </button>
    </section>
  );

  return (
    <TextTab
      key={`${detail.id}:${round}`}
      timelineId={detail.id}
      detail={detail}
      options={options}
      locked={locked}
      {...tab}
      endCard={<EndCardSection timeline={detail} locked={locked} onTimeline={onDetail} />}
      footer={bar}
      onScriptSave={onScript}
      onSaved={(next) => onDetail(next)}
      onOverlaysChange={(overlays) => {
        setLocal(overlays);
        setSaved(null);
      }}
    />
  );
}
