"use client";

import React from "react";
import type { VideoFormat } from "@/lib/api";
import { AI_CHOICE_DESCRIPTION, AI_CHOICE_LABEL, VIDEO_FORMAT_DESCRIPTIONS, VIDEO_FORMAT_NAMES, VIDEO_FORMAT_ORDER } from "@/lib/labels";

export type FormatChoice = VideoFormat | "auto";

const CHOICES: readonly [FormatChoice, string, string][] = [
  ["auto", AI_CHOICE_LABEL, AI_CHOICE_DESCRIPTION],
  ...VIDEO_FORMAT_ORDER.map((key): [FormatChoice, string, string] => [key, VIDEO_FORMAT_NAMES[key], VIDEO_FORMAT_DESCRIPTIONS[key]]),
];

export interface FormatPickerProps {
  value: FormatChoice;
  onChange: (value: FormatChoice) => void;
}

export default function FormatPicker({ value, onChange }: FormatPickerProps) {
  return (
    <fieldset className="space-y-2">
      <legend className="text-sm font-semibold text-slate-200">Kiểu video</legend>
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
        {CHOICES.map(([key, name, description]) => {
          const descriptionId = `format-description-${key}`;
          const selected = value === key;
          return (
            <div
              key={key}
              className={`p-3 rounded-xl border ${selected ? "border-orange-500 bg-orange-500/10" : "border-slate-800 bg-slate-950"}`}
            >
              <label className="flex items-center gap-2 text-sm font-semibold text-white">
                <input type="radio" name="format" value={key} checked={selected} onChange={() => onChange(key)} aria-describedby={descriptionId} />
                {name}
              </label>
              <p id={descriptionId} className="mt-1 pl-6 text-xs text-slate-400">
                {description}
              </p>
            </div>
          );
        })}
      </div>
    </fieldset>
  );
}
