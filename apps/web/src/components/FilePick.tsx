"use client";

import type { ChangeEvent, Ref } from "react";

interface FilePickProps {
  id: string;
  accept: string;
  /** Chữ trên nút (tiếng Việt): thay cho nút chọn tệp mặc định của trình duyệt ("Choose File | No file chosen"). */
  buttonLabel: string;
  onChange: (event: ChangeEvent<HTMLInputElement>) => void;
  inputRef?: Ref<HTMLInputElement>;
  /** Tên tệp đang chọn; null là chưa chọn. Không truyền (undefined) thì không hiện dòng tên tệp. */
  fileName?: string | null;
  disabled?: boolean;
}

export const NO_FILE_TEXT = "Chưa chọn tệp";

/**
 * Ô chọn tệp theo bảng màu nâu v3: ô `input type="file"` thật vẫn có đó (ẩn, bàn phím và đọc màn hình dùng được),
 * nút nhìn thấy là nhãn tiếng Việt gắn với nó (U-polish mục 25).
 */
export default function FilePick({ id, accept, buttonLabel, onChange, inputRef, fileName, disabled = false }: FilePickProps) {
  return (
    <div className="flex min-w-0 items-center gap-2">
      <input id={id} ref={inputRef} type="file" accept={accept} onChange={onChange} disabled={disabled} className="peer sr-only" />
      <label
        htmlFor={id}
        className={`inline-flex min-h-9 flex-none cursor-pointer items-center rounded-[10px] border border-ed-line2 bg-ed-sub px-3 text-xs font-medium text-ed-text hover:brightness-125 peer-focus-visible:outline peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-ed-accent ${
          disabled ? "cursor-not-allowed opacity-[0.48]" : ""
        }`}
      >
        {buttonLabel}
      </label>
      {fileName === undefined ? null : <span className="min-w-0 truncate text-xs text-ed-muted">{fileName ?? NO_FILE_TEXT}</span>}
    </div>
  );
}
