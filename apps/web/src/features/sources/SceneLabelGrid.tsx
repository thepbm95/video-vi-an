"use client";

import React, { useMemo, useRef, useState } from "react";
import { getMediaUrl, type DishSceneOut, type MenuItemOut } from "@/lib/api";
import DishPicker from "./DishPicker";
import { MAX_DISHES } from "./dishLabelModel";

type Choice =
  | { mode: "unset" }
  | { mode: "inherit" }
  | { mode: "set"; dishes: string[]; noDish: boolean };

export interface SceneSaveItem {
  scene_id: string;
  dishes: string[];
  no_dish: boolean;
}

export interface SceneLabelGridProps {
  caption: string;
  scenes: readonly DishSceneOut[];
  /** Dishes offered on every scene: the ones the owner picked for the clip. */
  candidates: readonly string[];
  menu: readonly MenuItemOut[];
  busy: boolean;
  error: string | null;
  /** The server said the clip text names another dish; a second, explicit save is needed. */
  conflict: string | null;
  onSave: (save: { items: SceneSaveItem[]; clearIds: string[]; override: boolean }) => void;
  onCancel: () => void;
}

const BTN = "px-3 py-1.5 rounded-xl border text-sm font-semibold disabled:opacity-[0.48]";
const OFF = "bg-slate-800 border-slate-700 text-slate-200";
const ON = "bg-orange-600 border-orange-500 text-white";

