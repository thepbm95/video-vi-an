"use client";

import React from "react";
import Link from "next/link";
import { MENU_MISSING_TEXT, MENU_SETTINGS_HREF, PICK_REASON_TEXT, VIDEO_FORMAT_NAMES, VIDEO_FORMAT_ORDER } from "@/lib/labels";
import HelpButton from "@/features/editor/HelpButton";
import type { FormatChoice } from "../FormatPicker";
import { MENU_CHECK_FAILED_TEXT, MENU_CHECKING_TEXT, MENU_RECHECK_LABEL } from "../useMenuCheck";
import AdvancedOptions from "./AdvancedOptions";
import { IDEA_MAX } from "./createPayload";
import {
  CREATE_HELP_ARIA,
  CREATE_HELP_TEXT,
  CREATE_TITLE,
  FORMAT_GROUP_ARIA,
  IDEA_HINT,
  IDEA_LABEL,
  IDEA_PLACEHOLDER,
  SEE_IDEAS_LABEL,
  SEE_IDEAS_NOTE,
  WRITE_NOW_LABEL,
  WRITE_NOW_NOTE,
} from "./createText";
import type { CreateForm } from "./useCreateForm";

const FOCUS = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent";

function Alert({ children }: { children: React.ReactNode }) {
  return (
    <div role="alert" className="mt-2 space-y-1 rounded-[10px] border border-ed-bad/40 bg-ed-bad/10 px-3 py-2 text-xs text-ed-text">
      {children}
    </div>
  );
}

/** Khung "Tạo video" của cột trái: ô ý tưởng, chip kiểu video, hai nút, "Nâng cao". */
export default function CreatePanel({ form }: { form: CreateForm }) {
  const { state, set, menu, pickReady, sending, canSend, error } = form;
  const busy = sending !== null;

  return (
    <section aria-labelledby="create-title" className="rounded-[14px] border border-ed-line bg-ed-panel px-4 py-3.5">
      <div className="flex flex-wrap items-center gap-2">
        <h1 id="create-title" className="m-0 flex-1 text-[17px] font-semibold">
          {CREATE_TITLE}
        </h1>
        <HelpButton label={CREATE_HELP_ARIA}>{CREATE_HELP_TEXT}</HelpButton>
      </div>

      {menu === "missing" ? (
        <Alert>
          <p className="m-0">{MENU_MISSING_TEXT}</p>
          <Link href={MENU_SETTINGS_HREF} className="font-semibold text-ed-accent underline">
            {"Mở Cài đặt · Menu món"}
          </Link>
        </Alert>
      ) : null}
      {menu === "unknown" ? (
        <p role="status" className="mt-2 text-xs text-ed-muted">
          {MENU_CHECKING_TEXT}
        </p>
      ) : null}
      {menu === "failed" ? (
        <div className="mt-2 space-y-2">
          <Alert>
            <p className="m-0">{MENU_CHECK_FAILED_TEXT}</p>
          </Alert>
          <button
            type="button"
            onClick={form.recheck}
            className={`min-h-9 rounded-[10px] border border-ed-line2 bg-ed-sub px-3 text-xs font-semibold text-ed-text ${FOCUS}`}
          >
            {MENU_RECHECK_LABEL}
          </button>
        </div>
      ) : null}

      <label htmlFor="create-idea" className="mb-1 mt-2 block text-xs text-ed-muted">
        {IDEA_LABEL}
      </label>
      <textarea
        id="create-idea"
        rows={2}
        maxLength={IDEA_MAX}
        value={state.idea}
        onChange={(event) => set({ idea: event.target.value })}
        placeholder={IDEA_PLACEHOLDER}
        aria-describedby="create-idea-hint"
        className={`box-border w-full resize-y rounded-[10px] border border-ed-line2 bg-ed-sub px-2.5 py-2 text-sm text-ed-text placeholder:text-ed-faint ${FOCUS}`}
      />
      <p id="create-idea-hint" className="m-0 mt-1 text-xs text-ed-faint">
        {IDEA_HINT}
      </p>

      <div role="group" aria-label={FORMAT_GROUP_ARIA} className="mt-2 flex flex-wrap gap-1.5">
        {VIDEO_FORMAT_ORDER.map((key) => {
          const on = state.format === key;
          return (
            <button
              key={key}
              type="button"
              aria-pressed={on}
              onClick={() => set({ format: (on ? "auto" : key) as FormatChoice })}
              className={`min-h-9 rounded-full border px-3 text-xs font-medium transition hover:brightness-125 ${FOCUS} ${
                on ? "border-ed-accent bg-ed-sel text-ed-text" : "border-ed-line2 bg-transparent text-ed-muted"
              }`}
            >
              {VIDEO_FORMAT_NAMES[key]}
            </button>
          );
        })}
      </div>

      <div className="mt-3 grid grid-cols-2 gap-2">
        <div>
          <button
            type="button"
            disabled={!canSend}
            aria-busy={sending === "write"}
            aria-describedby={pickReady ? "create-write-note" : "create-pick-reason"}
            onClick={() => void form.submit("write")}
            className={`min-h-11 w-full rounded-[10px] border border-ed-primary bg-ed-primary text-sm font-semibold text-white transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-[0.48] disabled:text-ed-text ${FOCUS}`}
          >
            {WRITE_NOW_LABEL}
          </button>
          <p id="create-write-note" className="m-0 mt-1 px-0.5 text-xs text-ed-muted">
            {WRITE_NOW_NOTE}
          </p>
        </div>
        <div>
          <button
            type="button"
            disabled={!canSend}
            aria-busy={sending === "ideas"}
            aria-describedby={pickReady ? "create-ideas-note" : "create-pick-reason"}
            onClick={() => void form.submit("ideas")}
            className={`min-h-11 w-full rounded-[10px] border border-ed-line2 bg-ed-sub text-sm font-semibold text-ed-text transition hover:brightness-125 disabled:cursor-not-allowed disabled:opacity-[0.48] ${FOCUS}`}
          >
            {SEE_IDEAS_LABEL}
          </button>
          <p id="create-ideas-note" className="m-0 mt-1 px-0.5 text-xs text-ed-muted">
            {SEE_IDEAS_NOTE}
          </p>
        </div>
      </div>
      {!pickReady ? (
        <p id="create-pick-reason" className="m-0 mt-2 text-xs text-ed-warn">
          {PICK_REASON_TEXT}
        </p>
      ) : null}
      {busy ? (
        <p role="status" className="m-0 mt-2 text-xs text-ed-muted">
          Đang gửi…
        </p>
      ) : null}
      {error ? (
        <Alert>
          <p className="m-0">{error.text}</p>
          {error.menuLink ? (
            <Link href={MENU_SETTINGS_HREF} className="font-semibold text-ed-accent underline">
              {"Mở Cài đặt · Menu món"}
            </Link>
          ) : null}
        </Alert>
      ) : null}

      <AdvancedOptions form={form} />
    </section>
  );
}
