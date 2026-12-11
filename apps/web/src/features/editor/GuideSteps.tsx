"use client";

import type { GuideStep } from "./editorText";
import { GUIDE_ARIA } from "./editorText";

interface GuideStepsProps {
  steps: readonly GuideStep[];
  /** Bước đang làm, đếm từ 1. Bước nhỏ hơn hiện dấu ✓. */
  current: number;
  onStep?: (step: number) => void;
}

/** Dãy bước hướng dẫn ở thanh trên: bước đã xong hiện ✓, bước hiện tại sáng viền. */
export default function GuideSteps({ steps, current, onStep }: GuideStepsProps) {
  return (
    <ol aria-label={GUIDE_ARIA} className="m-0 flex list-none gap-1 p-0">
      {steps.map((step, index) => {
        const n = index + 1;
        const now = current === n;
        const done = current > n;
        return (
          <li key={step.label}>
            <button
              type="button"
              title={step.hint}
              aria-current={now ? "step" : undefined}
              onClick={() => onStep?.(n)}
              className={`flex min-h-8 items-center gap-1.5 rounded-full border py-0 pl-[3px] pr-2.5 text-xs transition hover:brightness-125 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent ${
                now
                  ? "border-ed-accent bg-ed-sel font-semibold text-ed-text"
                  : `border-ed-line bg-transparent ${done ? "text-ed-ok" : "text-ed-muted"}`
              }`}
            >
              <span
                aria-hidden="true"
                className={`inline-flex h-6 w-6 items-center justify-center rounded-full text-xs font-semibold ${
                  now ? "bg-ed-accent text-ed-bg" : done ? "bg-ed-ok/20 text-ed-ok" : "bg-ed-sub text-ed-muted"
                }`}
              >
                {done ? "✓" : String(n)}
              </span>
              {step.label}
            </button>
          </li>
        );
      })}
    </ol>
  );
}
