"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { getConcepts, getTimelines, type ConceptOut, type TimelineSummary } from "@/lib/api";
import { type FriendlyMessage } from "@/lib/labels";
import { staffError } from "./staffError";
import { IDEAS_LOAD_FAILED_TEXT } from "./createText";

export interface IdeaItem {
  concept: ConceptOut;
  /** Kịch bản đã viết cho ý tưởng này (nếu có, trong danh sách chính). */
  timeline?: TimelineSummary;
}

/** Số ý tưởng mới nhất hiện ở cột trái (máy chủ có thể giữ nhiều hơn rất nhiều). */
export const MAX_IDEAS_SHOWN = 30;

/** Ý tưởng còn dùng được, mới nhất trước; bỏ ý bị loại và ý đã cất. */
export function pickIdeas(concepts: readonly ConceptOut[], timelines: readonly TimelineSummary[]): IdeaItem[] {
  return concepts
    .filter((concept) => concept.status !== "rejected" && concept.status !== "archived")
    .sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at) || (a.id < b.id ? 1 : -1))
    .slice(0, MAX_IDEAS_SHOWN)
    .map((concept) => ({ concept, timeline: timelines.find((item) => item.concept_id === concept.id) }));
}

export interface UseIdeas {
  items: IdeaItem[];
  loading: boolean;
  error: FriendlyMessage | null;
  reload: () => Promise<IdeaItem[]>;
}

/** Danh sách ý tưởng của màn Tạo video: đọc `GET /concepts` và kịch bản đã có. */
export function useIdeas(): UseIdeas {
  const [items, setItems] = useState<IdeaItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<FriendlyMessage | null>(null);
  const aliveRef = useRef(true);

  const reload = useCallback(async (): Promise<IdeaItem[]> => {
    try {
      const [concepts, page] = await Promise.all([getConcepts(), getTimelines({ limit: 200 })]);
      const next = pickIdeas(concepts ?? [], page?.items ?? []);
      if (aliveRef.current) {
        setItems(next);
        setError(null);
      }
      return next;
    } catch (err) {
      if (aliveRef.current) setError(staffError(err, IDEAS_LOAD_FAILED_TEXT));
      return [];
    } finally {
      if (aliveRef.current) setLoading(false);
    }
  }, []);

  useEffect(() => {
    aliveRef.current = true;
    void reload();
    return () => {
      aliveRef.current = false;
    };
  }, [reload]);

  return { items, loading, error, reload };
}
