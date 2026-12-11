import type { ConceptOut, TimelineSummary } from "@/lib/api";
import { humanizeIdeaText } from "@/lib/labels";

// Pure helpers behind the idea cards of the Ideas page: summary split, fixed numbers, status
// chips, filter/search/sort. No fetching and no React here, so they are cheap to test.

export interface IdeaLike {
  concept: ConceptOut;
  timeline?: TimelineSummary;
  // The script of this idea that is in the kho. Only set when the idea has no script in the library.
  archivedTimeline?: TimelineSummary;
}

// An idea with no script in the library. One whose only script is in the kho is not "chưa có kịch bản".
export function isUnscripted(item: IdeaLike): boolean {
  return !item.timeline && !item.archivedTimeline;
}

export type ScriptState = "scripted" | "scripting" | "none";
export type IdeaFilter = "all" | "scripted" | "unscripted";

export interface ParsedSummary {
  title: string;
  hook: string | null;
  body: string;
}

const HOOK_LINE = /^hook\s*:\s*(.*)$/i;

// ConceptOut.summary is "title\nHook: ...\nsummary": the first line is the title, a line starting
// with "Hook:" is the hook, every other line is the summary text. The AI writes some codes into it
// ("(keep_source_audio=false)", "Cultural_hook (0–3s)"): humanizeIdeaText turns them into staff words.
export function parseIdeaSummary(summary: string): ParsedSummary {
  const lines = (summary || "")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line.length > 0);
  if (lines.length === 0) return { title: "", hook: null, body: "" };

  const [title, ...rest] = lines;
  let hook: string | null = null;
  const body: string[] = [];
  for (const line of rest) {
    const match = HOOK_LINE.exec(line);
    if (match && hook === null) {
      hook = match[1].trim() || null;
    } else {
      body.push(line);
    }
  }
  return {
    title: humanizeIdeaText(title),
    hook: hook === null ? null : humanizeIdeaText(hook),
    body: humanizeIdeaText(body.join("\n")),
  };
}

// Fixed number of an idea: by creation time, oldest = #1, newest = the largest number. Ties are
// broken by id so the number never changes between loads, filters or sort orders.
export function numberIdeas(concepts: ConceptOut[]): Map<string, number> {
  const sorted = [...concepts].sort((a, b) => {
    const diff = Date.parse(a.created_at) - Date.parse(b.created_at);
    if (diff !== 0 && !Number.isNaN(diff)) return diff;
    return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
  });
  return new Map(sorted.map((concept, index) => [concept.id, index + 1]));
}

export function scriptState(item: IdeaLike, scriptingNow: boolean): ScriptState {
  if (item.timeline) return "scripted";
  if (scriptingNow || item.concept.status === "scripting") return "scripting";
  return "none";
}

// Lower-case, no diacritics, so "pho bo" finds "Phở Bò".
export function normalizeText(text: string): string {
  return text
    .normalize("NFD")
    .replace(/[̀-ͯ]/g, "")
    .replace(/đ/g, "d")
    .replace(/Đ/g, "d")
    .toLowerCase();
}

// Searches the idea's title and hook, and the title/hook of its script when it has one.
export function matchesQuery(item: IdeaLike, query: string): boolean {
  const needle = normalizeText(query.trim());
  if (!needle) return true;
  const parsed = parseIdeaSummary(item.concept.summary);
  const haystack = normalizeText(
    [parsed.title, parsed.hook, item.timeline?.title, item.timeline?.hook]
      .filter((part): part is string => Boolean(part))
      .join("\n")
  );
  return haystack.includes(needle);
}

// Counts for the filter bar. An idea being scripted right now counts as "chưa có kịch bản".
export function countByFilter(items: IdeaLike[]): Record<IdeaFilter, number> {
  const scripted = items.filter((item) => item.timeline).length;
  return { all: items.length, scripted, unscripted: items.filter(isUnscripted).length };
}

// Vietnam has no daylight saving: local time is always UTC+7.
const VN_OFFSET_MS = 7 * 60 * 60 * 1000;
const pad = (n: number) => String(n).padStart(2, "0");

function vnParts(createdAt: string | number | Date) {
  const shifted = new Date(new Date(createdAt).getTime() + VN_OFFSET_MS);
  return {
    year: shifted.getUTCFullYear(),
    month: shifted.getUTCMonth() + 1,
    day: shifted.getUTCDate(),
    hour: shifted.getUTCHours(),
    minute: shifted.getUTCMinutes(),
    weekday: shifted.getUTCDay(),
  };
}

// "05/11 17:23" in Vietnam time, from the UTC created_at.
export function formatStamp(createdAt: string): string {
  const p = vnParts(createdAt);
  return `${pad(p.day)}/${pad(p.month)} ${pad(p.hour)}:${pad(p.minute)}`;
}

// Calendar day in Vietnam time, "yyyy-mm-dd" (sorts as text).
export function dayKey(createdAt: string | number | Date): string {
  const p = vnParts(createdAt);
  return `${p.year}-${pad(p.month)}-${pad(p.day)}`;
}

const WEEKDAYS = ["Chủ nhật", "Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm", "Thứ Sáu", "Thứ Bảy"];

