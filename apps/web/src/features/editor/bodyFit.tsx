"use client";

/**
 * Chiều cao thân của màn biên tập (task U14-fit): EditorFrame đo khung `main "Nội dung màn con"` và đưa chiều cao RUỘT
 * (trừ đệm) cho màn con, để khung hình 9:16 co theo chiều cao còn lại thay vì cao hơn thân và bị dải cảnh che đáy.
 * Ngoài EditorFrame (hoặc chưa đo được, như trong jsdom) giá trị là null và màn con giữ cỡ cũ.
 */
import { createContext, useContext, useEffect, useState } from "react";

const BodyHeightContext = createContext<number | null>(null);

export const BodyHeightProvider = BodyHeightContext.Provider;

/** Chiều cao ruột của thân (px), hoặc null khi chưa đo. */
export const useBodyHeight = (): number | null => useContext(BodyHeightContext);

const px = (value: string): number => {
  const parsed = parseFloat(value);
  return Number.isFinite(parsed) ? parsed : 0;
};

/**
 * Đo chiều cao ruột của một phần tử và theo dõi khi nó đổi cỡ (đổi cỡ cửa sổ, thẻ hướng dẫn đóng/mở).
 * Dùng làm ref callback: `const [ref, height] = useContentHeight()`.
 */
export function useContentHeight(): [(element: HTMLElement | null) => void, number | null] {
  const [element, setElement] = useState<HTMLElement | null>(null);
  const [height, setHeight] = useState<number | null>(null);

  useEffect(() => {
    if (!element) return;
    const measure = () => {
      const style = window.getComputedStyle(element);
      const inner = element.clientHeight - px(style.paddingTop) - px(style.paddingBottom);
      setHeight(inner > 0 ? inner : null);
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, [element]);

  return [setElement, height];
}
