"use client";

import React from "react";
import { getMediaUrl, type DishClipOut, type MenuItemOut } from "@/lib/api";
import { UNNAMED_CLIP_LABEL } from "@/lib/labels";
import DishPicker from "./DishPicker";
import SceneLabelGrid, { type SceneSaveItem } from "./SceneLabelGrid";
import { reasonForLabel, sourceText, topSource, type Draft, type RowUi } from "./dishLabelModel";

export interface ClipRowProps {
  clip: DishClipOut;
  ui: RowUi;
  draft: Draft;
  menu: readonly MenuItemOut[];
  focused: boolean;
  setEl: (el: HTMLLIElement | null) => void;
  onFocusRow: () => void;
  onDishesChange: (dishes: string[]) => void;
  onToggleSuggestion: (dish: string) => void;
  onToggleNoDish: () => void;
  onConfirm: () => void;
  onSkip: () => void;
  onOpenGrid: () => void;
  onCloseGrid: () => void;
  onSaveGrid: (save: { items: SceneSaveItem[]; clearIds: string[]; override: boolean }) => void;
  onLeavePicker: () => void;
}

const STATUS_STYLE: Record<DishClipOut["status"], string> = {
  todo: "bg-slate-800 text-slate-200 border-slate-700",
  partial: "bg-blue-500/10 text-blue-300 border-blue-500/30",
  reconfirm: "bg-amber-500/15 text-amber-300 border-amber-500/40",
  done: "bg-emerald-500/10 text-emerald-300 border-emerald-500/30",
};

function statusText(clip: DishClipOut): string {
  switch (clip.status) {
    case "todo":
      return "Chưa xác nhận";
    case "partial":
      return `Đã gắn ${clip.scenes_labeled}/${clip.scene_count} cảnh`;
    case "reconfirm":
      return "Cần xác nhận lại";
    case "done":
      return "Đã xác nhận";
  }
}

