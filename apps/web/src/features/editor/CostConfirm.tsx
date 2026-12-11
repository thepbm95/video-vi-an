"use client";

import { useEffect, useRef, type KeyboardEvent } from "react";
import { COST_CONFIRM_NO, COST_CONFIRM_QUESTION, COST_CONFIRM_TITLE, costConfirmYes } from "./editorText";

interface CostConfirmProps {
  /** Số lượt sẽ tốn. */
  cost: number;
  question?: string;
  /** Chữ nút Đồng ý khi việc chưa trừ lượt ngay (mặc định "Đồng ý, dùng N lượt"). */
  yesLabel?: string;
  onConfirm: () => void;
  onCancel: () => void;
}

/** Hộp hỏi lại trước khi một việc tốn lượt (cảnh AI): tiêu điểm vào "Thôi", Esc để huỷ. */
export default function CostConfirm({ cost, question = COST_CONFIRM_QUESTION, yesLabel, onConfirm, onCancel }: CostConfirmProps) {
  const cancelRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    cancelRef.current?.focus();
  }, []);

  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key === "Escape") onCancel();
  };

  return (
    <div
      role="group"
      aria-label={COST_CONFIRM_TITLE}
      onKeyDown={onKeyDown}
      className="rounded-[10px] border border-ed-cost/50 bg-ed-sub px-3 py-2.5"
    >
      <p className="mb-1.5 text-xs text-ed-cost">{question}</p>
      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={onConfirm}
          className="min-h-9 rounded-[10px] border border-ed-primary bg-ed-primary px-3.5 text-[13px] font-semibold text-white transition hover:brightness-110 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent"
        >
          {yesLabel ?? costConfirmYes(cost)}
        </button>
        <button
          ref={cancelRef}
          type="button"
          onClick={onCancel}
          className="min-h-9 rounded-[10px] border border-ed-line2 bg-ed-sub px-3 text-[13px] font-medium text-ed-text transition hover:brightness-125 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent"
        >
          {COST_CONFIRM_NO}
        </button>
      </div>
    </div>
  );
}
