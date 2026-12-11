"use client";

import React from "react";
import { CREATE_STEPS, STEP_LABELS, type CreateStep } from "./createUrl";

const MARKS = ["①", "②", "③", "④"];

export interface StepBarProps {
  current: CreateStep;
  reachable: CreateStep[];
  onSelect: (step: CreateStep) => void;
}

export default function StepBar({ current, reachable, onSelect }: StepBarProps) {
  return (
    <nav aria-label="Các bước tạo video">
      <ol className="grid grid-cols-2 sm:grid-cols-4 gap-2">
        {CREATE_STEPS.map((step, index) => {
          const isCurrent = step === current;
          const enabled = !isCurrent && reachable.includes(step);
          return (
            <li key={step}>
              <button
                type="button"
                aria-current={isCurrent ? "step" : undefined}
                disabled={!enabled}
                onClick={() => onSelect(step)}
                className={`w-full px-3 py-2 rounded-xl text-sm font-semibold border transition-colors ${
                  isCurrent
                    ? "bg-orange-600 border-orange-500 text-white"
                    : enabled
                      ? "bg-slate-800 border-slate-700 text-slate-200 hover:bg-slate-700"
                      : "bg-slate-900 border-slate-800 text-slate-500 cursor-not-allowed"
                }`}
              >
                {`${MARKS[index]} ${STEP_LABELS[step]}`}
              </button>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
