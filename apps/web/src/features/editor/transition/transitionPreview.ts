/**
 * Xem trước chuyển cảnh bằng CSS (task U6): hai khung hình, cảnh sau chạy một hoạt ảnh đè lên cảnh trước.
 * Đây chỉ là XẤP XỈ để người dùng hình dung (chép tinh thần của thiết kế v3, Main.dc.html dòng 20-32), không phải
 * bản dựng thật của máy. Mã lạ (server có mã mới) rơi về kiểu "mờ chồng".
 */

export interface PreviewSpec {
  /** Khung chạy hoạt ảnh: cảnh sau ("b", lộ dần) hoặc cảnh trước ("a", bị cắt dần để lộ cảnh sau). */
  over: "a" | "b";
  /** Tên @keyframes của khung chạy. */
  anim: string;
  /** Lớp sáng/tối phủ lên (loé, tối dần, vệt nắng). */
  overlay?: { anim: string; className: string };
  /** Lớp CSS thêm cho khung chạy (mặt nạ quét tròn). */
  className?: string;
  /** False khi là mã lạ (rơi về kiểu mờ chồng). */
  known: boolean;
}

const spec = (anim: string, extra: Partial<Omit<PreviewSpec, "anim" | "known">> = {}): PreviewSpec => ({ over: "b", anim, known: true, ...extra });

const FLASH_WHITE = { anim: "pvf", className: "pv-flash-white" };
const FLASH_WARM = { anim: "pvf", className: "pv-flash-warm" };
const FLASH_BLACK = { anim: "pvf", className: "pv-flash-black" };
const LEAK = { anim: "pvl", className: "pv-leak" };

const SPECS: Record<string, PreviewSpec> = {
  cut: spec("pvk"),
  match_cut: spec("pvk"),
  dissolve: spec("pvo"),
  fade_black: spec("pvk", { overlay: FLASH_BLACK }),
  blur: spec("pvbl"),
  slide: spec("pvw"),
  zoom: spec("pvz"),
  slide_right: spec("pvwr"),
  slide_up: spec("pvup"),
  slide_down: spec("pvdn"),
  wipe_left: spec("pvwl"),
  wipe_right: spec("pvwe"),
  circle_open: spec("pvco"),
  circle_close: spec("pvcc", { over: "a" }),
  fade_white: spec("pvk", { overlay: FLASH_WHITE }),
  radial: spec("pvrd", { className: "pv-radial" }),
  pixelize: spec("pvpx"),
  whip: spec("pvw"),
  zoom_through: spec("pvz"),
  flash_hit: spec("pvk", { overlay: FLASH_WARM }),
  spin: spec("pvs"),
  cube_flip: spec("pvc"),
  light_leak: spec("pvo", { overlay: LEAK }),
  lens_warp: spec("pvp"),
  split_curtain: spec("pvr"),
};

const FALLBACK: PreviewSpec = { over: "b", anim: "pvo", known: false };

export const previewOf = (id: string): PreviewSpec => (Object.hasOwn(SPECS, id) ? SPECS[id] : FALLBACK);

/** Một chu kỳ xem trước (giây); khớp với `animation` trong TransitionPopover. */
export const PREVIEW_SECONDS = 1.8;

/** CSS dùng chung cho mọi khung xem trước; nhét một lần trong popover. */
export const PREVIEW_CSS = `@property --pvr{syntax:'<angle>';inherits:false;initial-value:0deg}
@keyframes pvk{0%,49%{opacity:0}50%,100%{opacity:1}}
@keyframes pvo{0%,30%{opacity:0}75%,100%{opacity:1}}
@keyframes pvw{0%,35%{transform:translateX(100%);filter:blur(0)}55%{filter:blur(2px)}70%,100%{transform:none;filter:none}}
@keyframes pvwr{0%,35%{transform:translateX(-100%)}70%,100%{transform:none}}
@keyframes pvup{0%,35%{transform:translateY(100%)}70%,100%{transform:none}}
@keyframes pvdn{0%,35%{transform:translateY(-100%)}70%,100%{transform:none}}
@keyframes pvz{0%,35%{transform:scale(.2);opacity:0}70%,100%{transform:none;opacity:1}}
@keyframes pvs{0%,35%{transform:rotate(-180deg) scale(.3);opacity:0}70%,100%{transform:none;opacity:1}}
@keyframes pvc{0%,35%{transform:perspective(120px) rotateY(90deg)}70%,100%{transform:perspective(120px) rotateY(0)}}
@keyframes pvp{0%,35%{transform:scale(1.6,.6);opacity:0}70%,100%{transform:none;opacity:1}}
@keyframes pvr{0%,35%{clip-path:inset(0 50% 0 50%)}70%,100%{clip-path:inset(0 0 0 0)}}
@keyframes pvwl{0%,35%{clip-path:inset(0 0 0 100%)}70%,100%{clip-path:inset(0)}}
@keyframes pvwe{0%,35%{clip-path:inset(0 100% 0 0)}70%,100%{clip-path:inset(0)}}
@keyframes pvco{0%,35%{clip-path:circle(0% at 50% 50%)}70%,100%{clip-path:circle(75% at 50% 50%)}}
@keyframes pvcc{0%,35%{clip-path:circle(75% at 50% 50%)}70%,100%{clip-path:circle(0% at 50% 50%)}}
@keyframes pvbl{0%,35%{opacity:0;filter:blur(4px)}70%,100%{opacity:1;filter:none}}
@keyframes pvpx{0%,35%{opacity:0;filter:blur(3px) saturate(1.6)}50%{opacity:.6;filter:blur(2px) saturate(1.3)}70%,100%{opacity:1;filter:none}}
@keyframes pvrd{0%,30%{--pvr:0deg}75%,100%{--pvr:360deg}}
@keyframes pvf{0%,40%{opacity:0}50%{opacity:.95}70%,100%{opacity:0}}
@keyframes pvl{0%,30%{transform:translateX(-160%)}75%,100%{transform:translateX(300%)}}
@media (prefers-reduced-motion:reduce){[data-preview] *{animation:none!important}}
.pv-flash-white,.pv-flash-warm,.pv-flash-black{position:absolute;inset:0;opacity:0}
.pv-flash-white{background:#FFFFFF}
.pv-flash-warm{background:#FFE9C7}
.pv-flash-black{background:#000000}
.pv-leak{position:absolute;top:0;bottom:0;left:0;width:40%;background:rgba(255,226,180,.75);filter:blur(4px)}
.pv-radial{-webkit-mask-image:conic-gradient(#000 var(--pvr),transparent var(--pvr));mask-image:conic-gradient(#000 var(--pvr),transparent var(--pvr))}
`;
