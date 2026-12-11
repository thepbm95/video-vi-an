"use client";

import { useEffect, useState } from "react";

/** Seconds since `since` (ISO time), ticking every second; 0 when there is nothing to time. */
export function useElapsedSeconds(since: string | null): number {
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    if (!since) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [since]);

  if (!since) return 0;
  const start = Date.parse(since);
  return Number.isNaN(start) ? 0 : Math.max(0, Math.floor((now - start) / 1000));
}
