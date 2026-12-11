"use client";

import React, { useState } from "react";
import { uploadVoiceover } from "@/lib/api";
import { friendlyError, type FriendlyMessage } from "@/lib/labels";
import type { VoiceoverPlan } from "./timelinePlan";
import Notice from "./Notice";

export interface Recording {
  uploadId: string;
  name: string;
}

export interface VoiceoverChoiceProps {
  timelineId: string;
  voiceover: VoiceoverPlan | null;
  recording: Recording | null;
  onRecording: (recording: Recording | null) => void;
  /** Lifted so the render button can wait for an upload that is still running. */
  onUploading?: (uploading: boolean) => void;
  /**
   * Lời đọc was edited after a file was uploaded. Without an id the server still uses the latest
   * uploaded file of this script, so say so until a new file is uploaded.
   */
  oldRecordingInUse?: boolean;
}

export const OLD_RECORDING_TEXT = "Bản ghi âm đã tải trước đó vẫn sẽ được dùng; hãy tải bản ghi âm mới cho lời đọc đã sửa.";

export default function VoiceoverChoice({
  timelineId,
  voiceover,
  recording,
  onRecording,
  onUploading,
  oldRecordingInUse = false,
}: VoiceoverChoiceProps) {
  const [mode, setMode] = useState<"none" | "upload">(recording ? "upload" : "none");
  const [uploading, setUploading] = useState(false);
  const [error, setError] = useState<FriendlyMessage | null>(null);

  if (!voiceover?.enabled) {
    return (
      <section className="space-y-1 p-4 rounded-2xl bg-slate-900 border border-slate-800">
        <h3 className="text-sm font-bold text-white">Ghi âm lời đọc</h3>
        <p className="text-sm text-slate-400">Kịch bản này không có lời đọc.</p>
      </section>
    );
  }

  const upload = async (file: File | undefined) => {
    if (!file) return;
    setUploading(true);
    onUploading?.(true);
    setError(null);
    try {
      const stored = await uploadVoiceover(timelineId, file);
      onRecording({ uploadId: stored.upload_id, name: file.name });
    } catch (err) {
      // A failed new upload keeps the earlier recording (it is still on the server).
      setError(friendlyError(err, "Không tải được bản ghi âm."));
    } finally {
      setUploading(false);
      onUploading?.(false);
    }
  };

  return (
    <section aria-label="Ghi âm lời đọc" className="space-y-2 p-4 rounded-2xl bg-slate-900 border border-slate-800">
      <h3 className="text-sm font-bold text-white">Ghi âm lời đọc</h3>
      <label className="flex items-center gap-2 text-sm text-slate-200">
        <input
          type="radio"
          name={`voiceover-mode-${timelineId}`}
          checked={mode === "none"}
          disabled={uploading}
          onChange={() => {
            setMode("none");
            onRecording(null);
          }}
        />
        Không tải bản ghi âm
      </label>
      {mode === "none" && (
        <p className="pl-6 text-xs text-slate-400">
          Nếu không tải bản ghi âm, máy dùng bản ghi âm đã tải trước đó cho kịch bản này (nếu có), hoặc giọng đọc đang bật ở Cài
          đặt &gt; Giọng đọc.
        </p>
      )}
      <label className="flex items-center gap-2 text-sm text-slate-200">
        <input
          type="radio"
          name={`voiceover-mode-${timelineId}`}
          checked={mode === "upload"}
          disabled={uploading}
          onChange={() => setMode("upload")}
        />
        Tải bản ghi âm
      </label>
      {mode === "upload" && (
        <div className="pl-6 space-y-1.5">
          <label htmlFor={`voiceover-file-${timelineId}`} className="block text-xs text-slate-400">
            Bản ghi âm lời đọc (mp3, wav, m4a…)
          </label>
          <input
            id={`voiceover-file-${timelineId}`}
            type="file"
            accept="audio/*"
            disabled={uploading}
            onChange={(e) => {
              const file = e.target.files?.[0];
              e.target.value = "";
              void upload(file);
            }}
            className="block w-full text-xs text-slate-300"
          />
          {uploading && <p className="text-xs text-slate-400">Đang tải bản ghi âm…</p>}
          {recording ? (
            <p className="text-xs text-emerald-400">{`Đã tải: ${recording.name}`}</p>
          ) : (
            <p className="text-xs text-slate-400">Chưa tải bản ghi âm nào trong lần mở trang này.</p>
          )}
        </div>
      )}
      {oldRecordingInUse && <p className="text-xs font-semibold text-amber-300">{OLD_RECORDING_TEXT}</p>}
      {error && <Notice message={error} />}
    </section>
  );
}
