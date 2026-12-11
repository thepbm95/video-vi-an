"use client";

import React, { useEffect, useRef, useState } from "react";
import { editTimelineText, type EditTextIn, type TimelineDetail } from "@/lib/api";
import { friendlyError, HOOK_MAX_WORDS, type FriendlyMessage } from "@/lib/labels";
import type { VoiceoverPlan } from "./timelinePlan";
import Link from "next/link";
import { MENU_SETTINGS_HREF } from "@/lib/labels";
import Notice from "./Notice";

export interface ScriptTextEditorProps {
  timelineId: string;
  hook: string | null | undefined;
  caption: string | null | undefined;
  voiceover: VoiceoverPlan | null;
  locked: boolean;
  /** Ẩn ô Chữ mở đầu khi nơi khác (panel chữ trên khung) đã sửa chữ mở đầu. */
  hideHook?: boolean;
  /** "editor": màu phòng dựng (v3, tối ấm). Mặc định giữ màu màn tạo video. */
  theme?: ScriptTextEditorTheme;
  /** Không vẽ nút "Lưu chữ" riêng: nơi gọi lưu chung qua `registerSave` (U-polish mục 4: một nút "Lưu chữ đã sửa"). */
  hideSave?: boolean;
  /** Báo trạng thái lưu (có sửa chưa lưu, có ô trống, hàm lưu) mỗi lần đổi; hàm lưu trả bản máy chủ vừa lưu, hoặc null khi lưu lỗi. */
  registerSave?: (state: ScriptSaveState) => void;
  onSaved: (detail: TimelineDetail, changed: { voiceover: boolean }) => void;
}

export type ScriptTextEditorTheme = "default" | "editor";

export interface ScriptSaveState {
  dirty: boolean;
  blank: boolean;
  save: () => Promise<TimelineDetail | null>;
}

interface Look {
  card: string;
  title: string;
  field: string;
  label: string;
  hint: string;
  locked: string;
  blank: string;
  saved: string;
  save: string;
}

const LOOKS: Record<ScriptTextEditorTheme, Look> = {
  default: {
    card: "bg-slate-900 border border-slate-800",
    title: "text-white",
    field: "bg-slate-950 border border-slate-700 text-white",
    label: "text-slate-300",
    hint: "text-slate-500",
    locked: "text-amber-300",
    blank: "text-red-400",
    saved: "text-emerald-400",
    save: "bg-emerald-600 hover:bg-emerald-500 text-white",
  },
  editor: {
    card: "bg-[#201A17] border border-[rgba(221,197,165,0.12)]",
    title: "text-[#F5EFE8]",
    field: "bg-[#2A221E] border border-[rgba(221,197,165,0.2)] text-[#F5EFE8]",
    label: "text-[#BFB3A6]",
    hint: "text-[#A89C90]",
    locked: "text-[#E0A84F]",
    blank: "text-[#D9774A]",
    saved: "text-[#4FB3A6]",
    save: "bg-[#9C5540] hover:brightness-110 text-white",
  },
};

/** Nhắc lỗi trong phòng dựng: cùng chữ và liên kết với Notice, màu theo bảng v3. */
function EditorNotice({ message }: { message: FriendlyMessage }) {
  return (
    <div role="alert" className="p-3 rounded-xl bg-[#D9774A]/10 border border-[#D9774A]/30 text-[#F5EFE8] text-sm space-y-1">
      <p>{message.text}</p>
      {message.menuLink && (
        <Link href={MENU_SETTINGS_HREF} className="inline-block font-semibold text-[#DDC5A5] underline">
          {"Mở Cài đặt · Menu món"}
        </Link>
      )}
    </div>
  );
}

export default function ScriptTextEditor({ timelineId, hook, caption, voiceover, locked, hideHook = false, theme = "default", hideSave = false, registerSave, onSaved }: ScriptTextEditorProps) {
  const look = LOOKS[theme];
  const field = `w-full px-3 py-2 rounded-xl ${look.field} text-sm disabled:opacity-[0.48]`;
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

  const save = async (): Promise<TimelineDetail | null> => {
    if (!canSave) return null;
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
      setMessage(changedVoiceover ? "Đã lưu. Lời đọc đã đổi nên hãy tải lại bản ghi âm mới." : "Đã lưu chữ.");
      onSaved(next, { voiceover: changedVoiceover });
      return next;
    } catch (err) {
      setError(friendlyError(err, "Không lưu được chữ. Thử lại."));
      return null;
    } finally {
      setSaving(false);
    }
  };

  // Nơi gọi lưu chung: luôn đưa hàm lưu mới nhất (đọc bản nháp hiện tại) qua ref để không lưu bản cũ.
  const latestSave = useRef(save);
  latestSave.current = save;
  const dirty = !locked && (changedHook || changedCaption || changedVoiceover);
  useEffect(() => {
    registerSave?.({ dirty, blank, save: () => latestSave.current() });
  });

  return (
    <section className={`space-y-3 p-4 rounded-2xl ${look.card}`}>
      <h3 className={`text-sm font-bold ${look.title}`}>Chữ trong video</h3>
      {locked && <p className={`text-xs ${look.locked}`}>Video đã được duyệt nên không sửa chữ được nữa.</p>}
      {!hideHook && (
        <div className="space-y-1">
          <label htmlFor={`hook-${timelineId}`} className={`block text-xs font-semibold ${look.label}`}>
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
          <p className={`text-xs ${look.hint}`}>Tối đa {HOOK_MAX_WORDS} từ.</p>
        </div>
      )}
      <div className="space-y-1">
        <label htmlFor={`caption-${timelineId}`} className={`block text-xs font-semibold ${look.label}`}>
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
          <label htmlFor={`voiceover-${timelineId}`} className={`block text-xs font-semibold ${look.label}`}>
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
          <p className={`text-xs ${look.hint}`}>Tối đa 2 dòng, 300 ký tự.</p>
        </div>
      )}
      {blank && <p className={`text-xs ${look.blank}`}>Không để trống chữ đã sửa.</p>}
      {error && (theme === "editor" ? <EditorNotice message={error} /> : <Notice message={error} />)}
      {message && <p className={`text-xs ${look.saved}`}>{message}</p>}
      {hideSave ? null : (
        <button
          type="button"
          onClick={() => void save()}
          disabled={!canSave}
          className={`w-full sm:w-auto px-4 py-2 rounded-xl ${look.save} disabled:opacity-[0.48] text-xs font-bold`}
        >
          Lưu chữ
        </button>
      )}
    </section>
  );
}
