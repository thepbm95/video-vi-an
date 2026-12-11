"use client";

import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import type { SceneHitOut } from "@/lib/api";
import { insertScene, searchLibrary, type TimelineEditOut } from "./addSceneApi";
import { apiErrorText, middleKeyframe, usedSceneIds, verifiedDishesOf, type LineageClip } from "./addSceneModel";
import {
  KHO_ADDING,
  KHO_ADD_BUTTON,
  KHO_ADD_FAILED,
  KHO_DISH_HINT,
  KHO_DISH_LABEL,
  KHO_DISH_NONE,
  KHO_PICK_HINT,
  KHO_EMPTY,
  KHO_FAILED,
  KHO_HINT,
  KHO_RESULTS_ARIA,
  KHO_SEARCHING,
  KHO_SEARCH_BUTTON,
  KHO_SEARCH_LABEL,
  KHO_SEARCH_PLACEHOLDER,
  KHO_USED_LABEL,
  khoTileAria,
} from "./addSceneText";
import { BTN, BTN_PRIMARY, ERROR_LINE, FOCUS, INPUT, LABEL, NOTE_LINE } from "./addSceneStyles";

type Search = { status: "idle" | "loading" | "error" } | { status: "ready"; hits: SceneHitOut[] };

const seconds = (hit: SceneHitOut): string => (Math.max(0, hit.end_ms - hit.start_ms) / 1000).toFixed(1).replace(".", ",");

interface KhoTabProps {
  timelineId: string;
  clips: readonly LineageClip[];
  /** Vị trí chèn trong video (0 = đầu). */
  index: number;
  onInserted: (out: TimelineEditOut, sceneId: string, index: number) => void;
}

/**
 * Tab Kho: tìm cảnh thật của quán (`searchScenes`), chọn một thẻ rồi chèn bằng `PATCH .../edit` (insert_scene). Cảnh có món đã xác
 * minh (`verified_dishes`) thì cho chọn món trong danh sách đó và gửi `dish_name`; cảnh không có thì không gửi.
 */
