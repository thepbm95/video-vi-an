import { expect } from "vitest";
import { findBannedWords } from "@/lib/labels";

/** What a person can read: text plus placeholder/title/aria-label, minus "Cài đặt > Nâng cao". */
export function visibleText(root: HTMLElement): string {
  const clone = root.cloneNode(true) as HTMLElement;
  clone.querySelectorAll("[data-advanced]").forEach((node) => node.remove());
  const attributes = Array.from(clone.querySelectorAll("[placeholder], [title], [aria-label]")).flatMap((el) =>
    ["placeholder", "title", "aria-label"].map((name) => el.getAttribute(name) ?? "")
  );
  return [clone.textContent ?? "", ...attributes].join("\n");
}

export function expectNoBannedWords(root: HTMLElement): void {
  expect(findBannedWords(visibleText(root))).toEqual([]);
}
