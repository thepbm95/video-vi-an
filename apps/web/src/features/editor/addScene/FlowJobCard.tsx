"use client";

import { useRef, useState } from "react";
import { getMimeTypeForFile } from "@/lib/api";
import { friendlyText } from "@/lib/labels";
import type { FlowJob } from "./addSceneApi";
import { apiErrorText } from "./addSceneModel";
import {
  AI_SCENE_LABEL,
  FLOW_CANCEL_BUTTON,
  FLOW_CANCEL_FAILED,
  FLOW_FOLDER_LABEL,
  FLOW_IMPORTED_HINT,
  FLOW_INSERTED_HINT,
  FLOW_INSERTING,
  FLOW_IMPORTING,
  FLOW_IMPORT_BAD_FILE,
  FLOW_IMPORT_BUTTON,
  FLOW_IMPORT_FAILED,
  FLOW_IMPORT_SENT,
  FLOW_STATUS_LABELS,
  FLOW_STATUS_UNKNOWN,
  FLOW_STEPS_TITLE,
  flowImportAria,
  flowJobPlace,
} from "./addSceneText";
import { BTN, ERROR_LINE, NOTE_LINE } from "./addSceneStyles";

interface FlowJobCardProps {
  job: FlowJob;
  /** Clip đã gửi (hoặc đã nhập) và máy chủ đang đưa cảnh vào video: hiện "Đang chèn cảnh…". */
  inserting?: boolean;
  onImport: (job: FlowJob, file: File) => Promise<void>;
  onCancel: (job: FlowJob) => Promise<void>;
}

/** Chỉ giữ câu tiếng Việt dễ đọc (qua lọc từ cấm). */
const plain = (text: string): string => friendlyText(text, "").text;

/**
 * Một gói cảnh AI: trạng thái, việc chủ làm bằng tay trong Flow, và (khi đang chờ) nút nhập clip đã lưu / bỏ qua.
 * Cảnh do AI tạo luôn mang nhãn "Cảnh do AI tạo".
 */
export default function FlowJobCard({ job, inserting = false, onImport, onCancel }: FlowJobCardProps) {
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<"import" | "cancel" | null>(null);
  const [note, setNote] = useState<{ tone: "info" | "error"; text: string } | null>(null);
  const waiting = job.status === "waiting_owner";
  const inputId = `flow-clip-${job.id}`;
  // Gói làm cho một chỗ trong video (W3) có `insert_at`; gói cũ theo ý tưởng chỉ có số thứ tự cảnh thiếu.
  const place = job.timeline_id && job.insert_at != null ? flowJobPlace(job.insert_at) : `Cảnh ${job.shot_index + 1}`;
  const placed = (job.inserted ?? []).length > 0;

  const pick = async (file: File | undefined) => {
    if (!file || busy) return;
    if (getMimeTypeForFile(file) === null) {
      setNote({ tone: "error", text: FLOW_IMPORT_BAD_FILE });
      return;
    }
    setBusy("import");
    setNote(null);
    try {
      await onImport(job, file);
      setNote({ tone: "info", text: FLOW_IMPORT_SENT });
    } catch (err) {
      setNote({ tone: "error", text: apiErrorText(err, FLOW_IMPORT_FAILED) });
    } finally {
      setBusy(null);
      if (input.current) input.current.value = "";
    }
  };

  const cancel = async () => {
    if (busy) return;
    setBusy("cancel");
    setNote(null);
    try {
      await onCancel(job);
    } catch (err) {
      setNote({ tone: "error", text: apiErrorText(err, FLOW_CANCEL_FAILED) });
      setBusy(null);
    }
  };

  const steps = (job.owner_steps ?? []).map(plain).filter(Boolean);
  const warnings = (job.warnings ?? []).map(plain).filter(Boolean);

  return (
    <li className="list-none rounded-[10px] border border-ed-line2 bg-ed-sub px-3 py-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="rounded-full border border-ed-cost/50 px-2 py-0.5 text-xs font-medium text-ed-cost">{AI_SCENE_LABEL}</span>
        <span className="text-xs font-semibold text-ed-text">{FLOW_STATUS_LABELS[job.status] ?? FLOW_STATUS_UNKNOWN}</span>
        <span className="text-xs text-ed-muted">
          {place} · {job.situation_label} · {job.prompt_seconds} giây
        </span>
      </div>
      <p className="mb-0 mt-1.5 text-xs text-ed-muted">{plain(job.shot_description)}</p>

      {waiting ? (
        <>
          {steps.length > 0 ? (
            <div className="mt-2">
              <p className="m-0 text-xs font-semibold text-ed-text">{FLOW_STEPS_TITLE}</p>
              <ol className="m-0 mt-1 list-decimal pl-4 text-xs text-ed-muted">
                {steps.map((step) => (
                  <li key={step}>{step}</li>
                ))}
              </ol>
            </div>
          ) : null}
          {warnings.length > 0 ? (
            <ul className="m-0 mt-2 list-disc pl-4 text-xs text-ed-warn">
              {warnings.map((warning) => (
                <li key={warning}>{warning}</li>
              ))}
            </ul>
          ) : null}
          {job.folder ? (
            // Đường dẫn là chữ kỹ thuật (có "flow-jobs"): để trong khối nâng cao, không tính là chữ người dùng đọc.
            <details data-advanced className="mt-2 text-xs text-ed-muted">
              <summary className="cursor-pointer">{FLOW_FOLDER_LABEL}</summary>
              <code className="mt-1 block break-all text-ed-text">{job.folder}</code>
            </details>
          ) : null}
          <div className="mt-2.5 flex flex-wrap gap-2">
            <input
              ref={input}
              id={inputId}
              type="file"
              accept="video/*,.mp4,.mov,.webm,.m4v,.mkv"
              aria-label={flowImportAria(place)}
              className="sr-only"
              onChange={(event) => void pick(event.target.files?.[0])}
            />
            <button type="button" disabled={busy !== null} onClick={() => input.current?.click()} className={BTN}>
              {busy === "import" ? FLOW_IMPORTING : FLOW_IMPORT_BUTTON}
            </button>
            <button type="button" disabled={busy !== null} onClick={() => void cancel()} className={BTN}>
              {FLOW_CANCEL_BUTTON}
            </button>
          </div>
        </>
      ) : null}
      {placed ? (
        <p className={`${NOTE_LINE} mt-2`}>{FLOW_INSERTED_HINT}</p>
      ) : inserting ? (
        <p role="status" className={`${NOTE_LINE} mt-2`}>
          {FLOW_INSERTING}
        </p>
      ) : job.status === "imported" ? (
        <p className={`${NOTE_LINE} mt-2`}>{FLOW_IMPORTED_HINT}</p>
      ) : null}
      {note ? (
        <p role={note.tone === "error" ? "alert" : "status"} className={`${note.tone === "error" ? ERROR_LINE : NOTE_LINE} mt-2`}>
          {note.text}
        </p>
      ) : null}
    </li>
  );
}
