"use client";

import Link from "next/link";
import { useState } from "react";
import GuideSteps from "@/features/editor/GuideSteps";
import { GUIDE_HIDE_ARIA, GUIDE_HIDE_LABEL, GUIDE_SHOW_ARIA, guideLabel } from "@/features/editor/editorText";
import { CREATE_BRAND, CREATE_NAV_ARIA, CREATE_NAV_ITEMS, GUIDE_CREATE_STEPS } from "./createText";

const FOCUS = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent";

/** Thanh trên 56px của màn Tạo video v3: nhãn hiệu, 4 mục chính, hướng dẫn 3 bước. */
export default function CreateHeader({ guideStep, currentHref = "/tao" }: { guideStep: number; currentHref?: string }) {
  const [guideOpen, setGuideOpen] = useState(true);
  return (
    <header className="flex h-14 flex-none items-center gap-4 whitespace-nowrap border-b border-ed-line bg-ed-panel px-4">
      <span className="inline-flex h-[30px] w-[30px] flex-none items-center justify-center rounded-[9px] bg-ed-brand">
        <svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="#DDC5A5" strokeWidth="2" strokeLinecap="round">
          <path d="M4 11h16a8 8 0 0 1-16 0z" />
          <path d="M9 7c0-1.5 1-2 1-3.5M14 7c0-1.5 1-2 1-3.5" />
        </svg>
      </span>
      <span className="text-[15px] font-semibold">{CREATE_BRAND}</span>
      <nav aria-label={CREATE_NAV_ARIA} className="flex gap-1">
        {CREATE_NAV_ITEMS.map((item) => {
          const current = item.href === currentHref;
          return (
            <Link
              key={item.href}
              href={item.href}
              aria-current={current ? "page" : undefined}
              className={`inline-flex min-h-9 items-center rounded-[10px] px-3 text-[13px] no-underline ${FOCUS} ${
                current ? "bg-ed-sel font-medium text-ed-text" : "text-ed-muted hover:text-ed-text"
              }`}
            >
              {item.label}
            </Link>
          );
        })}
      </nav>
      <span className="flex-1" />
      <button
        type="button"
        aria-label={guideOpen ? GUIDE_HIDE_ARIA : GUIDE_SHOW_ARIA}
        aria-expanded={guideOpen}
        onClick={() => setGuideOpen((value) => !value)}
        className={`min-h-8 rounded-[9px] border border-ed-line2 bg-transparent px-2.5 text-xs font-medium text-ed-accent transition hover:brightness-125 ${FOCUS}`}
      >
        {guideOpen ? GUIDE_HIDE_LABEL : guideLabel(guideStep, GUIDE_CREATE_STEPS.length)}
      </button>
      {guideOpen ? <GuideSteps steps={GUIDE_CREATE_STEPS} current={guideStep} /> : null}
    </header>
  );
}
