"use client";

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import { BodyHeightProvider, useContentHeight } from "./bodyFit";
import { useMoreBelow } from "./useMoreBelow";
import GuideCard from "./GuideCard";
import GuideSteps from "./GuideSteps";
import Segmented from "./Segmented";
import {
  EDITOR_BACK_ARIA,
  EDITOR_BACK_HREF,
  EDITOR_BRAND,
  EDITOR_MODE_ARIA,
  EDITOR_MODE_OPTIONS,
  GUIDE_HIDE_ARIA,
  GUIDE_HIDE_LABEL,
  GUIDE_SHOW_ARIA,
  GUIDE_STEPS,
  BODY_ARIA,
  LEFT_COLUMN_ARIA,
  RIGHT_COLUMN_ARIA,
  STAGE_ARIA,
  guideLabel,
  guideSeen,
  markGuideSeen,
  type EditorMode,
} from "./editorText";

export type StatusTone = "waiting" | "done" | "neutral";

interface EditorFrameProps {
  title: string;
  statusLabel: string;
  statusTone?: StatusTone;
  /** Bước hướng dẫn đang làm (1-3). */
  guideStep?: number;
  /** Cột trái chỉ hiện ở chế độ Đầy đủ. */
  left: ReactNode;
  stage: ReactNode;
  right: ReactNode;
  /** Nút bên phải thanh trên (Dựng thử, Duyệt video…). */
  actions?: ReactNode;
  /**
   * Có thì thay cả thân ba cột bằng một khung cuộn riêng (các màn con "Lời & chữ", "Xem & góp ý", "AI báo", "Dựng & duyệt");
   * thanh trên, dải cảnh và chân màn vẫn giữ.
   */
  body?: ReactNode;
  /**
   * Chỉ có nghĩa khi có `body`: thân là một khung kín tự lo bố cục và chân màn của mình (không đệm, không cuộn),
   * như màn "Dựng & duyệt" mới.
   */
  flush?: boolean;
  /** Dải cảnh dưới thân. Là hàm thì nhận chế độ đang chọn (hình thoi chuyển cảnh chỉ hiện ở Đầy đủ). */
  strip?: ReactNode | ((mode: EditorMode) => ReactNode);
  /** Thanh dưới cùng (bộ đếm góp ý, nút gửi). Không phải chân trang của trang. Là hàm thì nhận chế độ đang chọn ("Xem AI đã đổi gì" chỉ hiện ở Đầy đủ). */
  footer?: ReactNode | ((mode: EditorMode) => ReactNode);
  initialMode?: EditorMode;
}

const PILL_TONE: Record<StatusTone, { box: string; dot: string }> = {
  waiting: { box: "border-ed-warn/45 text-ed-warn", dot: "bg-ed-warn" },
  done: { box: "border-ed-ok/45 text-ed-ok", dot: "bg-ed-ok" },
  neutral: { box: "border-ed-line2 text-ed-muted", dot: "bg-ed-faint" },
};

const FOCUS = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent";

/**
 * Khung màn biên tập v3: một màn đủ chiều cao cửa sổ (không cuộn trang, không chân trang),
 * thanh trên 56px, thân chia 2 cột (Đơn giản) hoặc 3 cột (Đầy đủ).
 */
