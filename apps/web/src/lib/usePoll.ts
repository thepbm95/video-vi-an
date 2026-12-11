"use client";

import { useCallback, useEffect, useRef, useState } from "react";

export interface PollState<T> {
  /** Last value read. Kept across restart() so the page does not flash back to "loading". */
  data: T | null;
  error: unknown;
  done: boolean;
  restart: () => void;
}

/**
 * Asks `fetcher` now, then `intervalMs` after each answer, until `isDone(value)`, an error, a new
 * `key` or unmount. Never two requests at once; nothing is asked while the tab is hidden
 * (`document.visibilityState`), and it asks at once when the tab is shown again.
 */
export function usePoll<T>(
  key: string | null,
  fetcher: () => Promise<T>,
  isDone: (value: T) => boolean,
  intervalMs = 4000
): PollState<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [done, setDone] = useState(false);
  const [round, setRound] = useState(0);
  const fetcherRef = useRef(fetcher);
  const isDoneRef = useRef(isDone);
  const keyRef = useRef<string | null>(null);

  useEffect(() => {
    fetcherRef.current = fetcher;
    isDoneRef.current = isDone;
  });

  useEffect(() => {
    if (keyRef.current !== key) {
      keyRef.current = key;
      setData(null);
    }
    setError(null);
    setDone(false);
    if (!key) return;

    let stopped = false;
    let inFlight = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const tick = async () => {
      timer = undefined;
      if (stopped || inFlight || document.visibilityState === "hidden") return;
      inFlight = true;
      let finished = false;
      try {
        const value = await fetcherRef.current();
        if (stopped) return;
        setData(value);
        finished = isDoneRef.current(value);
        if (finished) setDone(true);
      } catch (err) {
        if (stopped) return;
        setError(err);
        finished = true;
      } finally {
        inFlight = false;
      }
      if (finished) {
        stopped = true;
        return;
      }
      timer = setTimeout(() => void tick(), intervalMs);
    };

    const onVisibility = () => {
      if (document.visibilityState !== "visible" || stopped || inFlight) return;
      if (timer) clearTimeout(timer);
      void tick();
    };

    document.addEventListener("visibilitychange", onVisibility);
    void tick();
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [key, intervalMs, round]);

  const restart = useCallback(() => setRound((value) => value + 1), []);
  return { data, error, done, restart };
}
