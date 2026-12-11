/**
 * Hình học của sân khấu 9:16 (task U4): hàm thuần, không React, không DOM.
 *
 * Toạ độ là Placement của backend: tâm theo tỉ lệ khung 0..1, cỡ 0,5..2, xoay -30..30 độ
 * (giới hạn lấy từ PLACEMENT_LIMITS). 380x676 chỉ là kích thước vẽ trong thiết kế (Main.dc.html:674-700);
 * mọi phép kéo tính theo kích thước THẬT trên màn hình nên sân khấu vẽ to hay nhỏ đều đúng.
 */
import { PLACEMENT_LIMITS, type Placement } from "../editorFixtures.types";

export const STAGE_WIDTH = 380;
export const STAGE_HEIGHT = 676;
export const FRAME_WIDTH = 1080;
export const FRAME_HEIGHT = 1920;

/** Vùng an toàn của backend (apps/api/.../rendering/subtitles.py `SAFE_ZONE`), tính bằng px trên khung 1080x1920. */
export const SAFE_ZONE = { left: 60, right: 120, top: 200, bottom: 480 } as const;

export interface Point {
  x: number;
  y: number;
}

export interface Size {
  width: number;
  height: number;
}

export type NudgeKey = "ArrowLeft" | "ArrowRight" | "ArrowUp" | "ArrowDown";

const NUDGE_STEP = 0.01;
const NUDGE_BIG_STEP = 0.05;
const NEUTRAL: Placement = { x: 0.5, y: 0.5, scale: 1, rotation: 0 };

const round = (value: number, digits: number): number => {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
};

const clamp = (value: number, [low, high]: readonly [number, number], fallback: number): number =>
  Number.isFinite(value) ? Math.min(high, Math.max(low, value)) : fallback;

/** Kẹp mọi trường vào giới hạn; giá trị không phải số được thay bằng giá trị trung tính. */
export function clampPlacement(placement: Placement): Placement {
  return {
    x: clamp(placement.x, PLACEMENT_LIMITS.x, NEUTRAL.x),
    y: clamp(placement.y, PLACEMENT_LIMITS.y, NEUTRAL.y),
    scale: clamp(placement.scale, PLACEMENT_LIMITS.scale, NEUTRAL.scale),
    rotation: clamp(placement.rotation, PLACEMENT_LIMITS.rotation, NEUTRAL.rotation),
  };
}

/** Tỉ lệ vẽ so với thiết kế 380 rộng. */
export const stageScaleFor = (width: number): number => width / STAGE_WIDTH;

/** Chiều cao sân khấu 9:16 theo chiều rộng đã chọn. */
export const stageHeightFor = (width: number): number => Math.round((width * STAGE_HEIGHT) / STAGE_WIDTH);

/** Cỡ nhỏ nhất khi co theo chiều cao (px rộng): thân thấp hơn nữa thì chấp nhận cuộn thay vì co tiếp. */
export const MIN_FIT_WIDTH = 120;

/**
 * Chiều rộng khung 9:16 để khung (cộng `reservedPx` phần đi kèm bên dưới: nút, thanh phát) nằm gọn trong `availableHeight`
 * (chiều cao ruột của thân, px). Chiều cao tính theo `stageHeightFor`, tỉ lệ này lớn hơn 9:16 thật chút ít nên video 9:16
 * cùng bề rộng cũng không vượt. null khi chưa đo được chiều cao: nơi gọi giữ cỡ cũ.
 * Toạ độ kéo/xoay không cần đổi: Stage đọc kích thước THẬT của khung khi bắt đầu kéo (movePlacement nhận `size`).
 */
export function fitStageWidth(availableHeight: number | null, reservedPx: number, maxWidth: number = STAGE_WIDTH): number | null {
  if (availableHeight === null || !Number.isFinite(availableHeight)) return null;
  const room = availableHeight - reservedPx;
  let width = Math.min(maxWidth, Math.ceil((room * STAGE_WIDTH) / STAGE_HEIGHT));
  while (width > MIN_FIT_WIDTH && stageHeightFor(width) > room) width -= 1;
  return Math.max(MIN_FIT_WIDTH, width);
}

