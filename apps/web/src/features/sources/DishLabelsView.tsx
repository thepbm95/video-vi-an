"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Search } from "lucide-react";
import {
  ApiError,
  clearClipDish,
  clearSceneDish,
  confirmClipDish,
  confirmClipScenes,
  getDishClipDetail,
  getDishClips,
  getDishLabelSummary,
  getMenuItems,
  type DishClipOut,
  type DishLabelResult,
  type DishLabelSummary,
  type MenuItemOut,
} from "@/lib/api";
import { MENU_SETTINGS_HREF, friendlyError } from "@/lib/labels";
import ClipRow from "./ClipRow";
import type { SceneSaveItem } from "./SceneLabelGrid";
import {
  CHOOSE_HINT,
  EMPTY_FILTER_TEXT,
  EMPTY_UI,
  FILTERS,
  LOAD_FAILED_TEXT,
  MAX_DISHES,
  SAVE_FAILED_TEXT,
  affectedText,
  draftKey,
  initialDraft,
  type Draft,
  type RowUi,
  type StatusFilter,
} from "./dishLabelModel";

const PAGE_SIZE = 25;
const NO_MENU_TEXT = "Chưa có menu đã duyệt nên chưa xác nhận món được. Hãy nhập và duyệt menu trước.";
const MENU_FAILED_TEXT = "Chưa tải được menu món nên chưa chọn món khác được. Tải lại trang để thử lại.";
const SHORTCUTS = "Phím tắt: Enter xác nhận · 1–9 chọn gợi ý · n không phải món ăn · / gõ tìm món · e gắn từng cảnh · u hoàn tác · ↑ ↓ đổi clip";

type LoadState = "loading" | "ready" | "nomenu" | "error";
type UndoEntry = { kind: "clip"; id: string } | { kind: "scenes"; id: string; sceneIds: string[] };

function messageOf(err: unknown): string {
  return err instanceof ApiError ? friendlyError(err, SAVE_FAILED_TEXT).text : SAVE_FAILED_TEXT;
}

function isCode(err: unknown, code: string): boolean {
  return err instanceof ApiError && err.code === code;
}

const isNotDone = (c: DishClipOut) => c.status !== "done";

