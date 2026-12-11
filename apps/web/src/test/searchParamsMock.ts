import { act, useMemo, useSyncExternalStore } from "react";

/**
 * Test stand-in for next/navigation's `useSearchParams`, behaving like the App Router (Next ≥ 14.1):
 * it follows Link / router navigations, Back/Forward (popstate) and `window.history.pushState` /
 * `replaceState` — except writes whose state carries Next's own `__NA` marker, which the router
 * treats as its own and does not sync (see next/dist/client/components/app-router.js).
 */
const listeners = new Set<() => void>();
let patched = false;

// Tests move the URL directly (also in afterEach while a view is still mounted): wrap the re-render in act.
const notify = () => {
  if (listeners.size === 0) return;
  act(() => listeners.forEach((listener) => listener()));
};

function patchHistory() {
  if (patched) return;
  patched = true;
  for (const name of ["pushState", "replaceState"] as const) {
    const original = window.history[name].bind(window.history);
    window.history[name] = (data: unknown, unused: string, url?: string | URL | null) => {
      original(data, unused, url);
      if (!(data && typeof data === "object" && "__NA" in data && (data as { __NA?: unknown }).__NA)) notify();
    };
  }
  window.addEventListener("popstate", notify);
}

const subscribe = (listener: () => void) => {
  patchHistory();
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
};

export function useSearchParams(): URLSearchParams {
  const search = useSyncExternalStore(
    subscribe,
    () => window.location.search,
    () => ""
  );
  return useMemo(() => new URLSearchParams(search), [search]);
}
