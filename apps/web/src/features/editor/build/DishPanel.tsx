"use client";

import { useState } from "react";
import type { FriendlyMessage } from "@/lib/labels";
import { dishCounts, type DishItem } from "./buildModel";
import {
  DISH_EMPTY,
  DISH_FROZEN_APPROVED_HINT,
  DISH_FROZEN_HINT,
  DISH_HINT,
  DISH_LIST_ARIA,
  DISH_SAVE_LABEL,
  DISH_TAG_OK,
  DISH_TAG_OTHER,
  DISH_TAG_TICK,
  DISH_TAG_UNKNOWN,
  DISH_TITLE,
  DISH_UNKNOWN_PLACEHOLDER,
  REBUILD_NOTICE,
  dishCheckAria,
  dishCountLabel,
  dishNameAria,
} from "./buildText";
import { BTN_SMALL, FOCUS, H2, INPUT, MUTED, NOTICE_WARN, PANEL, TAG_OK, TAG_WARN } from "./buildStyle";

export interface DishPanelProps {
  items: readonly DishItem[];
  /** Video đang dựng, chờ duyệt hoặc đã duyệt: máy chủ không cho đổi. */
  frozen: boolean;
  /** Đang gửi một thay đổi lên máy chủ. */
  busy: boolean;
  error: FriendlyMessage | null;
  /** Tên món vừa đổi hoặc món vừa xác nhận làm đổi chữ trên video đã dựng. */
  needsRebuild: boolean;
  /** Vì sao chưa dựng lại được (món chưa xác nhận, menu...), nói ngay dưới lời nhắc. */
  rebuildBlockers?: readonly string[];
  onTick: (item: DishItem) => void;
  onRename: (item: DishItem, name: string) => void;
}

function DishRow({ item, position, frozen, busy, onTick, onRename }: { item: DishItem; position: number; frozen: boolean; busy: boolean } & Pick<DishPanelProps, "onTick" | "onRename">) {
  const [draft, setDraft] = useState(item.name);
  const changed = draft.trim() !== item.name;
  const unclear = item.state !== "confirmed";
  const tag =
    item.state === "confirmed" ? (
      <span className={TAG_OK}>{DISH_TAG_OK}</span>
    ) : (
      <span className={TAG_WARN}>{item.state === "unknown" ? DISH_TAG_UNKNOWN : item.isDish ? DISH_TAG_TICK : DISH_TAG_OTHER}</span>
    );
  const save = () => {
    if (!frozen && !busy && changed && draft.trim()) onRename(item, draft.trim());
  };
  return (
    <li
      data-testid="dish-item"
      data-state={item.state}
      className={`flex items-center gap-2 rounded-[10px] border px-2.5 py-2 ${unclear ? "border-ed-warn/40 bg-ed-warn/[0.06]" : "border-ed-line bg-ed-sub"}`}
    >
      <input
        type="checkbox"
        aria-label={dishCheckAria(item.name)}
        checked={item.state === "confirmed"}
        disabled={frozen || busy || item.state !== "needs_tick" || changed}
        onChange={() => onTick(item)}
        className={`h-[17px] w-[17px] flex-none cursor-pointer accent-ed-accent disabled:cursor-not-allowed ${FOCUS}`}
      />
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <div className="flex items-center gap-1.5">
          <input
            type="text"
            aria-label={dishNameAria(position)}
            value={draft}
            maxLength={item.isDish ? 120 : 300}
            placeholder={DISH_UNKNOWN_PLACEHOLDER}
            disabled={frozen || busy}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") save();
            }}
            className={`${INPUT} h-[30px]`}
          />
          {changed && draft.trim() ? (
            <button type="button" onClick={save} disabled={frozen || busy} className={BTN_SMALL}>
              {DISH_SAVE_LABEL}
            </button>
          ) : null}
        </div>
        <div className="flex items-center justify-between gap-2 text-xs text-ed-muted">
          <span className="min-w-0 truncate">{item.isDish && item.text !== item.name ? item.text : ""}</span>
          {tag}
        </div>
      </div>
    </li>
  );
}

/** Cột trái, khối trên: các món nêu trong video để chủ tick hoặc sửa tên. Món chưa rõ không có tên trên video. */
export default function DishPanel({ items, frozen, busy, error, needsRebuild, rebuildBlockers = [], onTick, onRename, approved = false }: DishPanelProps & { approved?: boolean }) {
  const counts = dishCounts(items);
  return (
    <section aria-label={DISH_TITLE} className={PANEL}>
      <div className="flex items-center justify-between gap-2">
        <h2 className={H2}>{DISH_TITLE}</h2>
        {counts.total > 0 ? <span className={counts.unclear > 0 ? TAG_WARN : TAG_OK}>{dishCountLabel(counts.clear, counts.total)}</span> : null}
      </div>
      <p className={`m-0 ${MUTED}`}>{DISH_HINT}</p>
      {items.length === 0 ? (
        <p className={`m-0 ${MUTED}`}>{DISH_EMPTY}</p>
      ) : (
        <ul aria-label={DISH_LIST_ARIA} className="m-0 flex max-h-[250px] min-h-0 list-none flex-col gap-1.5 overflow-y-auto p-0 pr-0.5">
          {items.map((item, position) => (
            <DishRow key={`${item.index}:${item.name}`} item={item} position={position + 1} frozen={frozen} busy={busy} onTick={onTick} onRename={onRename} />
          ))}
        </ul>
      )}
      {frozen && items.length > 0 ? <p className={`m-0 ${MUTED}`}>{approved ? DISH_FROZEN_APPROVED_HINT : DISH_FROZEN_HINT}</p> : null}
      {error ? (
        <p role="alert" className="m-0 text-xs text-ed-bad">
          {error.text}
        </p>
      ) : null}
      {needsRebuild ? (
        <div role="status" data-testid="rebuild-notice" className={`flex flex-col gap-1.5 ${NOTICE_WARN}`}>
          <span>{REBUILD_NOTICE}</span>
          {rebuildBlockers.length > 0 ? (
            <ul className="m-0 list-disc pl-4 text-xs text-ed-warn">
              {rebuildBlockers.map((reason) => (
                <li key={reason}>{reason}</li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
