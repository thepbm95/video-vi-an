"use client";

import { useEffect, useState } from "react";

/** Còn nội dung chưa thấy ở dưới vùng cuộn (từ 3px trở lên). */
export const hasMoreBelow = (el: Pick<HTMLElement, "scrollHeight" | "scrollTop" | "clientHeight">): boolean =>
  el.scrollHeight - el.scrollTop - el.clientHeight > 2;

/**
 * Vùng cuộn của cột phải màn biên tập (U-polish vòng 3): báo còn nội dung phía dưới để gắn lớp `ed-more-below` (dải mờ mép dưới).
 * Dùng làm ref callback: `const [ref, more] = useMoreBelow<HTMLElement>()`. Theo dõi cuộn, đổi cỡ và đổi nội dung.
 */
export function useMoreBelow<T extends HTMLElement>(): [(element: T | null) => void, boolean] {
  const [element, setElement] = useState<T | null>(null);
  const [more, setMore] = useState(false);

  useEffect(() => {
    if (!element) return;
    const measure = () => setMore(hasMoreBelow(element));
    measure();
    element.addEventListener("scroll", measure, { passive: true });
    const resize = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    resize?.observe(element);
    const mutate = typeof MutationObserver === "undefined" ? null : new MutationObserver(measure);
    mutate?.observe(element, { childList: true, subtree: true, characterData: true });
    return () => {
      element.removeEventListener("scroll", measure);
      resize?.disconnect();
      mutate?.disconnect();
    };
  }, [element]);

  return [setElement, more];
}