function dayLabel(key: string, createdAt: string, now: Date): string {
  const p = vnParts(createdAt);
  const date = `${pad(p.day)}/${pad(p.month)}/${p.year}`;
  const today = dayKey(now);
  const yesterday = dayKey(new Date(now.getTime() - 24 * 60 * 60 * 1000));
  if (key === today) return `Hôm nay · ${date}`;
  if (key === yesterday) return `Hôm qua · ${date}`;
  return `${WEEKDAYS[p.weekday]}, ${date}`;
}

export interface DayGroup<T extends IdeaLike> {
  key: string;
  // "Hôm nay · 05/11/2026 (n)"
  heading: string;
  items: T[];
}

// Groups an already arranged list by Vietnam calendar day. Order is kept as given: the groups
// appear in the order their first item appears. `now` is passed in so "Hôm nay" is testable.
export function groupByDay<T extends IdeaLike>(items: T[], now: Date): DayGroup<T>[] {
  const groups: DayGroup<T>[] = [];
  const byKey = new Map<string, { group: DayGroup<T>; label: string }>();
  for (const item of items) {
    const key = dayKey(item.concept.created_at);
    let entry = byKey.get(key);
    if (!entry) {
      const group: DayGroup<T> = { key, heading: "", items: [] };
      entry = { group, label: dayLabel(key, item.concept.created_at, now) };
      byKey.set(key, entry);
      groups.push(group);
    }
    entry.group.items.push(item);
  }
  for (const { group, label } of byKey.values()) {
    group.heading = `${label} (${group.items.length})`;
  }
  return groups;
}

// Filter, search, then sort: newest day first; inside a day the ideas with a script come first,
// then newest first. (The script-first rule never reorders across days.)
export function arrangeIdeas<T extends IdeaLike>(
  items: T[],
  filter: IdeaFilter,
  query: string
): T[] {
  return items
    .filter((item) => {
      if (filter === "scripted" && !item.timeline) return false;
      if (filter === "unscripted" && !isUnscripted(item)) return false;
      return matchesQuery(item, query);
    })
    .sort((a, b) => {
      const dayA = dayKey(a.concept.created_at);
      const dayB = dayKey(b.concept.created_at);
      if (dayA !== dayB) return dayA < dayB ? 1 : -1;
      const groupDiff = Number(Boolean(b.timeline)) - Number(Boolean(a.timeline));
      if (groupDiff !== 0) return groupDiff;
      const timeDiff = Date.parse(b.concept.created_at) - Date.parse(a.concept.created_at);
      if (timeDiff !== 0 && !Number.isNaN(timeDiff)) return timeDiff;
      return a.concept.id < b.concept.id ? -1 : 1;
    });
}

// ---- Priority sections: built videos first, then the owner's picks, then everything else ----

export type SectionKey = "rendered" | "featured" | "other" | "unscripted";

// A script counts as "đã dựng" once a render exists for it (render_id or a render_status).
export function isRendered(timeline: TimelineSummary | undefined | null): boolean {
  if (!timeline) return false;
  return Boolean(timeline.render_id) || Boolean(timeline.render_status);
}

// Rendered beats featured: a picked script that has a video lives in "Đã dựng video".
export function ideaSection(item: IdeaLike): SectionKey {
  const { timeline } = item;
  if (isUnscripted(item)) return "unscripted";
  // Only a script in the kho: it is not "chưa có kịch bản", so it sits with the other scripts.
  if (!timeline) return "other";
  if (isRendered(timeline)) return "rendered";
  if (timeline.featured) return "featured";
  return "other";
}

export interface IdeaSection<T extends IdeaLike> {
  key: SectionKey;
  // "Đã dựng video (n)"
  title: string;
  items: T[];
  // Only "other" and "unscripted" are grouped by day; the first two sections stay flat.
  dayGroups: DayGroup<T>[] | null;
}

const SECTION_ORDER: [SectionKey, string][] = [
  ["rendered", "Đã dựng video"],
  ["featured", "Kịch bản được chọn"],
  ["other", "Kịch bản khác"],
  ["unscripted", "Ý tưởng chưa có kịch bản"],
];

function scriptStamp(item: IdeaLike): number {
  const stamp = Date.parse(item.timeline?.created_at ?? item.concept.created_at);
  return Number.isNaN(stamp) ? 0 : stamp;
}

function newestScriptFirst(a: IdeaLike, b: IdeaLike): number {
  const diff = scriptStamp(b) - scriptStamp(a);
  if (diff !== 0) return diff;
  return a.concept.id < b.concept.id ? -1 : 1;
}

// Filter + search, split into the four priority sections (empty ones are dropped).
export function arrangeSections<T extends IdeaLike>(
  items: T[],
  filter: IdeaFilter,
  query: string,
  now: Date
): IdeaSection<T>[] {
  const arranged = arrangeIdeas(items, filter, query);
  const sections: IdeaSection<T>[] = [];
  for (const [key, label] of SECTION_ORDER) {
    const members = arranged.filter((item) => ideaSection(item) === key);
    if (members.length === 0) continue;
    const flat = key === "rendered" || key === "featured";
    const ordered = flat ? [...members].sort(newestScriptFirst) : members;
    sections.push({
      key,
      title: `${label} (${members.length})`,
      items: ordered,
      dayGroups: flat ? null : groupByDay(ordered, now),
    });
  }
  return sections;
}