export default function DishLabelsView() {
  const [menu, setMenu] = useState<MenuItemOut[]>([]);
  const [menuFailed, setMenuFailed] = useState(false);
  const [summary, setSummary] = useState<DishLabelSummary | null>(null);
  const [filter, setFilter] = useState<StatusFilter>("all");
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<DishClipOut[]>([]);
  const [hasMore, setHasMore] = useState(false);
  const [loadState, setLoadState] = useState<LoadState>("loading");
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [ui, setUi] = useState<Record<string, RowUi>>({});
  const [focusedId, setFocusedId] = useState<string | null>(null);

  const els = useRef(new Map<string, HTMLLIElement>());
  const pendingFocus = useRef<string | null>(null);
  const undoStack = useRef<UndoEntry[]>([]);
  const requestId = useRef(0);
  const latest = useRef({ rows, drafts, ui, focusedId, loadState, filter, q, hasMore, loadingMore });
  latest.current = { rows, drafts, ui, focusedId, loadState, filter, q, hasMore, loadingMore };

  /* ---------- loading ---------- */

  const refreshSummary = useCallback(async () => {
    try {
      setSummary(await getDishLabelSummary());
    } catch (err) {
      if (isCode(err, "brand_menu_missing")) setLoadState("nomenu");
    }
  }, []);

  const loadFirst = useCallback(async (status: StatusFilter, query: string) => {
    const id = ++requestId.current;
    setLoadState("loading");
    try {
      const page = await getDishClips({ status, q: query, limit: PAGE_SIZE, offset: 0 });
      if (id !== requestId.current) return;
      setRows(page.items);
      setDrafts(Object.fromEntries(page.items.map((c) => [c.source_id, initialDraft(c)])));
      setUi({});
      setMoreError(null);
      setHasMore(page.items.length > 0 && page.items.length < page.total);
      setFocusedId((page.items.find(isNotDone) ?? page.items[0])?.source_id ?? null);
      setLoadState("ready");
    } catch (err) {
      if (id !== requestId.current) return;
      setLoadState(isCode(err, "brand_menu_missing") ? "nomenu" : "error");
    }
  }, []);

  const loadMore = useCallback(async (): Promise<DishClipOut[]> => {
    const L = latest.current;
    if (L.loadingMore) return [];
    // Rows confirmed in this session have left the filtered list on the server: skip only what still matches.
    const offset = L.filter === "all" ? L.rows.length : L.rows.filter((r) => r.status === L.filter).length;
    const id = requestId.current;
    setLoadingMore(true);
    setMoreError(null);
    try {
      const page = await getDishClips({ status: L.filter, q: L.q, limit: PAGE_SIZE, offset });
      if (id !== requestId.current) return [];
      const known = new Set(latest.current.rows.map((r) => r.source_id));
      const fresh = page.items.filter((c) => !known.has(c.source_id));
      setRows((prev) => [...prev, ...fresh]);
      setDrafts((prev) => ({ ...Object.fromEntries(fresh.map((c) => [c.source_id, initialDraft(c)])), ...prev }));
      setHasMore(page.items.length > 0 && offset + page.items.length < page.total);
      return fresh;
    } catch (err) {
      setMoreError(messageOf(err));
      return [];
    } finally {
      setLoadingMore(false);
    }
  }, []);

  useEffect(() => {
    let alive = true;
    getMenuItems()
      .then((items) => alive && setMenu(items.filter((i) => i.status === "verified")))
      .catch(() => alive && setMenuFailed(true));
    void refreshSummary();
    return () => {
      alive = false;
    };
  }, [refreshSummary]);

  useEffect(() => {
    const timer = setTimeout(() => setQ(search.trim()), 300);
    return () => clearTimeout(timer);
  }, [search]);

  useEffect(() => {
    void loadFirst(filter, q);
  }, [filter, q, loadFirst]);

  /* ---------- small state helpers ---------- */

  const patchUi = (id: string, patch: Partial<RowUi>) =>
    setUi((prev) => ({ ...prev, [id]: { ...(prev[id] ?? EMPTY_UI), ...patch } }));

  const applyClip = (clip: DishClipOut) => {
    setRows((prev) => prev.map((r) => (r.source_id === clip.source_id ? clip : r)));
    setDrafts((prev) => ({ ...prev, [clip.source_id]: initialDraft(clip) }));
  };

  const focusRow = (id: string, dom = false) => {
    setFocusedId(id);
    if (!dom) return;
    const el = els.current.get(id);
    if (el) el.focus();
    else pendingFocus.current = id;
  };

  useEffect(() => {
    const id = pendingFocus.current;
    const el = id ? els.current.get(id) : undefined;
    if (id && el) {
      pendingFocus.current = null;
      el.focus();
    }
  });

  const changeDraft = (id: string, next: Draft) => {
    setDrafts((prev) => ({ ...prev, [id]: next }));
    patchUi(id, { conflict: null, conflictKey: null, hint: null, error: null });
  };

  /** After a save: the next clip that still needs an answer, loading the next page when this one ran out. */
  const advance = async (fromId: string, current: DishClipOut[]) => {
    const at = current.findIndex((r) => r.source_id === fromId);
    const next = current.slice(at + 1).find(isNotDone);
    if (next) return focusRow(next.source_id, true);
    if (latest.current.hasMore) {
      const fresh = await loadMore();
      const target = fresh.find(isNotDone) ?? fresh[0];
      if (target) focusRow(target.source_id, true);
      return;
    }
    const earlier = current.slice(0, at).find(isNotDone);
    if (earlier) focusRow(earlier.source_id, true);
  };

  /* ---------- actions on a row ---------- */

  const confirmRow = async (id: string) => {
    const L = latest.current;
    const draft = L.drafts[id];
    const state = L.ui[id] ?? EMPTY_UI;
    if (!draft || state.busy) return;
    if (!draft.noDish && draft.dishes.length === 0) return patchUi(id, { hint: CHOOSE_HINT });
    if (draft.dishes.length > 1) return void openGrid(id);
    const override = state.conflict !== null && state.conflictKey === draftKey(draft);
    patchUi(id, { busy: true, error: null, hint: null });
    try {
      const res = await confirmClipDish(id, { dishes: draft.noDish ? [] : draft.dishes, no_dish: draft.noDish, override_text: override });
      applyClip(res.clip);
      patchUi(id, { busy: false, conflict: null, conflictKey: null, notice: affectedText(res.affected_drafts) });
      undoStack.current.push({ kind: "clip", id });
      void refreshSummary();
      void advance(id, latest.current.rows.map((r) => (r.source_id === id ? res.clip : r)));
    } catch (err) {
      if (isCode(err, "dish_label_text_conflict")) {
        patchUi(id, { busy: false, conflict: messageOf(err), conflictKey: draftKey(draft), error: null });
      } else {
        patchUi(id, { busy: false, error: messageOf(err), conflict: null, conflictKey: null });
      }
    }
  };

  const openGrid = async (id: string) => {
    const state = latest.current.ui[id] ?? EMPTY_UI;
    if (state.grid || state.busy) return;
    patchUi(id, { hint: null, grid: { loading: true, error: null, scenes: [], conflict: null } });
    try {
      const detail = await getDishClipDetail(id);
      patchUi(id, { grid: { loading: false, error: null, scenes: detail.scenes, conflict: null } });
    } catch (err) {
      patchUi(id, { grid: { loading: false, error: messageOf(err), scenes: [], conflict: null } });
    }
  };

  const closeGrid = (id: string) => {
    patchUi(id, { grid: null });
    focusRow(id, true);
  };

  const saveGrid = async (id: string, save: { items: SceneSaveItem[]; clearIds: string[]; override: boolean }) => {
    const state = latest.current.ui[id] ?? EMPTY_UI;
    if (state.busy || !state.grid) return;
    const grid = state.grid;
    patchUi(id, { busy: true, grid: { ...grid, error: null } });
    let res: DishLabelResult | null = null;
    let affected = 0;
    try {
      if (save.items.length > 0) {
        res = await confirmClipScenes(id, { items: save.items, override_text: save.override });
        affected += res.affected_drafts;
      }
      for (const sceneId of save.clearIds) {
        res = await clearSceneDish(sceneId);
        affected += res.affected_drafts;
      }
    } catch (err) {
      const conflict = isCode(err, "dish_label_text_conflict");
      patchUi(id, {
        busy: false,
        grid: { ...grid, error: conflict ? null : messageOf(err), conflict: conflict ? messageOf(err) : null },
      });
      return;
    }
    if (!res) return patchUi(id, { busy: false });
    applyClip(res.clip);
    patchUi(id, { busy: false, grid: null, hint: null, error: null, conflict: null, conflictKey: null, notice: affectedText(affected) });
    if (save.items.length > 0) undoStack.current.push({ kind: "scenes", id, sceneIds: save.items.map((i) => i.scene_id) });
    void refreshSummary();
    focusRow(id, true);
    if (res.clip.status === "done") void advance(id, latest.current.rows.map((r) => (r.source_id === id ? res!.clip : r)));
  };

  const undoLast = async () => {
    const entry = undoStack.current.pop();
    if (!entry) return;
    patchUi(entry.id, { busy: true, error: null, notice: null });
    let affected = 0;
    try {
      let res: DishLabelResult | null = null;
      if (entry.kind === "clip") {
        res = await clearClipDish(entry.id);
        affected = res.affected_drafts;
      } else {
        for (const sceneId of entry.sceneIds) {
          res = await clearSceneDish(sceneId);
          affected += res.affected_drafts;
        }
      }
      if (res) applyClip(res.clip);
      patchUi(entry.id, { busy: false, conflict: null, conflictKey: null, notice: affectedText(affected) });
      void refreshSummary();
    } catch (err) {
      undoStack.current.push(entry);
      patchUi(entry.id, { busy: false, error: messageOf(err) });
    }
    focusRow(entry.id, true);
  };

  const toggleSuggestion = (id: string, dish: string) => {
    const draft = latest.current.drafts[id];
    if (!draft) return;
    const has = draft.dishes.includes(dish);
    const dishes = has ? draft.dishes.filter((d) => d !== dish) : [...draft.dishes, dish].slice(0, MAX_DISHES);
    changeDraft(id, { dishes, noDish: false });
  };

  const toggleNoDish = (id: string) => {
    const draft = latest.current.drafts[id];
    if (draft) changeDraft(id, { dishes: [], noDish: !draft.noDish });
  };

  const skip = (id: string) => void advance(id, latest.current.rows);

  const move = (delta: number) => {
    const { rows: list, focusedId: current } = latest.current;
    if (list.length === 0) return;
    const at = list.findIndex((r) => r.source_id === current);
    const next = list[Math.min(list.length - 1, Math.max(0, at + delta))];
    focusRow(next.source_id, true);
  };

  /* ---------- keyboard ---------- */

  const handleKey = (e: KeyboardEvent) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const target = e.target instanceof HTMLElement ? e.target : null;
    if (target && (["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName) || target.isContentEditable)) return;
    const L = latest.current;
    const id = L.focusedId;
    if (L.loadState !== "ready" || !id) return;
    if (L.ui[id]?.grid) {
      if (e.key === "Escape") closeGrid(id);
      return;
    }
    const onButton = target?.tagName === "BUTTON" || target?.tagName === "A";
    if (e.key === "Enter") {
      if (onButton) return;
      e.preventDefault();
      void confirmRow(id);
    } else if (e.key === "ArrowDown" || e.key === "j") {
      e.preventDefault();
      move(1);
    } else if (e.key === "ArrowUp" || e.key === "k") {
      e.preventDefault();
      move(-1);
    } else if (e.key === "n") {
      toggleNoDish(id);
    } else if (e.key === "e") {
      void openGrid(id);
    } else if (e.key === "u") {
      void undoLast();
    } else if (e.key === "/") {
      e.preventDefault();
      els.current.get(id)?.querySelector<HTMLInputElement>('input[role="combobox"]')?.focus();
    } else if (/^[1-9]$/.test(e.key)) {
      const dish = L.rows.find((r) => r.source_id === id)?.suggestions[Number(e.key) - 1]?.dish;
      if (dish) changeDraft(id, { dishes: [dish], noDish: false });
    }
  };
  const keyRef = useRef(handleKey);
  keyRef.current = handleKey;
  useEffect(() => {
    const listener = (e: KeyboardEvent) => keyRef.current(e);
    document.addEventListener("keydown", listener);
    return () => document.removeEventListener("keydown", listener);
  }, []);

  /* ---------- render ---------- */

  if (loadState === "nomenu") {
    return (
      <div role="alert" className="space-y-3 p-5 rounded-2xl bg-amber-500/10 border border-amber-500/30">
        <p className="text-sm text-amber-200">{NO_MENU_TEXT}</p>
        <Link href={MENU_SETTINGS_HREF} className="inline-block px-4 py-2 rounded-xl bg-orange-600 text-white text-sm font-bold">
          Mở Cài đặt &gt; Menu món
        </Link>
      </div>
    );
  }

  const remaining = summary ? summary.clips_todo + summary.clips_partial : 0;
  const percent = summary && summary.clips_total > 0 ? Math.round((summary.clips_done / summary.clips_total) * 100) : 0;
  const count = (key: StatusFilter): string => {
    if (!summary) return "";
    const n = { all: summary.clips_total, todo: summary.clips_todo, partial: summary.clips_partial, reconfirm: summary.clips_reconfirm, done: summary.clips_done }[key];
    return ` · ${n}`;
  };
  const allDone = rows.length > 0 && rows.every((r) => r.status === "done");

  return (
    <div className="space-y-4">
      {summary && (
        <section aria-label="Tiến độ xác nhận món" className="space-y-2 p-4 rounded-2xl bg-slate-900 border border-slate-800">
          <p className="text-sm font-bold text-white">
            <span>{`Đã xác nhận ${summary.clips_done}/${summary.clips_total}`}</span>
            {" · "}
            <span>{`Còn ${remaining}`}</span>
            {" · "}
            <span className={summary.clips_reconfirm > 0 ? "text-amber-300" : undefined}>{`Cần xác nhận lại ${summary.clips_reconfirm}`}</span>
          </p>
          <div className="h-2 rounded-full bg-slate-800 overflow-hidden" aria-hidden="true">
            <div className="h-full bg-emerald-500" style={{ width: `${percent}%` }} />
          </div>
          {summary.ai_clips > 0 && (
            <p className="text-xs text-slate-400">{`${summary.ai_clips} clip do AI tạo không cần xác nhận món.`}</p>
          )}
          {summary.orphaned_labels > 0 && (
            <p className="text-sm text-amber-300">{`${summary.orphaned_labels} nhãn thuộc món đã đổi tên hoặc bỏ khỏi menu. Chọn mục “Cần xác nhận lại” để xác nhận lại.`}</p>
          )}
        </section>
      )}

      <div className="flex flex-wrap items-center gap-2">
        {FILTERS.map((f) => (
          <button
            key={f.key}
            type="button"
            aria-pressed={filter === f.key}
            onClick={() => setFilter(f.key)}
            className={`px-3.5 py-2 rounded-xl text-sm font-semibold border ${
              filter === f.key ? "bg-orange-600 border-orange-500 text-white" : "bg-slate-800 border-slate-700 text-slate-200"
            }`}
          >
            {f.label + count(f.key)}
          </button>
        ))}
        <div className="relative ml-auto">
          <Search className="w-4 h-4 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" aria-hidden="true" />
          <input
            type="search"
            aria-label="Tìm clip theo tên tệp"
            placeholder="Tìm theo tên tệp (không cần dấu)"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="pl-9 pr-3 py-2 w-72 rounded-xl bg-slate-950 border border-slate-700 text-sm text-white placeholder:text-slate-500 focus:outline-none focus:border-orange-500"
          />
        </div>
      </div>

      <p className="text-xs text-slate-400">{SHORTCUTS}</p>
      {menuFailed && (
        <p role="alert" className="text-sm text-red-300">
          {MENU_FAILED_TEXT}
        </p>
      )}

      {loadState === "loading" && (
        <div data-testid="dish-skeleton" aria-busy="true" aria-label="Đang tải clip" className="space-y-4">
          {[0, 1].map((i) => (
            <div key={i} className="p-4 rounded-2xl bg-slate-900 border border-slate-800 space-y-3 animate-pulse">
              <div className="flex gap-2 overflow-hidden">
                {[0, 1, 2, 3].map((j) => (
                  <div key={j} className="w-44 aspect-[9/16] shrink-0 rounded-xl bg-slate-800" />
                ))}
              </div>
              <div className="h-4 w-1/3 rounded bg-slate-800" />
            </div>
          ))}
        </div>
      )}

      {loadState === "error" && (
        <div role="alert" className="space-y-2 p-4 rounded-2xl bg-red-500/10 border border-red-500/30">
          <p className="text-sm text-red-200">{LOAD_FAILED_TEXT}</p>
          <button type="button" onClick={() => void loadFirst(filter, q)} className="px-4 py-2 rounded-xl bg-slate-800 text-white text-sm font-semibold">
            Thử lại
          </button>
        </div>
      )}

      {loadState === "ready" && rows.length === 0 && <p className="text-sm text-slate-300">{EMPTY_FILTER_TEXT}</p>}

      {loadState === "ready" && rows.length > 0 && (
        <ul aria-label="Danh sách clip" className="space-y-4">
          {rows.map((clip) => {
            const id = clip.source_id;
            return (
              <ClipRow
                key={id}
                clip={clip}
                ui={ui[id] ?? EMPTY_UI}
                draft={drafts[id] ?? { dishes: [], noDish: false }}
                menu={menu}
                focused={focusedId === id}
                setEl={(el) => {
                  if (el) els.current.set(id, el);
                  else els.current.delete(id);
                }}
                onFocusRow={() => setFocusedId(id)}
                onDishesChange={(dishes) => changeDraft(id, { dishes, noDish: dishes.length === 0 ? (drafts[id]?.noDish ?? false) : false })}
                onToggleSuggestion={(dish) => toggleSuggestion(id, dish)}
                onToggleNoDish={() => toggleNoDish(id)}
                onConfirm={() => void confirmRow(id)}
                onSkip={() => skip(id)}
                onOpenGrid={() => void openGrid(id)}
                onCloseGrid={() => closeGrid(id)}
                onSaveGrid={(save) => void saveGrid(id, save)}
                onLeavePicker={() => focusRow(id, true)}
              />
            );
          })}
        </ul>
      )}

      {loadState === "ready" && rows.length > 0 && (
        <div className="space-y-2">
          {allDone && hasMore && <p className="text-sm font-semibold text-emerald-300">Đã xong trang này</p>}
          {moreError && (
            <p role="alert" className="text-sm text-red-300">
              {moreError}
            </p>
          )}
          {hasMore ? (
            <button
              type="button"
              disabled={loadingMore}
              onClick={() => void loadMore()}
              className="px-4 py-2 rounded-xl bg-slate-800 border border-slate-700 text-white text-sm font-semibold disabled:text-slate-500"
            >
              {loadingMore ? "Đang tải…" : "Xem thêm clip"}
            </button>
          ) : (
            <p className="text-xs text-slate-500">Đã hết clip ở mục này.</p>
          )}
        </div>
      )}
    </div>
  );
}
