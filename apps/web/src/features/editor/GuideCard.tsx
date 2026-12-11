"use client";

import { useState } from "react";
import { EDITOR_STEPS, EDITOR_STEP_HINTS } from "@/lib/labels";
import {
  GUIDE_CARD_ARIA,
  GUIDE_DONE_ARIA,
  GUIDE_DONE_LABEL,
  GUIDE_NEXT_ARIA,
  GUIDE_NEXT_LABEL,
  GUIDE_SKIP_ARIA,
  GUIDE_SKIP_LABEL,
  guideCardStep,
  markGuideSeen,
} from "./editorText";

const FOCUS = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent";

const TOTAL = EDITOR_STEPS.length;

/** Số bước 1..TOTAL thành chỉ số 0..TOTAL-1, kẹp vào khoảng. */
const toIndex = (guideStep: number) => Math.min(Math.max(Math.round(guideStep), 1), TOTAL) - 1;

interface GuideCardProps {
  /** Bước thật đang làm (1-3), tính từ trạng thái (guideStep trong editorModel). */
  guideStep?: number;
  /** Gọi khi người dùng bấm Bỏ qua hoặc Xong. Người cha tự tắt thẻ. */
  onClose: () => void;
}

/**
 * Thẻ nhỏ "Bước n/3" của màn biên tập. Mở ở đúng bước thật; Tiếp đi qua các bước; Bỏ qua (hoặc Xong ở bước cuối)
 * ghi cờ đã xem rồi gọi onClose. Khi bước thật đổi (ví dụ có góp ý → bước 2) mà thẻ chưa tắt thì thẻ theo bước mới.
 */
export default function GuideCard({ guideStep = 1, onClose }: GuideCardProps) {
  const [step, setStep] = useState(() => toIndex(guideStep));
  const [followed, setFollowed] = useState(guideStep);
  if (followed !== guideStep) {
    setFollowed(guideStep);
    setStep(toIndex(guideStep));
  }

  const current = { title: EDITOR_STEPS[step], hint: EDITOR_STEP_HINTS[step] };
  const last = step >= TOTAL - 1;
  const close = () => {
    markGuideSeen();
    onClose();
  };

  return (
    <section
      aria-label={GUIDE_CARD_ARIA}
      className="mx-4 mt-2 flex flex-none flex-wrap items-center gap-x-3 gap-y-1.5 rounded-xl border border-ed-accent/40 bg-ed-panel px-3.5 py-2 text-ed-text"
    >
      <span className="flex-none rounded-full bg-ed-accent px-2.5 py-0.5 text-xs font-semibold text-ed-bg">{guideCardStep(step + 1, TOTAL)}</span>
      <div className="min-w-0 flex-1 basis-[320px]">
        <h2 className="m-0 text-[13px] font-semibold">{current.title}</h2>
        <p className="m-0 mt-0.5 text-xs text-ed-muted">{current.hint}</p>
      </div>
      <div className="flex flex-none items-center gap-2">
        <button
          type="button"
          aria-label={GUIDE_SKIP_ARIA}
          onClick={close}
          className={`min-h-8 rounded-[9px] border border-ed-line2 bg-transparent px-3 text-xs font-medium text-ed-muted transition hover:brightness-125 ${FOCUS}`}
        >
          {GUIDE_SKIP_LABEL}
        </button>
        {last ? (
          <button
            type="button"
            aria-label={GUIDE_DONE_ARIA}
            onClick={close}
            className={`min-h-8 rounded-[9px] border border-ed-primary bg-ed-primary px-3.5 text-xs font-semibold text-white transition hover:brightness-110 ${FOCUS}`}
          >
            {GUIDE_DONE_LABEL}
          </button>
        ) : (
          <button
            type="button"
            aria-label={GUIDE_NEXT_ARIA}
            onClick={() => setStep(step + 1)}
            className={`min-h-8 rounded-[9px] border border-ed-primary bg-ed-primary px-3.5 text-xs font-semibold text-white transition hover:brightness-110 ${FOCUS}`}
          >
            {GUIDE_NEXT_LABEL}
          </button>
        )}
      </div>
    </section>
  );
}
