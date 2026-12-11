"use client";

import React, { useState } from "react";
import { Sparkles } from "lucide-react";
import { generateConcepts, type GenerateIn, type JobOut } from "@/lib/api";
import {
  AI_CHOICE_LABEL,
  friendlyError,
  MENU_MISSING_TEXT,
  PICK_REASON_TEXT,
  PILLAR_LABELS,
  THEME_FOLLOWS_FORMAT_TEXT,
  type FriendlyMessage,
} from "@/lib/labels";
import FormatPicker, { type FormatChoice } from "./FormatPicker";
import Notice from "./Notice";
import SourcePicker, { INITIAL_SOURCE, sourcePayload, sourceReady, type SourceState } from "./SourcePicker";
import { MENU_CHECK_FAILED_TEXT, MENU_CHECKING_TEXT, MENU_RECHECK_LABEL, useMenuCheck } from "./useMenuCheck";

export const NOTE_MAX = 1000;
export const EXAMPLE_NOTES = [
  "Giới thiệu món chả cá lăng mới, có ở cả 2 cơ sở",
  "Video ấm cúng về bữa tối gia đình cuối tuần",
  "Khoe nồi nước dùng phở hầm 12 tiếng",
] as const;

type PillarChoice = "food_craving" | "brand_story" | "auto";

const PILLAR_CHOICES: [PillarChoice, string][] = [
  ["food_craving", PILLAR_LABELS.food_craving],
  ["brand_story", PILLAR_LABELS.brand_story],
  ["auto", AI_CHOICE_LABEL],
];

export interface StepDescribeProps {
  onQueued: (job: JobOut) => void;
}

export default function StepDescribe({ onQueued }: StepDescribeProps) {
  const [note, setNote] = useState("");
  const [pillar, setPillar] = useState<PillarChoice>("auto");
  const [format, setFormat] = useState<FormatChoice>("auto");
  const [drafts, setDrafts] = useState(1);
  const [source, setSource] = useState<SourceState>(INITIAL_SOURCE);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<FriendlyMessage | null>(null);

  // POST /concepts/generate does not check the menu itself (the worker fails later, in technical words),
  // so the button stays locked until the check has answered "ok": unknown or failed never opens it.
  const { menu, recheck } = useMenuCheck();
  // "Tự chọn clip" with nothing picked: the button stays locked and says why right under it.
  const pickReady = sourceReady(source);
  const themeOpen = format === "auto";

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (menu !== "ok" || sending) return;
    if (source.choice === "prefix" && !source.prefix.trim()) {
      setError({ text: "Nhập phần đầu tên tệp của đợt clip.", menuLink: false });
      return;
    }
    if (!pickReady) return;
    const trimmedNote = note.trim();
    // Optional fields are sent only when they carry something; the API default for drafts is 1.
    const payload = {
      ...(format !== "auto" ? { format } : pillar !== "auto" ? { pillar } : {}),
      ...(drafts > 1 ? { drafts } : {}),
      ...sourcePayload(source),
      ...(trimmedNote ? { campaign_note: trimmedNote } : {}),
    } as GenerateIn;
    setSending(true);
    setError(null);
    try {
      onQueued(await generateConcepts(payload));
    } catch (err) {
      setError(friendlyError(err, "Không gửi được yêu cầu lên ý tưởng. Thử lại sau."));
    } finally {
      setSending(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-5 p-4 sm:p-6 rounded-2xl bg-slate-900 border border-slate-800">
      <h2 className="text-lg font-bold text-white">Mô tả</h2>

      {menu === "missing" && <Notice message={{ text: MENU_MISSING_TEXT, menuLink: true }} />}
      {menu === "unknown" && (
        <p role="status" className="text-xs text-slate-400">
          {MENU_CHECKING_TEXT}
        </p>
      )}
      {menu === "failed" && (
        <div className="space-y-2">
          <Notice message={{ text: MENU_CHECK_FAILED_TEXT, menuLink: false }} />
          <button type="button" onClick={recheck} className="px-3.5 py-2 rounded-xl bg-slate-800 text-white text-xs font-semibold">
            {MENU_RECHECK_LABEL}
          </button>
        </div>
      )}

      <div className="space-y-2">
        <label htmlFor="describe-note" className="block text-base font-semibold text-white">
          Bạn muốn video thế nào?
        </label>
        <textarea
          id="describe-note"
          rows={4}
          maxLength={NOTE_MAX}
          value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder="Ví dụ: Giới thiệu món mới, nhấn vào nước dùng nóng hổi"
          className="w-full px-3.5 py-3 rounded-xl bg-slate-950 border border-slate-700 text-white text-sm focus:outline-none focus:border-orange-500"
        />
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="text-slate-400">Gợi ý:</span>
          {EXAMPLE_NOTES.map((example) => (
            <button
              key={example}
              type="button"
              onClick={() => setNote(example)}
              className="px-2.5 py-1 rounded-full bg-slate-800 border border-slate-700 text-slate-200 hover:bg-slate-700"
            >
              {example}
            </button>
          ))}
          <span data-testid="note-counter" className="ml-auto text-slate-500">
            {note.length}/{NOTE_MAX}
          </span>
        </div>
      </div>

      <FormatPicker value={format} onChange={setFormat} />

      {/* A chosen video format decides the theme: no theme stays ticked then (the stored choice
          comes back when the format goes back to "Để AI chọn"). */}
      <fieldset className="space-y-2" disabled={!themeOpen}>
        <legend className="text-sm font-semibold text-slate-200">Chủ đề</legend>
        <div className="flex flex-col sm:flex-row gap-2">
          {PILLAR_CHOICES.map(([value, label]) => (
            <label key={value} className="flex items-center gap-2 px-3 py-2 rounded-xl bg-slate-950 border border-slate-800 text-sm text-slate-200">
              <input type="radio" name="pillar" value={value} checked={themeOpen && pillar === value} onChange={() => setPillar(value)} />
              {label}
            </label>
          ))}
        </div>
        {!themeOpen && <p className="text-xs text-slate-400">{THEME_FOLLOWS_FORMAT_TEXT}</p>}
      </fieldset>

      <div className="space-y-2">
        <label htmlFor="describe-drafts" className="block text-sm font-semibold text-slate-200">
          Số phương án
        </label>
        <select
          id="describe-drafts"
          value={drafts}
          onChange={(e) => setDrafts(Number(e.target.value))}
          className="w-full sm:w-48 px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-white text-sm"
        >
          {[1, 2, 3].map((n) => (
            <option key={n} value={n}>
              {n} phương án
            </option>
          ))}
        </select>
      </div>

      <SourcePicker value={source} onChange={setSource} />

      {error && <Notice message={error} />}

      <button
        type="submit"
        disabled={menu !== "ok" || sending || !pickReady}
        aria-describedby={pickReady ? undefined : "describe-pick-reason"}
        className="w-full sm:w-auto inline-flex items-center justify-center gap-2 px-5 py-2.5 rounded-xl bg-orange-600 hover:bg-orange-500 disabled:opacity-[0.48] disabled:cursor-not-allowed text-white text-sm font-bold"
      >
        <Sparkles className="w-4 h-4" aria-hidden />
        Lên ý tưởng
      </button>
      {!pickReady && (
        <p id="describe-pick-reason" className="text-xs text-amber-300">
          {PICK_REASON_TEXT}
        </p>
      )}
    </form>
  );
}
