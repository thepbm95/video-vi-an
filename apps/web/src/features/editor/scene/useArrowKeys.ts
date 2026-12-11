import { useEffect } from "react";

/** Ô nhập chữ: phím ← → ở đó là để dời con trỏ, không phải chuyển cảnh. */
const TEXT_FIELD = 'input:not([type="checkbox"]):not([type="button"]):not([type="radio"]), textarea, select, [contenteditable=""], [contenteditable="true"]';

/** Phím ← → chuyển cảnh trước/sau khi không đang gõ chữ và không giữ Ctrl, Alt, Shift, Meta. */
export function useArrowKeys(onPrevious: () => void, onNext: () => void, enabled = true): void {
  useEffect(() => {
    if (!enabled) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.ctrlKey || event.altKey || event.shiftKey || event.metaKey) return;
      if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
      if (event.target instanceof Element && event.target.closest(TEXT_FIELD)) return;
      event.preventDefault();
      if (event.key === "ArrowLeft") onPrevious();
      else onNext();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [onPrevious, onNext, enabled]);
}
