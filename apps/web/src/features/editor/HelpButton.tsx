"use client";

import { useId, useState, type KeyboardEvent, type ReactNode } from "react";

interface HelpButtonProps {
  /** Tên đọc cho người dùng đọc màn hình, ví dụ "Giải thích tạo thêm". */
  label: string;
  children: ReactNode;
  defaultOpen?: boolean;
  className?: string;
}

/**
 * Nút "?" tròn: bấm mở lời giải thích ngắn NỘI TUYẾN (như thiết kế v3), bấm lại hoặc Esc để đóng.
 * Lời giải thích không nổi lên che nội dung: nó là một mục cuối của hàng chứa nút, rộng hết hàng, nên hàng
 * chứa nút phải có `flex-wrap` thì khối này mới xuống dòng riêng ngay dưới hàng tiêu đề.
 */
export default function HelpButton({ label, children, defaultOpen = false, className = "" }: HelpButtonProps) {
  const [open, setOpen] = useState(defaultOpen);
  const textId = useId();

  const onKeyDown = (event: KeyboardEvent<HTMLElement>) => {
    if (event.key === "Escape" && open) setOpen(false);
  };

  return (
    <>
      <button
        type="button"
        aria-label={label}
        aria-expanded={open}
        aria-controls={open ? textId : undefined}
        onClick={() => setOpen((value) => !value)}
        onKeyDown={onKeyDown}
        className={`h-8 w-8 flex-none rounded-full border border-ed-line2 bg-transparent text-[13px] font-semibold text-ed-muted transition hover:brightness-125 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent ${className}`}
      >
        ?
      </button>
      {open ? (
        <p
          id={textId}
          role="note"
          onKeyDown={onKeyDown}
          className="order-last m-0 my-1 w-full basis-full whitespace-normal rounded-lg border-0 bg-ed-accent/[0.08] px-3 py-2 text-xs text-ed-accent"
        >
          {children}
        </p>
      ) : null}
    </>
  );
}