function stamp(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString("vi-VN", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

const BTN = "px-4 py-2 rounded-xl border text-sm font-semibold disabled:opacity-[0.48]";

export default function ClipRow({
  clip,
  ui,
  draft,
  menu,
  focused,
  setEl,
  onFocusRow,
  onDishesChange,
  onToggleSuggestion,
  onToggleNoDish,
  onConfirm,
  onSkip,
  onOpenGrid,
  onCloseGrid,
  onSaveGrid,
  onLeavePicker,
}: ClipRowProps) {
  const caption = clip.caption || UNNAMED_CLIP_LABEL;
  const reason = reasonForLabel(clip.label);
  const attention = clip.status === "reconfirm" || reason !== null;
  const label = clip.label;
  const conflictDish = draft.dishes[0] ?? "";
  const asking = ui.conflict !== null;
  const signed = clip.status === "done" && label ? `bởi ${label.confirmed_by}, ${stamp(label.confirmed_at)}` : null;

  return (
    <li
      ref={setEl}
      tabIndex={-1}
      data-testid="clip-row"
      data-source-id={clip.source_id}
      data-focused={focused ? "true" : "false"}
      data-attention={attention ? "true" : "false"}
      aria-current={focused ? "true" : undefined}
      onFocus={onFocusRow}
      className={`p-4 rounded-2xl border space-y-3 outline-none ${
        focused ? "ring-2 ring-orange-500 border-orange-500" : attention ? "border-amber-500/50" : "border-slate-800"
      } ${attention ? "bg-amber-500/5" : "bg-slate-900"}`}
    >
      <div className="flex gap-2 overflow-x-auto pb-1">
        {clip.sample_frames.map((frame, i) => (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            key={frame.scene_id + i}
            src={getMediaUrl(frame.url)}
            alt={`Cảnh ${i + 1} của clip ${caption}`}
            loading="lazy"
            className="w-44 aspect-[9/16] shrink-0 object-cover rounded-xl bg-slate-800"
          />
        ))}
      </div>

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <span className={`px-2.5 py-0.5 rounded-full text-xs font-bold border ${STATUS_STYLE[clip.status]}`}>{statusText(clip)}</span>
        <span className="text-xs text-slate-400 break-all">{caption}</span>
        <span className="text-xs text-slate-500">{`${clip.scene_count} cảnh`}</span>
        {signed && <span className="text-xs text-slate-500">{signed}</span>}
      </div>

      {reason && <p className="text-sm font-semibold text-amber-300">{reason}</p>}
      {!reason && clip.status === "reconfirm" && (
        <p className="text-sm font-semibold text-amber-300">Có cảnh cần xác nhận lại. Bấm “Gắn từng cảnh” để xem.</p>
      )}
      {clip.text_dishes.length > 0 && (
        <p className="text-xs text-slate-300">{`Chữ trên clip ghi: ${clip.text_dishes.join(", ")}`}</p>
      )}

      {clip.suggestions.length > 0 && (
        <div className="flex flex-wrap gap-2" role="group" aria-label={`Gợi ý món cho clip ${caption}`}>
          {clip.suggestions.slice(0, 9).map((s, i) => {
            const on = draft.dishes.includes(s.dish);
            return (
              <button
                key={s.dish}
                type="button"
                disabled={ui.busy}
                aria-pressed={on}
                aria-label={`Chọn món ${s.dish} cho clip ${caption}`}
                title={s.snippet ? `Trên clip ghi: ${s.snippet}` : undefined}
                onClick={() => onToggleSuggestion(s.dish)}
                className={`flex items-center gap-2 px-3 py-1.5 rounded-xl border text-left disabled:opacity-[0.48] ${
                  on ? "bg-orange-600 border-orange-500 text-white" : "bg-slate-800 border-slate-700 text-slate-100"
                }`}
              >
                <span className="text-xs font-black opacity-70">{i + 1}</span>
                <span className="text-sm font-bold">{s.dish}</span>
                <span className="text-xs opacity-80">
                  {sourceText(topSource(s))}
                  {s.of > 1 ? ` · ${s.scenes}/${s.of} cảnh` : ""}
                </span>
              </button>
            );
          })}
        </div>
      )}

      <DishPicker
        menu={menu}
        selected={draft.dishes}
        onChange={onDishesChange}
        onSubmit={onConfirm}
        onEscape={onLeavePicker}
        label={`Chọn món cho clip ${caption}`}
        disabled={ui.busy}
      />

      {ui.hint && (
        <p role="status" className="text-sm text-amber-300">
          {ui.hint}
        </p>
      )}
      {ui.error && (
        <p role="alert" className="text-sm text-red-300">
          {ui.error}
        </p>
      )}
      {ui.conflict && (
        <p role="alert" className="text-sm text-amber-300">
          {ui.conflict}
        </p>
      )}
      {ui.notice && (
        <p role="status" className="text-sm text-amber-300">
          {ui.notice}
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={ui.busy}
          onClick={onConfirm}
          aria-label={asking ? `Vẫn xác nhận ${conflictDish} cho clip ${caption}` : `Xác nhận món cho clip ${caption}`}
          className={`${BTN} bg-orange-600 border-orange-500 text-white font-bold disabled:bg-slate-800 disabled:text-slate-500`}
        >
          {asking ? `Vẫn xác nhận ${conflictDish}` : ui.busy ? "Đang lưu…" : "Xác nhận (Enter)"}
        </button>
        <button
          type="button"
          disabled={ui.busy}
          aria-pressed={draft.noDish}
          aria-label={`Không phải món ăn: clip ${caption}`}
          onClick={onToggleNoDish}
          className={`${BTN} ${draft.noDish ? "bg-orange-600 border-orange-500 text-white" : "bg-slate-800 border-slate-700 text-slate-200"}`}
        >
          Không phải món ăn
        </button>
        <button
          type="button"
          disabled={ui.busy}
          aria-label={`Gắn từng cảnh của clip ${caption}`}
          onClick={onOpenGrid}
          className={`${BTN} bg-slate-800 border-slate-700 text-slate-200`}
        >
          Gắn từng cảnh
        </button>
        <button
          type="button"
          aria-label={`Bỏ qua clip ${caption}`}
          onClick={onSkip}
          className={`${BTN} bg-slate-800 border-slate-700 text-slate-300`}
        >
          Bỏ qua
        </button>
      </div>

      {ui.grid &&
        (ui.grid.loading ? (
          <p role="status" className="text-sm text-slate-400">
            Đang tải các cảnh…
          </p>
        ) : (
          <SceneLabelGrid
            caption={caption}
            scenes={ui.grid.scenes}
            candidates={draft.dishes}
            menu={menu}
            busy={ui.busy}
            error={ui.grid.error}
            conflict={ui.grid.conflict}
            onSave={onSaveGrid}
            onCancel={onCloseGrid}
          />
        ))}
    </li>
  );
}