export default function EditorFrame({
  title,
  statusLabel,
  statusTone = "neutral",
  guideStep = 1,
  left,
  stage,
  right,
  actions,
  body,
  flush = false,
  strip,
  footer,
  initialMode = "simple",
}: EditorFrameProps) {
  const [mode, setMode] = useState<EditorMode>(initialMode);
  const [guideOpen, setGuideOpen] = useState(false);
  const [cardOpen, setCardOpen] = useState(false);
  const [cardRound, setCardRound] = useState(0);
  const full = mode === "full";
  const tone = PILL_TONE[statusTone];
  const [bodyRef, bodyHeight] = useContentHeight();
  const [rightRef, rightMore] = useMoreBelow<HTMLElement>();
  // Cột trái: cùng thanh cuộn và dải mờ báo còn nội dung như cột phải (K3 vòng 3).
  const [leftRef, leftMore] = useMoreBelow<HTMLElement>();

  // Lần đầu (chưa có cờ đã xem) thì mở thẻ; đọc sau khi dựng xong để không lệch với máy chủ.
  useEffect(() => {
    if (!guideSeen()) setCardOpen(true);
  }, []);

  // Thẻ hướng dẫn hay dải các bước đang mở thì nút là "Ẩn hướng dẫn" và đóng cả hai; đang đóng thì mở lại (U-polish mục 20).
  const guideShown = guideOpen || cardOpen;
  const toggleGuide = () => {
    if (guideShown) {
      setGuideOpen(false);
      setCardOpen(false);
      markGuideSeen();
      return;
    }
    setGuideOpen(true);
    setCardRound((round) => round + 1);
    setCardOpen(true);
  };

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-ed-bg font-ed [color-scheme:dark] text-sm leading-normal text-ed-text">
      <header className="flex h-14 flex-none items-center gap-3 whitespace-nowrap border-b border-ed-line bg-ed-panel px-4">
        <span className="inline-flex h-[30px] w-[30px] flex-none items-center justify-center rounded-[9px] bg-ed-brand">
          <svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="#DDC5A5" strokeWidth="2" strokeLinecap="round">
            <path d="M4 11h16a8 8 0 0 1-16 0z" />
            <path d="M9 7c0-1.5 1-2 1-3.5M14 7c0-1.5 1-2 1-3.5" />
          </svg>
        </span>
        <span className="text-[15px] font-semibold">{EDITOR_BRAND}</span>
        <Link
          href={EDITOR_BACK_HREF}
          aria-label={EDITOR_BACK_ARIA}
          className={`inline-flex h-9 w-9 flex-none items-center justify-center rounded-[10px] border border-ed-line2 text-ed-accent no-underline hover:text-ed-text ${FOCUS}`}
        >
          ‹
        </Link>
        <h1 className="m-0 min-w-20 flex-initial overflow-hidden text-ellipsis text-[15px] font-semibold">{title}</h1>
        <span className={`inline-flex flex-none items-center gap-1.5 rounded-full border px-2.5 py-[3px] text-xs font-medium ${tone.box}`}>
          <span aria-hidden="true" className={`inline-block h-2 w-2 flex-none rounded-full ${tone.dot}`} />
          {statusLabel}
        </span>
        <span className="flex-1" />
        <button
          type="button"
          aria-label={guideShown ? GUIDE_HIDE_ARIA : GUIDE_SHOW_ARIA}
          aria-expanded={guideShown}
          onClick={toggleGuide}
          className={`min-h-8 rounded-[9px] border border-ed-line2 bg-transparent px-2.5 text-xs font-medium text-ed-accent transition hover:brightness-125 ${FOCUS}`}
        >
          {guideShown ? GUIDE_HIDE_LABEL : guideLabel(guideStep, GUIDE_STEPS.length)}
        </button>
        {guideOpen ? <GuideSteps steps={GUIDE_STEPS} current={guideStep} /> : null}
        <Segmented ariaLabel={EDITOR_MODE_ARIA} options={EDITOR_MODE_OPTIONS} value={mode} onChange={setMode} />
        {actions}
      </header>

      {cardOpen ? <GuideCard key={cardRound} guideStep={guideStep} onClose={() => setCardOpen(false)} /> : null}

      {body ? (
        <main
          ref={bodyRef}
          aria-label={BODY_ARIA}
          data-mode={mode}
          className={`group/body ${flush ? "min-h-0 flex-1 overflow-hidden" : "min-h-0 flex-1 overflow-auto px-4 py-2.5"}`}
        >
          <BodyHeightProvider value={bodyHeight}>{body}</BodyHeightProvider>
        </main>
      ) : (
      <main
        data-mode={mode}
        className={`grid min-h-0 flex-1 grid-rows-[100%] px-4 py-2.5 ${
          // Đầy đủ: khung xem co giãn ở giữa, cột phải 420px. Đơn giản: cụm "khung 9:16 + cột phải" gom vào giữa, vẫn toàn màn.
          full ? "grid-cols-[300px_minmax(0,1fr)_420px] gap-4" : "grid-cols-[auto_420px] justify-center gap-6"
        }`}
      >
        {full ? (
          <aside ref={leftRef} aria-label={LEFT_COLUMN_ARIA} className={`ed-scroll-bar flex h-full min-h-0 flex-col gap-2.5 overflow-y-auto pr-1 ${leftMore ? "ed-more-below" : ""}`}>
            {left}
          </aside>
        ) : null}
        <section aria-label={STAGE_ARIA} className="flex h-full min-h-0 items-center justify-center">
          {stage}
        </section>
        <aside
          ref={rightRef}
          aria-label={RIGHT_COLUMN_ARIA}
          className={`ed-scroll-bar flex h-auto max-h-full min-h-0 flex-col gap-2.5 self-start overflow-y-auto rounded-[14px] border border-ed-line bg-ed-panel p-3.5 ${rightMore ? "ed-more-below" : ""}`}
        >
          {right}
        </aside>
      </main>
      )}
      {typeof strip === "function" ? strip(mode) : strip}
      {typeof footer === "function" ? footer(mode) : footer}
    </div>
  );
}
