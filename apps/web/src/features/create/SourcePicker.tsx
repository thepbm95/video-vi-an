"use client";

import React, { useEffect, useRef, useState } from "react";
import type { SourceScopeIn } from "@/lib/api";
import { SOURCE_CHOICE_LABELS } from "@/lib/labels";
import ClipPicker from "./ClipPicker";

export type SourceChoice = "all" | "new" | "mixed" | "pick" | "prefix";
export type NewDays = 7 | 14 | 30;
export interface PickedClip {
  id: string;
  name: string;
}
export interface SourceState {
  choice: SourceChoice;
  days: NewDays;
  prefix: string;
  picked: PickedClip[];
}

export const INITIAL_SOURCE: SourceState = { choice: "all", days: 14, prefix: "", picked: [] };
const DAY_CHOICES: NewDays[] = [7, 14, 30];
const CHOICES: SourceChoice[] = ["all", "new", "mixed", "pick", "prefix"];

// openapi-typescript marks fields with a server default as required; `days` has default 14 and means nothing
// for "pick", so it is left out there (the server fills it in).
type SourceScopePayload = Omit<SourceScopeIn, "days"> & Partial<Pick<SourceScopeIn, "days">>;

export function sourcePayload(state: SourceState): { source_scope?: SourceScopePayload; source_caption_prefix?: string } {
  switch (state.choice) {
    case "new":
    case "mixed":
      return { source_scope: { mode: state.choice, days: state.days } };
    case "pick":
      return { source_scope: { mode: "pick", source_ids: state.picked.map((clip) => clip.id) } };
    case "prefix":
      return { source_caption_prefix: state.prefix.trim() };
    default:
      return {};
  }
}

export function sourceReady(state: SourceState): boolean {
  return state.choice !== "pick" || state.picked.length > 0;
}

export interface SourcePickerProps {
  value: SourceState;
  onChange: (value: SourceState) => void;
  /** "ed": bảng màu nâu của màn Tạo video v3 (/tao). Mặc định giữ màu cũ. */
  tone?: "slate" | "ed";
}

const TONES = {
  slate: {
    legend: "text-sm font-semibold text-slate-200",
    radio: "flex items-center gap-2 text-sm text-slate-200",
    label: "block text-xs text-slate-400",
    field: "bg-slate-950 border border-slate-700 text-white",
    summary: "text-xs text-slate-300",
    button: "bg-slate-800 border border-slate-700 text-white",
  },
  ed: {
    legend: "text-[13px] font-semibold text-ed-text",
    radio: "flex min-h-8 items-center gap-2 text-[13px] text-ed-text",
    label: "block text-xs text-ed-muted",
    field: "bg-ed-sub border border-ed-line2 text-ed-text",
    summary: "text-xs text-ed-muted",
    button: "bg-ed-sub border border-ed-line2 text-ed-text",
  },
} as const;

export default function SourcePicker({ value, onChange, tone = "slate" }: SourcePickerProps) {
  const look = TONES[tone];
  const [picking, setPicking] = useState(false);
  const openButton = useRef<HTMLButtonElement>(null);
  const set = (patch: Partial<SourceState>) => onChange({ ...value, ...patch });
  const wasPicking = useRef(false);
  const close = () => setPicking(false);
  // Closing the dialog (Xong, Huỷ or Escape) puts the cursor back on "Chọn clip".
  useEffect(() => {
    if (picking) wasPicking.current = true;
    else if (wasPicking.current) {
      wasPicking.current = false;
      openButton.current?.focus();
    }
  }, [picking]);

  return (
    <fieldset className="space-y-2">
      <legend className={look.legend}>Nguồn clip</legend>
      {CHOICES.map((choice) => (
        <label key={choice} className={look.radio}>
          <input type="radio" name="source" checked={value.choice === choice} onChange={() => set({ choice })} />
          {SOURCE_CHOICE_LABELS[choice]}
        </label>
      ))}

      {(value.choice === "new" || value.choice === "mixed") && (
        <div className="pl-6 space-y-1">
          <label htmlFor="describe-days" className={look.label}>
            Clip nhập trong
          </label>
          <select
            id="describe-days"
            value={value.days}
            onChange={(e) => set({ days: Number(e.target.value) as NewDays })}
            className={`w-full sm:w-48 px-3 py-2 rounded-xl text-sm ${look.field}`}
          >
            {DAY_CHOICES.map((days) => (
              <option key={days} value={days}>
                {days} ngày gần đây
              </option>
            ))}
          </select>
        </div>
      )}

      {value.choice === "pick" && (
        <div className="pl-6 space-y-2">
          {/* Nothing picked yet: the reason is said once, under "Lên ý tưởng". */}
          {value.picked.length > 0 && (
            <p className={look.summary}>
              {`Đã chọn ${value.picked.length} clip: ${value.picked.map((clip) => clip.name).join(", ")}`}
            </p>
          )}
          <button
            ref={openButton}
            type="button"
            onClick={() => setPicking(true)}
            className={`w-full sm:w-auto px-3.5 py-2 rounded-xl text-xs font-semibold ${look.button}`}
          >
            Chọn clip
          </button>
        </div>
      )}

      {value.choice === "prefix" && (
        <div className="pl-6 space-y-1">
          <label htmlFor="describe-prefix" className={look.label}>
            Tên tệp bắt đầu bằng
          </label>
          <input
            id="describe-prefix"
            type="text"
            maxLength={120}
            value={value.prefix}
            onChange={(e) => set({ prefix: e.target.value })}
            placeholder="Ví dụ: cha-ca-lang"
            className={`w-full sm:w-72 px-3 py-2 rounded-xl text-sm ${look.field}`}
          />
        </div>
      )}

      {picking && (
        <ClipPicker
          initial={value.picked}
          onCancel={close}
          onDone={(picked) => {
            close();
            set({ picked });
          }}
        />
      )}
    </fieldset>
  );
}