function formatTime(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function initialChoices(scenes: readonly DishSceneOut[]): Record<string, Choice> {
  const out: Record<string, Choice> = {};
  for (const s of scenes) {
    if (s.origin === "scene" && s.label) out[s.scene_id] = { mode: "set", dishes: [...s.label.dishes], noDish: s.label.no_dish };
    else if (s.origin === "clip") out[s.scene_id] = { mode: "inherit" };
    else out[s.scene_id] = { mode: "unset" };
  }
  return out;
}

function choiceKey(choices: Record<string, Choice>): string {
  return JSON.stringify(choices);
}

export default function SceneLabelGrid({ caption, scenes, candidates, menu, busy, error, conflict, onSave, onCancel }: SceneLabelGridProps) {
  const [choices, setChoices] = useState(() => initialChoices(scenes));
  const [extra, setExtra] = useState<string[]>([]);
  const initial = useRef(initialChoices(scenes));
  const key = choiceKey(choices);
  // Remember which choices the server objected to: only those, unchanged, may be saved a second time.
  const objection = useRef<{ message: string | null; key: string }>({ message: null, key });
  if (objection.current.message !== conflict) objection.current = { message: conflict, key };

  const originalScene = useMemo(() => new Set(scenes.filter((s) => s.origin === "scene").map((s) => s.scene_id)), [scenes]);

  const offered = (scene: DishSceneOut): string[] => {
    const all = [...candidates, ...scene.suggestions.map((s) => s.dish), ...extra];
    const chosen = choices[scene.scene_id];
    if (chosen?.mode === "set") all.push(...chosen.dishes);
    return Array.from(new Set(all));
  };

  const toggleDish = (scene: DishSceneOut, dish: string) =>
    setChoices((prev) => {
      const cur = prev[scene.scene_id];
      const dishes = cur?.mode === "set" ? cur.dishes : [];
      const next = dishes.includes(dish) ? dishes.filter((d) => d !== dish) : [...dishes, dish].slice(0, MAX_DISHES);
      if (next.length === 0) {
        return { ...prev, [scene.scene_id]: originalScene.has(scene.scene_id) ? { mode: "inherit" } : { mode: "unset" } };
      }
      return { ...prev, [scene.scene_id]: { mode: "set", dishes: next, noDish: false } };
    });

  const setNoDish = (scene: DishSceneOut) =>
    setChoices((prev) => ({ ...prev, [scene.scene_id]: { mode: "set", dishes: [], noDish: true } }));
  const setInherit = (scene: DishSceneOut) => setChoices((prev) => ({ ...prev, [scene.scene_id]: { mode: "inherit" } }));

  const items: SceneSaveItem[] = [];
  const clearIds: string[] = [];
  for (const scene of scenes) {
    const c = choices[scene.scene_id];
    if (c?.mode === "set") items.push({ scene_id: scene.scene_id, dishes: c.noDish ? [] : c.dishes, no_dish: c.noDish });
    else if (c?.mode === "inherit" && originalScene.has(scene.scene_id)) clearIds.push(scene.scene_id);
  }
  const override = conflict !== null && objection.current.key === key;
  const nothing = items.length === 0 && clearIds.length === 0;

  return (
    <section aria-label="Gắn món cho từng cảnh" className="space-y-3 p-4 rounded-xl bg-slate-950 border border-slate-700">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h3 className="text-sm font-bold text-white">{`Gắn món cho từng cảnh của clip ${caption}`}</h3>
        <button type="button" onClick={onCancel} className={`${BTN} ${OFF}`} aria-label={`Đóng, chưa lưu gì cho clip ${caption}`}>
          Đóng
        </button>
      </div>
      <p className="text-xs text-slate-400">
        Chọn món cho từng cảnh. Cảnh nào chưa chọn sẽ để nguyên. Phím Esc để đóng.
      </p>
      <ul className="space-y-3">
        {scenes.map((scene, index) => {
          const n = index + 1;
          const c = choices[scene.scene_id] ?? { mode: "unset" };
          const pressedDishes = c.mode === "set" ? c.dishes : [];
          return (
            <li key={scene.scene_id} className="flex gap-3 p-3 rounded-xl bg-slate-900 border border-slate-800">
              <div className="flex gap-2 shrink-0">
                {scene.keyframe_urls.slice(0, 2).map((url, i) => (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img
                    key={url + i}
                    src={getMediaUrl(url)}
                    alt={`Cảnh ${n} của clip ${caption}`}
                    className="w-28 aspect-[9/16] object-cover rounded-lg bg-slate-800"
                  />
                ))}
              </div>
              <div className="flex-1 space-y-2 min-w-0">
                <p className="text-xs text-slate-400">
                  {`Cảnh ${n} · ${formatTime(scene.start_ms)}–${formatTime(scene.end_ms)}`}
                  {c.mode === "inherit" && " · đang theo clip"}
                  {c.mode === "set" && originalScene.has(scene.scene_id) && " · đã gắn riêng"}
                </p>
                {scene.text && <p className="text-sm text-slate-300 break-words">{scene.text}</p>}
                {scene.text_dishes.length > 0 && (
                  <p className="text-xs text-amber-300">{`Chữ trên cảnh ghi: ${scene.text_dishes.join(", ")}`}</p>
                )}
                <div className="flex flex-wrap gap-2">
                  {offered(scene).map((dish) => (
                    <button
                      key={dish}
                      type="button"
                      disabled={busy}
                      aria-pressed={pressedDishes.includes(dish)}
                      aria-label={`Cảnh ${n}: ${dish}`}
                      onClick={() => toggleDish(scene, dish)}
                      className={`${BTN} ${pressedDishes.includes(dish) ? ON : OFF}`}
                    >
                      {dish}
                    </button>
                  ))}
                  <button
                    type="button"
                    disabled={busy}
                    aria-pressed={c.mode === "set" && c.noDish}
                    aria-label={`Cảnh ${n}: không phải món ăn`}
                    onClick={() => setNoDish(scene)}
                    className={`${BTN} ${c.mode === "set" && c.noDish ? ON : OFF}`}
                  >
                    Không phải món ăn
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    aria-pressed={c.mode === "inherit"}
                    aria-label={`Cảnh ${n}: theo clip`}
                    onClick={() => setInherit(scene)}
                    className={`${BTN} ${c.mode === "inherit" ? ON : OFF}`}
                  >
                    Theo clip
                  </button>
                </div>
              </div>
            </li>
          );
        })}
      </ul>
      <div className="space-y-1">
        <p className="text-xs text-slate-400">Thêm món khác để chọn cho các cảnh:</p>
        <DishPicker
          menu={menu}
          selected={extra}
          onChange={setExtra}
          label={`Thêm món khác cho các cảnh của clip ${caption}`}
          disabled={busy}
        />
      </div>
      {error && (
        <p role="alert" className="text-sm text-red-300">
          {error}
        </p>
      )}
      {conflict && (
        <p role="alert" className="text-sm text-amber-300">
          {conflict}
        </p>
      )}
      <div className="flex gap-2">
        <button
          type="button"
          disabled={busy || nothing}
          onClick={() => onSave({ items, clearIds, override })}
          className="px-4 py-2 rounded-xl bg-orange-600 text-white text-sm font-bold disabled:bg-slate-800 disabled:text-slate-500"
        >
          {override ? "Vẫn lưu cả clip" : "Lưu cả clip"}
        </button>
      </div>
    </section>
  );
}
