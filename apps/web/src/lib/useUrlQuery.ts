"use client";

import { useCallback, useMemo } from "react";
import { useSearchParams } from "next/navigation";

export interface UrlQuery {
  params: URLSearchParams;
  setQuery: (next: Record<string, string | null | undefined>, mode?: "push" | "replace") => void;
}

/**
 * The page query, read through Next's `useSearchParams` so it follows every navigation: a menu Link or
 * router.push to the same path with another query, Back/Forward, and `setQuery` itself.
 * A page using it must render its content inside <Suspense> (static export needs it for useSearchParams).
 * `setQuery` replaces the whole query string of the current path.
 */
export function useUrlQuery(): UrlQuery {
  const search = useSearchParams();
  const key = search.toString();
  const params = useMemo(() => new URLSearchParams(key), [key]);

  const setQuery = useCallback<UrlQuery["setQuery"]>((next, mode = "push") => {
    const fresh = new URLSearchParams();
    for (const [name, value] of Object.entries(next)) {
      if (value) fresh.set(name, value);
    }
    const qs = fresh.toString();
    const url = `${window.location.pathname}${qs ? `?${qs}` : ""}`;
    // Next syncs useSearchParams with history.pushState/replaceState, but skips writes whose state carries
    // its own `__NA` marker (as window.history.state does): pass no state, Next copies its internals over.
    if (mode === "replace") window.history.replaceState(null, "", url);
    else window.history.pushState(null, "", url);
  }, []);

  return { params, setQuery };
}
