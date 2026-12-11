"use client";

import React from "react";
import HelpButton from "@/features/editor/HelpButton";
import { BOARD_ABOUT_LABEL, BOARD_HELP_ARIA, BOARD_HELP_TEXT, COVER_ALT, UNTITLED_IDEA } from "./storyboardText";
import { HOOK_SHADOW } from "./ui";
import type { BoardChip } from "./storyboardModel";

export interface StoryboardHeaderProps {
  title: string;
  hook: string | null;
  about: string;
  coverUrl: string | null;
  chips: BoardChip[];
  /** Gọn: không ảnh bìa, để chỗ cho khối kiểm kho khi kho thiếu cảnh. */
  compact?: boolean;
}

/** Đầu bảng: ảnh bìa có chữ mở đầu, tiêu đề, "Clip này nói về gì" và các chip (thời lượng, kiểu, bộ chữ, số cảnh, chuyển cảnh mạnh). */
export default function StoryboardHeader({ title, hook, about, coverUrl, chips, compact = false }: StoryboardHeaderProps) {
  return (
    <div className={`flex flex-none gap-4 border-b border-ed-line px-[18px] ${compact ? "py-2.5" : "py-3.5"}`}>
      {coverUrl && !compact ? (
        <div className="relative h-[171px] w-24 flex-none overflow-hidden rounded-[10px] bg-black">
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img src={coverUrl} alt={COVER_ALT} className="absolute inset-0 h-full w-full object-cover" />
          {hook ? (
            <div
              className="absolute inset-x-1.5 top-[22px] text-center font-ed-display text-sm font-extrabold leading-[1.15] text-white"
              style={{ textShadow: HOOK_SHADOW }}
            >
              {hook}
            </div>
          ) : null}
        </div>
      ) : null}
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="m-0 flex-1 text-lg font-semibold">{title || UNTITLED_IDEA}</h2>
          <HelpButton label={BOARD_HELP_ARIA}>{BOARD_HELP_TEXT}</HelpButton>
        </div>
        {about ? (
          <>
            {compact ? null : <div className="text-xs font-semibold text-ed-accent">{BOARD_ABOUT_LABEL}</div>}
            <p className={`m-0 text-sm ${compact ? "text-ed-muted" : ""}`}>{about}</p>
          </>
        ) : null}
        {chips.length > 0 ? (
          <ul aria-label="Thông tin chung" className="m-0 flex list-none flex-wrap gap-1.5 p-0">
            {chips.map((chip) => (
              <li key={chip.key} className="rounded-full border border-ed-line bg-ed-sub px-2.5 py-0.5 text-xs text-ed-muted">
                <span className="text-ed-accent">{chip.label}</span> {chip.value}
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    </div>
  );
}
