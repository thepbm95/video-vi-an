"use client";

import type { ReactNode } from "react";
import HelpButton from "./HelpButton";

/** Khối nội dung có tiêu đề (và dấu ? tuỳ chọn) trong cột của màn biên tập. */
export default function EditorPanel({
  title,
  help,
  helpLabel,
  bare = false,
  children,
}: {
  title: string;
  help?: string;
  helpLabel?: string;
  /** Đặt thẳng trong thẻ cột phải: không tự vẽ thẻ riêng. */
  bare?: boolean;
  children: ReactNode;
}) {
  return (
    <section className={bare ? "" : "rounded-[14px] border border-ed-line bg-ed-panel px-3.5 py-3"}>
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="m-0 flex-1 text-sm font-semibold">{title}</h2>
        {help && helpLabel ? <HelpButton label={helpLabel}>{help}</HelpButton> : null}
      </div>
      <p className="mt-1 text-xs text-ed-muted">{children}</p>
    </section>
  );
}
