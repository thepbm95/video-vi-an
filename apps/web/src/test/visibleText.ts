import { fireEvent } from "@testing-library/react";
import { expect } from "vitest";
import { findBannedWords, TECHNICAL_CODE } from "@/lib/labels";

/** What a person can read: text plus placeholder/title/aria-label, minus "Cài đặt > Nâng cao". */
export function visibleText(root: HTMLElement): string {
  const clone = root.cloneNode(true) as HTMLElement;
  clone.querySelectorAll("[data-advanced]").forEach((node) => node.remove());
  const attributes = Array.from(clone.querySelectorAll("[placeholder], [title], [aria-label]")).flatMap((el) =>
    ["placeholder", "title", "aria-label"].map((name) => el.getAttribute(name) ?? "")
  );
  return [clone.textContent ?? "", ...attributes].join("\n");
}

/** Opens every closed "?" help button under `root` so its text is on screen; returns how many it opened. */
export function openAllHelp(root: HTMLElement): number {
  const closedButtons = () =>
    Array.from(root.querySelectorAll<HTMLButtonElement>('button[aria-expanded="false"]')).filter((button) => button.textContent?.trim() === "?");
  let opened = 0;
  // a "?" can sit inside text another "?" reveals, so repeat a few rounds
  for (let round = 0; round < 5 && closedButtons().length > 0; round += 1) {
    const closed = closedButtons();
    for (const button of closed) fireEvent.click(button);
    opened += closed.length;
  }
  return opened;
}

export function expectNoBannedWords(root: HTMLElement): void {
  expect(findBannedWords(visibleText(root))).toEqual([]);
}

/** No snake_case code (keep_source_audio, food_close_up, platform_ok...) in what a person can read. */
export function expectNoTechnicalCode(root: HTMLElement): void {
  expect(visibleText(root).match(new RegExp(TECHNICAL_CODE.source, "g")) ?? []).toEqual([]);
}
