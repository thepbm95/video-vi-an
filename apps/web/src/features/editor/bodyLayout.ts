/**
 * Bố cục chung của các màn con có khung xem (Lời & chữ, Xem & góp ý, U-polish mục 3): vùng biên tập vẫn toàn màn,
 * cột trái (khung 9:16) co giãn, cột phải 420px (trong chuẩn 380-460px). Chế độ Đơn giản gom cả cụm vào giữa, cách nhau 24px:
 * cột trái chỉ rộng đúng phần ruột của nó (`simpleLeft`).
 * Cần khung cha `main` có lớp `group/body` và `data-mode` (EditorFrame).
 */
const BASE = "grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_420px] group-data-[mode=simple]/body:justify-center group-data-[mode=simple]/body:gap-6";

/** Lưới hai cột. Lớp Tailwind phải viết đủ chữ (không ghép chuỗi) để được quét ra CSS. */
export const BODY_GRID = `${BASE} group-data-[mode=simple]/body:lg:grid-cols-[auto_420px]`;
/** Như BODY_GRID nhưng cột trái ở chế độ Đơn giản rộng tối đa 520px (có thanh phát dài hơn khung video). */
export const BODY_GRID_WIDE = `${BASE} group-data-[mode=simple]/body:lg:grid-cols-[minmax(0,520px)_420px]`;

/** Cột phải: thẻ #201A17 cao theo nội dung, không quá cao thân (thân cuộn riêng bên trong), thanh lưu ghim cuối. */
export const BODY_ASIDE =
  "flex min-h-0 min-w-0 flex-col gap-3 self-start rounded-[14px] border border-ed-line bg-ed-panel p-3.5 text-ed-text";
