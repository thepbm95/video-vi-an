"use client";

import React, { useId, useState } from "react";
import { AI_CHOICE_LABEL, PILLAR_LABELS, THEME_FOLLOWS_FORMAT_TEXT } from "@/lib/labels";
import SourcePicker from "../SourcePicker";
import type { CreateForm } from "./useCreateForm";
import type { PillarChoice } from "./createPayload";
import { ADVANCED_HINT, ADVANCED_LABEL, DRAFTS_LABEL, DRAFTS_WITH_IDEA_NOTE, THEME_LEGEND } from "./createText";

const PILLARS: [PillarChoice, string][] = [
  ["food_craving", PILLAR_LABELS.food_craving],
  ["brand_story", PILLAR_LABELS.brand_story],
  ["auto", AI_CHOICE_LABEL],
];

const FOCUS = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent";

/** "Nâng cao" thu gọn: Chủ đề, Số phương án, Nguồn clip (quyết định 16 của Opus: gom vào đây). */
export default function AdvancedOptions({ form }: { form: CreateForm }) {
  const [open, setOpen] = useState(false);
  const regionId = useId();
  const { state, set } = form;
  const themeOpen = state.format === "auto";
  const hasIdea = state.idea.trim().length > 0;

  return (
    <div className="mt-3">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={open ? regionId : undefined}
        onClick={() => setOpen((value) => !value)}
        className={`flex min-h-9 w-full items-center gap-2 rounded-[10px] border border-ed-line bg-transparent px-3 text-left text-[13px] font-medium text-ed-accent transition hover:brightness-125 ${FOCUS}`}
      >
        <span aria-hidden="true">{open ? "▾" : "▸"}</span>
        <span>{ADVANCED_LABEL}</span>
        <span className="text-xs font-normal text-ed-faint">{ADVANCED_HINT}</span>
      </button>

      {open ? (
        <div id={regionId} className="mt-2 space-y-3 rounded-[10px] border border-ed-line bg-ed-bg/40 p-3">
          <fieldset className="space-y-1.5" disabled={!themeOpen}>
            <legend className="text-[13px] font-semibold text-ed-text">{THEME_LEGEND}</legend>
            <div className="flex flex-wrap gap-2">
              {PILLARS.map(([value, label]) => (
                <label
                  key={value}
                  className="flex min-h-8 items-center gap-2 rounded-[10px] border border-ed-line bg-ed-sub px-3 text-[13px] text-ed-text"
                >
                  <input
                    type="radio"
                    name="pillar"
                    value={value}
                    checked={themeOpen && state.pillar === value}
                    onChange={() => set({ pillar: value })}
                  />
                  {label}
                </label>
              ))}
            </div>
            {!themeOpen ? <p className="m-0 text-xs text-ed-muted">{THEME_FOLLOWS_FORMAT_TEXT}</p> : null}
          </fieldset>

          <div className="space-y-1.5">
            <label htmlFor="create-drafts" className="block text-[13px] font-semibold text-ed-text">
              {DRAFTS_LABEL}
            </label>
            <select
              id="create-drafts"
              value={hasIdea ? 1 : state.drafts}
              disabled={hasIdea}
              onChange={(event) => set({ drafts: Number(event.target.value) })}
              className="min-h-9 w-full rounded-[10px] border border-ed-line2 bg-ed-sub px-3 text-[13px] text-ed-text disabled:opacity-[0.48] sm:w-48"
            >
              {[1, 2, 3].map((n) => (
                <option key={n} value={n}>
                  {n} phương án
                </option>
              ))}
            </select>
            {hasIdea ? <p className="m-0 text-xs text-ed-muted">{DRAFTS_WITH_IDEA_NOTE}</p> : null}
          </div>

          <SourcePicker value={state.source} onChange={(source) => set({ source })} tone="ed" />
        </div>
      ) : null}
    </div>
  );
}
