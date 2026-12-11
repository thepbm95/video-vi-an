"use client";

import React, { useState } from "react";
import { editTimelineText, type EditTextIn, type TimelineDetail } from "@/lib/api";
import { friendlyError, HOOK_MAX_WORDS, type FriendlyMessage } from "@/lib/labels";
import type { VoiceoverPlan } from "./timelinePlan";
import Notice from "./Notice";

export interface ScriptTextEditorProps {
  timelineId: string;
  hook: string | null | undefined;
  caption: string | null | undefined;
  voiceover: VoiceoverPlan | null;
  locked: boolean;
  onSaved: (detail: TimelineDetail, changed: { voiceover: boolean }) => void;
}

const field = "w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-white text-sm disabled:opacity-50";

export default function ScriptTextEditor({ timelineId, hook, caption, voiceover, locked, onSaved }: ScriptTextEditorProps) {
  const voiced = Boolean(voiceover?.enabled);
  const [saved, setSaved] = useState({ hook: hook ?? "", caption: caption ?? "", voiceover: voiceover?.script ?? "" });
  const [draft, setDraft] = useState(saved);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<FriendlyMessage | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const edit = (patch: Partial<typeof draft>) => {
    setDraft({ ...draft, ...patch });
    setMessage(null);
  };

  const changedHook = draft.hook.trim() !== saved.hook.trim();
  const changedCaption = draft.caption.trim() !== saved.caption.trim();
  const changedVoiceover = voiced && draft.voiceover.trim() !== saved.voiceover.trim();
  const blank =
    (changedHook && !draft.hook.trim()) ||
    (changedCaption && !draft.caption.trim()) ||
    (changedVoiceover && !draft.voiceover.trim());
  const canSave = !locked && !saving && !blank && (changedHook || changedCaption || changedVoiceover);

  const save = async () => {
    if (!canSave) return;
    const payload: EditTextIn = {};
    if (changedHook) payload.hook = draft.hook.trim();
    if (changedCaption) payload.caption = draft.caption.trim();
    if (changedVoiceover) payload.voiceover_script = draft.voiceover.trim();
    setSaving(true);
    setError(null);
    setMessage(null);
    try {
      const next = await editTimelineText(timelineId, payload);
      const now = { hook: draft.hook.trim(), caption: draft.caption.trim(), voiceover: draft.voiceover.trim() };
      setSaved(now);
      setDraft(now);
      setMessage(changedVoiceover ? "Đã lưu. Lời đọc đã đổi nên hãy tải lại file ghi âm mới." : "Đã lưu chữ.");
      onSaved(next, { voiceover: changedVoiceover });
    } catch (err) {
      setError(friendlyError(err, "Không lưu được chữ. Thử lại."));
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="space-y-3 p-4 rounded-2xl bg-slate-900 border border-slate-800">
      <h3 className="text-sm font-bold text-white">Chữ trong video</h3>
      {locked && <p className="text-xs text-amber-300">Video đã được duyệt nên không sửa chữ được nữa.</p>}
      <div className="space-y-1">
        <label htmlFor={`hook-${timelineId}`} className="block text-xs font-semibold text-slate-300">
          Chữ mở đầu
        </label>
        <input
          id={`hook-${timelineId}`}
          type="text"
          maxLength={160}
          disabled={locked}
          value={draft.hook}
          onChange={(e) => edit({ hook: e.target.value })}
          className={field}
        />
        <p className="text-[11px] text-slate-500">Tối đa {HOOK_MAX_WORDS} từ.</p>
      </div>
      <div className="space-y-1">
        <label htmlFor={`caption-${timelineId}`} className="block text-xs font-semibold text-slate-300">
          Chú thích
        </label>
        <textarea
          id={`caption-${timelineId}`}
          rows={3}
          maxLength={300}
          disabled={locked}
          value={draft.caption}
          onChange={(e) => edit({ caption: e.target.value })}
          className={field}
        />
      </div>
      {voiced && (
        <div className="space-y-1">
          <label htmlFor={`voiceover-${timelineId}`} className="block text-xs font-semibold text-slate-300">
            Lời đọc
          </label>
          <textarea
            id={`voiceover-${timelineId}`}
            rows={3}
            maxLength={300}
            disabled={locked}
            value={draft.voiceover}
            onChange={(e) => edit({ voiceover: e.target.value })}
            className={field}
          />
          <p className="text-[11px] text-slate-500">Tối đa 2 dòng, 300 ký tự.</p>
        </div>
      )}
      {blank && <p className="text-xs text-red-400">Không để trống chữ đã sửa.</p>}
      {error && <Notice message={error} />}
      {message && <p className="text-xs text-emerald-400">{message}</p>}
      <button
        type="button"
        onClick={save}
        disabled={!canSave}
        className="w-full sm:w-auto px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white text-xs font-bold"
      >
        Lưu chữ
      </button>
    </section>
  );
}
