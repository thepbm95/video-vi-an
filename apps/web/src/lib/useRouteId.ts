"use client";

import { usePathname } from "next/navigation";

/**
 * Extracts the dynamic route ID from the browser's current URL path.
 *
 * In Next.js static export (`output: 'export'`), dynamic routes like `/reviews/[id]`
 * are pre-rendered only with placeholder build params (e.g. `{ id: "preview" }`).
 * When served by a SPA host or FastAPI, requests to `/reviews/<real-id>/` serve that
 * placeholder HTML, so the client-side component must extract the real ID from `usePathname()`.
 *
 * @param fallbackId Optional fallback ID (e.g. build-time param or default)
 * @returns Decoded final non-empty path segment, or fallbackId
 */
export function useRouteId(fallbackId?: string): string {
  const rawPathname = usePathname();
  const pathname = rawPathname || "";

  // Remove query string and hash, then strip trailing slashes
  const clean = pathname.split("?")[0].split("#")[0].replace(/\/+$/, "");
  const segments = clean ? clean.split("/") : [];
  const lastSegment = segments.length > 0 ? segments[segments.length - 1] : "";

  if (lastSegment && lastSegment !== "preview") {
    try {
      const decoded = decodeURIComponent(lastSegment).trim();
      if (decoded && !decoded.includes("/")) {
        return decoded;
      }
    } catch {
      if (!lastSegment.includes("/")) {
        return lastSegment.trim();
      }
    }
  }

  return fallbackId || lastSegment || "";
}