export default function KhoTab({ timelineId, clips, index, onInserted }: KhoTabProps) {
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState<Search>({ status: "idle" });
  const [picked, setPicked] = useState<string | null>(null);
  /** Món chủ chọn cho từng cảnh (chuỗi rỗng = không ghi tên món). Chưa chọn: món đầu của danh sách món đã xác minh. */
  const [dishPick, setDishPick] = useState<Readonly<Record<string, string>>>({});
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const alive = useRef(true);
  const round = useRef(0);
  const used = useMemo(() => usedSceneIds(clips), [clips]);
  const pickedHit = search.status === "ready" && picked ? (search.hits.find((hit) => hit.scene_id === picked) ?? null) : null;
  // Danh sách món lấy từ kết quả tìm cảnh: chỉ món mà chữ trên chính clip đã xác minh. Không có thì không hỏi và không gửi tên món.
  const dishes = verifiedDishesOf(pickedHit);
  const dish = picked && dishes.length > 0 ? (picked in dishPick && (dishPick[picked] === "" || dishes.includes(dishPick[picked])) ? dishPick[picked] : dishes[0]) : "";

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const onSearch = (event: FormEvent) => {
    event.preventDefault();
    const text = query.trim();
    if (!text) return;
    const mine = ++round.current;
    setSearch({ status: "loading" });
    setPicked(null);
    setError(null);
    searchLibrary(text).then(
      (hits) => {
        if (alive.current && round.current === mine) setSearch({ status: "ready", hits });
      },
      () => {
        if (alive.current && round.current === mine) setSearch({ status: "error" });
      }
    );
  };

  const add = async () => {
    if (!picked || adding) return;
    setAdding(true);
    setError(null);
    try {
      const out = dish ? await insertScene(timelineId, picked, index, dish) : await insertScene(timelineId, picked, index);
      if (!alive.current) return;
      onInserted(out, picked, index);
    } catch (err) {
      if (alive.current) setError(apiErrorText(err, KHO_ADD_FAILED));
    } finally {
      if (alive.current) setAdding(false);
    }
  };

  return (
    <div className="flex flex-col gap-2.5">
      <form onSubmit={onSearch} className="flex flex-col gap-1.5">
        <label htmlFor="kho-query" className={LABEL}>
          {KHO_SEARCH_LABEL}
        </label>
        <div className="flex gap-2">
          <input
            id="kho-query"
            type="text"
            value={query}
            placeholder={KHO_SEARCH_PLACEHOLDER}
            onChange={(event) => setQuery(event.target.value)}
            className={INPUT}
          />
          <button type="submit" disabled={query.trim() === "" || search.status === "loading"} className={`flex-none whitespace-nowrap ${BTN}`}>
            {KHO_SEARCH_BUTTON}
          </button>
        </div>
      </form>

      {search.status === "idle" ? <p className={NOTE_LINE}>{KHO_HINT}</p> : null}
      {search.status === "loading" ? (
        <p role="status" className={NOTE_LINE}>
          {KHO_SEARCHING}
        </p>
      ) : null}
      {search.status === "error" ? (
        <p role="alert" className={ERROR_LINE}>
          {KHO_FAILED}
        </p>
      ) : null}
      {search.status === "ready" && search.hits.length === 0 ? <p className={NOTE_LINE}>{KHO_EMPTY}</p> : null}

      {search.status === "ready" && search.hits.length > 0 ? (
        <div className="flex items-center gap-2">
          <button type="button" disabled={!picked || adding} onClick={add} className={BTN_PRIMARY}>
            {adding ? KHO_ADDING : KHO_ADD_BUTTON}
          </button>
          {!picked && !adding ? <span className={NOTE_LINE}>{KHO_PICK_HINT}</span> : null}
        </div>
      ) : null}
      {dishes.length > 0 && picked ? (
        <div>
          <label htmlFor="kho-dish" className={LABEL}>
            {KHO_DISH_LABEL}
          </label>
          <select id="kho-dish" value={dish} onChange={(event) => setDishPick({ ...dishPick, [picked]: event.target.value })} className={INPUT}>
            {dishes.map((name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ))}
            <option value="">{KHO_DISH_NONE}</option>
          </select>
          <p className={`${NOTE_LINE} mt-1`}>{KHO_DISH_HINT}</p>
        </div>
      ) : null}
      {error ? (
        <p role="alert" className={ERROR_LINE}>
          {error}
        </p>
      ) : null}

      {search.status === "ready" && search.hits.length > 0 ? (
        <ul aria-label={KHO_RESULTS_ARIA} className="m-0 grid list-none grid-cols-3 gap-1.5 p-0">
          {search.hits.map((hit, position) => {
            const isUsed = used.has(hit.scene_id);
            const on = picked === hit.scene_id;
            const picture = middleKeyframe(hit.keyframe_urls);
            return (
              <li key={hit.scene_id}>
                <button
                  type="button"
                  aria-pressed={on}
                  aria-label={khoTileAria(position + 1, seconds(hit), isUsed)}
                  disabled={isUsed}
                  onClick={() => setPicked(on ? null : hit.scene_id)}
                  className={`block w-full rounded-lg border-2 bg-transparent p-[3px] text-left transition disabled:cursor-not-allowed disabled:opacity-[0.48] ${
                    on ? "border-ed-accent" : "border-transparent"
                  } ${FOCUS}`}
                >
                  {picture ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img src={picture} alt="" className="aspect-[9/16] w-full rounded-md bg-ed-sub object-cover" />
                  ) : (
                    <span aria-hidden="true" className="block aspect-[9/16] w-full rounded-md bg-ed-sub" />
                  )}
                  <span className="mt-0.5 block text-xs text-ed-muted">{isUsed ? KHO_USED_LABEL : `${seconds(hit)} giây`}</span>
                </button>
              </li>
            );
          })}
        </ul>
      ) : null}

    </div>
  );
}