/** Kéo dời: `dx`, `dy` là quãng con trỏ đã đi (px màn hình), `size` là kích thước sân khấu trên màn hình. */
export function movePlacement(base: Placement, dx: number, dy: number, size: Size): Placement {
  if (!(size.width > 0) || !(size.height > 0)) return clampPlacement(base);
  return clampPlacement({
    ...base,
    x: round(base.x + dx / size.width, 4),
    y: round(base.y + dy / size.height, 4),
  });
}

/** Kéo góc: cỡ đổi theo tỉ lệ khoảng cách từ tâm (cùng cách tính của thiết kế). */
export function scaleFromDrag(base: Placement, centre: Point, start: Point, current: Point): Placement {
  const ratio = Math.hypot(current.x - centre.x, current.y - centre.y) / Math.max(1, Math.hypot(start.x - centre.x, start.y - centre.y));
  return clampPlacement({ ...base, scale: round(base.scale * ratio, 2) });
}

/** Chấm tròn xoay: cộng góc con trỏ đã quét quanh tâm, làm tròn độ, kẹp ±30. */
export function rotateFromDrag(base: Placement, centre: Point, start: Point, current: Point): Placement {
  const from = Math.atan2(start.y - centre.y, start.x - centre.x);
  const to = Math.atan2(current.y - centre.y, current.x - centre.x);
  let delta = ((to - from) * 180) / Math.PI;
  if (delta > 180) delta -= 360;
  else if (delta < -180) delta += 360;
  return clampPlacement({ ...base, rotation: Math.round(base.rotation + delta) });
}

/** Phím mũi tên dời 1% khung (5% khi giữ Shift). Phím khác: null. */
export function nudgePlacement(base: Placement, key: string, big: boolean): Placement | null {
  const step = big ? NUDGE_BIG_STEP : NUDGE_STEP;
  switch (key) {
    case "ArrowLeft":
      return clampPlacement({ ...base, x: round(base.x - step, 4) });
    case "ArrowRight":
      return clampPlacement({ ...base, x: round(base.x + step, 4) });
    case "ArrowUp":
      return clampPlacement({ ...base, y: round(base.y - step, 4) });
    case "ArrowDown":
      return clampPlacement({ ...base, y: round(base.y + step, 4) });
    default:
      return null;
  }
}

/** Tâm của một vật trên sân khấu cỡ `size` (px). */
export const centreInPixels = (placement: Placement, size: Size): Point => ({
  x: round(placement.x * size.width, 4),
  y: round(placement.y * size.height, 4),
});

/** Bốn cạnh vùng an toàn, tính bằng % khung (để vẽ bằng CSS `left/top/right/bottom`). */
export function safeZoneInsets(): { left: number; top: number; right: number; bottom: number } {
  return {
    left: (SAFE_ZONE.left / FRAME_WIDTH) * 100,
    top: (SAFE_ZONE.top / FRAME_HEIGHT) * 100,
    right: (SAFE_ZONE.right / FRAME_WIDTH) * 100,
    bottom: (SAFE_ZONE.bottom / FRAME_HEIGHT) * 100,
  };
}

/** Tâm vật có nằm trong vùng an toàn không (chưa tính hộp đã xoay: kích thước thật chỉ renderer biết). */
export function isCentreInSafeZone(placement: Placement): boolean {
  const x = placement.x * FRAME_WIDTH;
  const y = placement.y * FRAME_HEIGHT;
  return x >= SAFE_ZONE.left && x <= FRAME_WIDTH - SAFE_ZONE.right && y >= SAFE_ZONE.top && y <= FRAME_HEIGHT - SAFE_ZONE.bottom;
}

export const formatAngle = (rotation: number): string => `${Math.round(rotation)}°`;
