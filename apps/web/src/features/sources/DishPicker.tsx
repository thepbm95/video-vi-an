"use client";

import React, { useId, useMemo, useState } from "react";
import { X } from "lucide-react";
import type { MenuItemOut } from "@/lib/api";
import { fold } from "@/lib/foldText";
import { MAX_DISHES } from "./dishLabelModel";

const MAX_OPTIONS = 8;

export interface DishPickerProps {
  menu: readonly MenuItemOut[];
  selected: readonly string[];
  onChange: (next: string[]) => void;
  /** Enter on an empty box: the row asks to be confirmed. */
  onSubmit?: () => void;
  /** Esc: leave the box. */
  onEscape?: () => void;
  /** Accessible name of the box; names the clip it belongs to. */
  label: string;
  placeholder?: string;
  disabled?: boolean;
  max?: number;
}

/** Menu names that match the typed words, with or without diacritics, by name or by another name of the dish. */
export function matchDishes(menu: readonly MenuItemOut[], query: string, selected: readonly string[]): string[] {
  const q = fold(query.trim());
  if (!q) return [];
  const starts: string[] = [];
  const contains: string[] = [];
  for (const item of menu) {
    if (selected.includes(item.canonical_name)) continue;
    const names = [item.canonical_name, ...item.aliases].map(fold);
    if (names.some((n) => n.startsWith(q))) starts.push(item.canonical_name);
    else if (names.some((n) => n.includes(q))) contains.push(item.canonical_name);
  }
  return [...starts, ...contains].slice(0, MAX_OPTIONS);
}

export default function DishPicker({
  menu,
  selected,
  onChange,
  onSubmit,
  onEscape,
  label,
  placeholder = "Gõ vài chữ để tìm món (không cần dấu)",
  disabled = false,
  max = MAX_DISHES,
}: DishPickerProps) {
  const uid = useId();
  const listId = `${uid}-list`;
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);

  const options = useMemo(() => matchDishes(menu, query, selected), [menu, query, selected]);
  const open = options.length > 0;
  const activeIndex = Math.min(active, Math.max(options.length - 1, 0));

  const add = (dish: string) => {
    if (selected.includes(dish) || selected.length >= max) return;
    onChange([...selected, dish]);
    setQuery("");
    setActive(0);
  };

  const onKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    switch (e.key) {
      case "ArrowDown":
        if (open) {
          e.preventDefault();
          setActive((activeIndex + 1) % options.length);
        }
        break;
      case "ArrowUp":
        if (open) {
          e.preventDefault();
          setActive((activeIndex - 1 + options.length) % options.length);
        }
        break;
      case "Enter":
        e.preventDefault();
        if (open) add(options[activeIndex]);
        else if (!query.trim()) onSubmit?.();
        break;
      case "Escape":
        e.preventDefault();
        setQuery("");
        setActive(0);
        onEscape?.();
        break;
      case "Backspace":
        if (!query && selected.length > 0) onChange(selected.slice(0, -1));
        break;
    }
  };

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        {selected.map((dish) => (
          <button
            key={dish}
            type="button"
            disabled={disabled}
            aria-label={`Gỡ món ${dish}`}
            onClick={() => onChange(selected.filter((d) => d !== dish))}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full bg-orange-600 text-white text-sm font-bold disabled:opacity-[0.48]"
          >
            {dish}
            <X className="w-3.5 h-3.5" aria-hidden="true" />
          </button>
        ))}
        <div className="relative flex-1 min-w-[16rem]">
          <input
            type="text"
            role="combobox"
            aria-label={label}
            aria-expanded={open}
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={open ? `${uid}-opt-${activeIndex}` : undefined}
            autoComplete="off"
            disabled={disabled}
            value={query}
            placeholder={placeholder}
            onChange={(e) => {
              setQuery(e.target.value);
              setActive(0);
            }}
            onKeyDown={onKeyDown}
            className="w-full px-3 py-2 rounded-xl bg-slate-950 border border-slate-700 text-sm text-white placeholder:text-slate-500 focus:outline-none focus:border-orange-500"
          />
          {open && (
            <ul
              id={listId}
              role="listbox"
              aria-label="Món khớp với chữ vừa gõ"
              className="absolute z-20 mt-1 w-full max-h-64 overflow-auto rounded-xl bg-slate-900 border border-slate-700 shadow-xl"
            >
              {options.map((dish, i) => (
                <li
                  key={dish}
                  id={`${uid}-opt-${i}`}
                  role="option"
                  aria-selected={i === activeIndex}
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => add(dish)}
                  onMouseEnter={() => setActive(i)}
                  className={`px-3 py-2 text-sm cursor-pointer ${
                    i === activeIndex ? "bg-orange-600 text-white" : "text-slate-200"
                  }`}
                >
                  {dish}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
      {query.trim() && !open && <p className="text-xs text-slate-400">Không thấy món nào khớp trong menu.</p>}
    </div>
  );
}
