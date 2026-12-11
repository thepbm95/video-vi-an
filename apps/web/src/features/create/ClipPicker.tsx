"use client";

import React, { useEffect, useRef, useState } from "react";
import { getSources, type SourceOut } from "@/lib/api";
import {
  CLIP_LIST_EMPTY_TEXT,
  CLIP_LIST_FAILED_TEXT,
  CLIP_LIST_LOADING_TEXT,
  CLIP_LIST_NO_MATCH_TEXT,
  UNNAMED_CLIP_LABEL,
} from "@/lib/labels";
import { formatStamp } from "./ideaCards";
import type { PickedClip } from "./SourcePicker";

export const MAX_PICKED = 50;
export const NEW_CLIP_DAYS = 14;
const SEARCH_DELAY_MS = 250;

export function clipName(source: SourceOut): string {
  return source.caption?.trim() || UNNAMED_CLIP_LABEL;
}

export interface ClipPickerProps {
  initial: PickedClip[];
  onDone: (clips: PickedClip[]) => void;
  onCancel: () => void;
}

export default function ClipPicker({ initial, onDone, onCancel }: ClipPickerProps) {
  const [query, setQuery] = useState("");
  const [onlyNew, setOnlyNew] = useState(false);
  const [reload, setReload] = useState(0);
  const [items, setItems] = useState<SourceOut[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [picked, setPicked] = useState<PickedClip[]>(initial);
  const searchBox = useRef<HTMLInputElement>(null);

  useEffect(() => searchBox.current?.focus(), []);

  // The dialog sits inside the step ① form: Enter on a box must not submit it (that would start
  // the idea generation). Buttons keep Enter (they are type="button"). Escape closes like Huỷ.
  // Tab / Shift+Tab go round inside the dialog only (it is modal).
  const onKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Enter" && !(event.target instanceof HTMLButtonElement)) event.preventDefault();
    if (event.key === "Tab") {
      const focusable = Array.from(
        event.currentTarget.querySelectorAll<HTMLElement>("input:not([disabled]), button:not([disabled])")
      );
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const edge = event.shiftKey ? first : last;
      if (edge && document.activeElement === edge) {
        event.preventDefault();
        (event.shiftKey ? last : first).focus();
      }
    }
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      onCancel();
    }
  };

  useEffect(() => {
    let alive = true;
    const text = query.trim();
    const timer = window.setTimeout(
      () => {
        getSources({ ready: true, limit: 200, ...(text ? { q: text } : {}), ...(onlyNew ? { newWithinDays: NEW_CLIP_DAYS } : {}) })
          .then((page) => {
            if (!alive) return;
            setItems(page.items);
            setFailed(false);
          })
          .catch(() => {
            if (alive) setFailed(true);
          });
      },
      text ? SEARCH_DELAY_MS : 0
    );
    return () => {
      alive = false;
      window.clearTimeout(timer);
    };
  }, [query, onlyNew, reload]);

  const isPicked = (id: string) => picked.some((clip) => clip.id === id);
  const full = picked.length >= MAX_PICKED;
  const toggle = (source: SourceOut) =>
    setPicked((current) =>
      current.some((clip) => clip.id === source.id)
        ? current.filter((clip) => clip.id !== source.id)
        : current.length >= MAX_PICKED
          ? current
          : [...current, { id: source.id, name: clipName(source) }]
    );

  return (
    <div className="fixed inset-0 z-[60] bg-black/70 flex items-end sm:items-center justify-center sm:p-4">
      <div role="dialog" aria-modal="true" aria-label="Tự chọn clip" onKeyDown={onKeyDown} className="w-full sm:max-w-lg max-h-[90vh] flex flex-col rounded-t-2xl sm:rounded-2xl bg-slate-900 border border-slate-800">
        <div className="p-4 space-y-3 border-b border-slate-800">
          <h3 className="text-base font-bold text-white">Tự chọn clip</h3>
          <label className="block text-xs text-slate-400">
            Tìm theo tên
            <input
              ref={searchBox}
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              className="mt-1 w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-white text-sm"
            />
          </label>
          <label className="flex items-center gap-2 text-sm text-slate-200">
            <input type="checkbox" checked={onlyNew} onChange={(e) => setOnlyNew(e.target.checked)} />
            Chỉ clip mới trong {NEW_CLIP_DAYS} ngày
          </label>
        </div>

        <div className="flex-1 overflow-y-auto p-4">
          {failed && (
            <div className="space-y-2">
              <p role="alert" className="text-sm text-red-400">
                {CLIP_LIST_FAILED_TEXT}
              </p>
              <button type="button" onClick={() => setReload((n) => n + 1)} className="px-3 py-1.5 rounded-xl bg-slate-800 text-white text-xs font-semibold">
                Thử lại
              </button>
            </div>
          )}
          {!failed && items === null && <p className="text-sm text-slate-400">{CLIP_LIST_LOADING_TEXT}</p>}
          {!failed && items !== null && items.length === 0 && (
            <p className="text-sm text-slate-300">
              {query.trim() || onlyNew ? CLIP_LIST_NO_MATCH_TEXT : CLIP_LIST_EMPTY_TEXT}
            </p>
          )}
          {/* After a failed reload the old list is hidden: it no longer matches the search. */}
          <ul className="space-y-2">
            {(failed ? [] : (items ?? [])).map((source) => {
              const name = clipName(source);
              const checked = isPicked(source.id);
              return (
                <li key={source.id} className="flex items-center gap-3 p-2 rounded-xl bg-slate-950 border border-slate-800">
                  <label className="flex flex-1 items-center gap-3 text-sm text-white min-w-0">
                    <input type="checkbox" checked={checked} disabled={!checked && full} onChange={() => toggle(source)} />
                    {source.thumbnail_url ? (
                      /* eslint-disable-next-line @next/next/no-img-element */
                      <img src={source.thumbnail_url} alt="" className="w-12 h-16 object-cover rounded-lg bg-slate-800" />
                    ) : (
                      <span aria-hidden className="w-12 h-16 rounded-lg bg-slate-800" />
                    )}
                    <span className="truncate">{name}</span>
                  </label>
                  <span className="text-[11px] text-slate-400 whitespace-nowrap">
                    {`Nhập ${formatStamp(source.created_at)} · ${source.scene_count ?? 0} cảnh`}
                  </span>
                </li>
              );
            })}
          </ul>
        </div>

        <div className="p-4 flex flex-col sm:flex-row sm:items-center gap-2 border-t border-slate-800">
          <p className="text-sm text-slate-200 sm:mr-auto">
            {`Đã chọn ${picked.length} clip${full ? ` · tối đa ${MAX_PICKED} clip` : ""}`}
          </p>
          <button type="button" onClick={onCancel} className="w-full sm:w-auto px-4 py-2 rounded-xl bg-slate-800 text-white text-sm font-semibold">
            Huỷ
          </button>
          <button type="button" onClick={() => onDone(picked)} className="w-full sm:w-auto px-4 py-2 rounded-xl bg-orange-600 hover:bg-orange-500 text-white text-sm font-bold">
            Xong
          </button>
        </div>
      </div>
    </div>
  );
}
