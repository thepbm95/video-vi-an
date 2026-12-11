/** Lớp Tailwind dùng chung của màn "Dựng & duyệt" mới (bảng màu nâu v3, token ed.*). */
export const FOCUS = "focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ed-accent";
export const PANEL = "flex flex-col gap-2.5 rounded-[14px] border border-ed-line bg-ed-panel px-3.5 py-3";
export const H2 = "m-0 text-sm font-semibold text-ed-text";
export const MUTED = "text-xs text-ed-muted";
export const BTN = `inline-flex min-h-[34px] items-center justify-center gap-1.5 rounded-[10px] border border-ed-line2 bg-ed-sub px-3 text-[13px] font-medium text-ed-text transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-[0.48] ${FOCUS}`;
export const BTN_SMALL = `inline-flex min-h-[30px] items-center justify-center gap-1 rounded-lg border border-ed-line2 bg-ed-sub px-2.5 text-xs font-medium text-ed-text transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-[0.48] ${FOCUS}`;
export const BTN_PRIMARY = `inline-flex min-h-10 items-center justify-center gap-2 rounded-[10px] border border-ed-primary bg-ed-primary px-4 text-sm font-semibold text-white transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-[0.48] disabled:text-ed-text ${FOCUS}`;
export const BTN_OK = `inline-flex min-h-10 items-center justify-center gap-2 rounded-[10px] border border-[#2F7A4D] bg-[#2F7A4D] px-4 text-sm font-semibold text-ed-text transition hover:border-[#35805A] hover:bg-[#35805A] hover:text-white disabled:cursor-not-allowed disabled:opacity-[0.48] ${FOCUS}`;
export const INPUT = `w-full rounded-lg border border-ed-line2 bg-ed-panel px-2 text-[13px] font-medium text-ed-text placeholder:text-ed-faint disabled:opacity-[0.48] ${FOCUS}`;
export const TAG_WARN = "flex-none rounded-md border border-ed-warn/35 bg-ed-warn/15 px-1.5 py-px text-xs font-semibold text-ed-warn";
export const TAG_OK = "flex-none rounded-md border border-ed-ok/35 bg-ed-ok/10 px-1.5 py-px text-xs font-semibold text-ed-ok";
export const NOTICE_WARN = "rounded-[10px] border border-ed-warn/40 bg-ed-warn/10 px-3 py-2 text-xs text-ed-accent";
