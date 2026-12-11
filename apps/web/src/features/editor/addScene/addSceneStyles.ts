/** Lớp CSS dùng chung của panel "Thêm cảnh" (bảng màu v3, token `ed-*` trong tailwind.config.ts). */
export const FOCUS = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent";

export const BTN = `min-h-9 rounded-[10px] border border-ed-line2 bg-ed-sub px-3 text-[13px] font-medium text-ed-text transition hover:brightness-125 disabled:cursor-not-allowed disabled:opacity-[0.48] ${FOCUS}`;
export const BTN_PRIMARY = `min-h-9 rounded-[10px] border border-ed-primary bg-ed-primary px-3.5 text-[13px] font-semibold text-white transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-[0.48] disabled:text-ed-text ${FOCUS}`;
export const INPUT = `min-h-9 w-full rounded-[10px] border border-ed-line2 bg-ed-bg px-3 text-[13px] text-ed-text placeholder:text-ed-faint ${FOCUS}`;
export const LABEL = "mb-1 block text-xs font-medium text-ed-muted";
export const ERROR_LINE = "m-0 text-xs text-ed-bad";
export const NOTE_LINE = "m-0 text-xs text-ed-muted";
