import { describe, expect, it } from "vitest";
import { findBannedWords } from "@/lib/labels";
import { PLACEMENT_LIMITS } from "../editorFixtures.types";
import {
  FRAME_HEIGHT,
  FRAME_WIDTH,
  SAFE_ZONE,
  MIN_FIT_WIDTH,
  STAGE_HEIGHT,
  STAGE_WIDTH,
  centreInPixels,
  clampPlacement,
  fitStageWidth,
  formatAngle,
  isCentreInSafeZone,
  movePlacement,
  nudgePlacement,
  rotateFromDrag,
  safeZoneInsets,
  scaleFromDrag,
  stageHeightFor,
  stageScaleFor,
} from "./stageGeometry";

const size = { width: STAGE_WIDTH, height: STAGE_HEIGHT };
const base = { x: 0.5, y: 0.5, scale: 1, rotation: 0 };

describe("constants", () => {
  it("the stage is 380x676 (9:16) and the limits are the placement limits of the plan", () => {
    expect([STAGE_WIDTH, STAGE_HEIGHT]).toEqual([380, 676]);
    expect([FRAME_WIDTH, FRAME_HEIGHT]).toEqual([1080, 1920]);
    expect(PLACEMENT_LIMITS.rotation).toEqual([-30, 30]);
    expect(PLACEMENT_LIMITS.scale).toEqual([0.5, 2]);
  });

  it("the safe zone is the backend one (subtitles.py SAFE_ZONE) on the 1080x1920 frame", () => {
    expect(SAFE_ZONE).toEqual({ left: 60, right: 120, top: 200, bottom: 480 });
  });

  it("scale and height follow the 9:16 ratio of the design", () => {
    expect(stageScaleFor(380)).toBe(1);
    expect(stageScaleFor(190)).toBe(0.5);
    expect(stageHeightFor(380)).toBe(676);
    expect(stageHeightFor(190)).toBe(338);
  });
});

describe("clampPlacement", () => {
  it("keeps x and y in 0..1, scale in 0.5..2 and rotation in -30..30", () => {
    expect(clampPlacement({ x: -1, y: 2, scale: 3, rotation: 45 })).toEqual({ x: 0, y: 1, scale: 2, rotation: 30 });
    expect(clampPlacement({ x: 0.3, y: 0.4, scale: 0.1, rotation: -90 })).toEqual({ x: 0.3, y: 0.4, scale: 0.5, rotation: -30 });
  });

  it("leaves a valid placement untouched", () => {
    expect(clampPlacement({ x: 0.25, y: 0.75, scale: 1.2, rotation: -6 })).toEqual({ x: 0.25, y: 0.75, scale: 1.2, rotation: -6 });
  });

  it("replaces a value that is not a number with the neutral one", () => {
    expect(clampPlacement({ x: Number.NaN, y: Number.POSITIVE_INFINITY, scale: Number.NaN, rotation: Number.NaN })).toEqual({
      x: 0.5,
      y: 0.5,
      scale: 1,
      rotation: 0,
    });
  });
});

describe("movePlacement", () => {
  it("moves by the pointer distance as a share of the stage", () => {
    const moved = movePlacement(base, 38, 67.6, size);
    expect(moved.x).toBeCloseTo(0.6, 4);
    expect(moved.y).toBeCloseTo(0.6, 4);
    expect(moved.scale).toBe(1);
    expect(moved.rotation).toBe(0);
  });

  it("never leaves the stage", () => {
    expect(movePlacement(base, 10000, -10000, size)).toMatchObject({ x: 1, y: 0 });
  });

  it("follows the real size on screen, not 380x676", () => {
    expect(movePlacement(base, 95, 0, { width: 190, height: 338 }).x).toBeCloseTo(1, 4);
  });

  it("does not divide by an empty size", () => {
    expect(movePlacement(base, 10, 10, { width: 0, height: 0 })).toEqual(base);
  });
});

describe("scaleFromDrag", () => {
  const centre = { x: 190, y: 338 };
  it("grows with the distance from the centre", () => {
    expect(scaleFromDrag(base, centre, { x: 290, y: 338 }, { x: 340, y: 338 }).scale).toBe(1.5);
  });

  it("shrinks when the pointer comes closer, never below 0.5, never above 2", () => {
    expect(scaleFromDrag(base, centre, { x: 290, y: 338 }, { x: 260, y: 338 }).scale).toBe(0.7);
    expect(scaleFromDrag(base, centre, { x: 290, y: 338 }, { x: 191, y: 338 }).scale).toBe(0.5);
    expect(scaleFromDrag(base, centre, { x: 290, y: 338 }, { x: 900, y: 338 }).scale).toBe(2);
  });

  it("a corner that starts on the centre does not break (no division by zero)", () => {
    const next = scaleFromDrag(base, centre, centre, { x: 200, y: 338 });
    expect(Number.isFinite(next.scale)).toBe(true);
    expect(next.scale).toBeLessThanOrEqual(2);
  });

  it("keeps the other values", () => {
    const placed = { x: 0.2, y: 0.8, scale: 1, rotation: 12 };
    expect(scaleFromDrag(placed, centre, { x: 290, y: 338 }, { x: 340, y: 338 })).toMatchObject({ x: 0.2, y: 0.8, rotation: 12 });
  });
});

describe("rotateFromDrag", () => {
  const centre = { x: 0, y: 0 };
  const above = { x: 0, y: -50 }; // the round handle sits above the box
  const at = (degrees: number) => ({
    x: Math.cos(((-90 + degrees) * Math.PI) / 180) * 50,
    y: Math.sin(((-90 + degrees) * Math.PI) / 180) * 50,
  });

  it("turns by the angle the pointer travelled around the centre, in whole degrees", () => {
    expect(rotateFromDrag(base, centre, above, at(10)).rotation).toBe(10);
    expect(rotateFromDrag(base, centre, above, at(-17.4)).rotation).toBe(-17);
  });

  it("adds to the angle the text already has", () => {
    expect(rotateFromDrag({ ...base, rotation: 12 }, centre, above, at(10)).rotation).toBe(22);
  });

  it("stops at plus or minus 30 degrees", () => {
    expect(rotateFromDrag(base, centre, above, at(80)).rotation).toBe(30);
    expect(rotateFromDrag(base, centre, above, at(-80)).rotation).toBe(-30);
  });

  it("does not jump by 360 when the pointer crosses the left side (angle wraps at 180)", () => {
    const start = { x: -50, y: 0.0001 }; // about 180 degrees
    const current = { x: -50, y: -0.0001 }; // about -180 degrees
    expect(rotateFromDrag(base, centre, start, current).rotation).toBe(0);
  });
});

describe("nudgePlacement", () => {
  it("arrow keys move by 1 percent, 5 percent with the big step, and stay inside", () => {
    expect(nudgePlacement(base, "ArrowRight", false)).toMatchObject({ x: 0.51, y: 0.5 });
    expect(nudgePlacement(base, "ArrowUp", true)).toMatchObject({ x: 0.5, y: 0.45 });
    expect(nudgePlacement({ ...base, x: 1 }, "ArrowRight", false)).toMatchObject({ x: 1 });
  });

  it("other keys do nothing", () => {
    expect(nudgePlacement(base, "a", false)).toBeNull();
  });
});

describe("safe zone", () => {
  it("is drawn as a share of the frame, from the backend numbers", () => {
    const insets = safeZoneInsets();
    expect(insets.left).toBeCloseTo((60 / 1080) * 100, 6);
    expect(insets.right).toBeCloseTo((120 / 1080) * 100, 6);
    expect(insets.top).toBeCloseTo((200 / 1920) * 100, 6);
    expect(insets.bottom).toBeCloseTo((480 / 1920) * 100, 6);
  });

  it("tells whether the centre of an item is inside", () => {
    expect(isCentreInSafeZone(base)).toBe(true);
    expect(isCentreInSafeZone({ ...base, x: 0.02 })).toBe(false);
    expect(isCentreInSafeZone({ ...base, x: 0.95 })).toBe(false); // right margin is 120, wider than the left one
    expect(isCentreInSafeZone({ ...base, y: 0.05 })).toBe(false);
    expect(isCentreInSafeZone({ ...base, y: 0.8 })).toBe(false); // the bottom 480 px belong to the app
    expect(isCentreInSafeZone({ ...base, y: 0.74 })).toBe(true);
  });
});

describe("small helpers", () => {
  it("centreInPixels gives the centre on a stage of the given size", () => {
    expect(centreInPixels({ ...base, x: 0.25, y: 0.5 }, size)).toEqual({ x: 95, y: 338 });
  });

  it("formatAngle writes whole degrees", () => {
    expect(formatAngle(0)).toBe("0°");
    expect(formatAngle(12)).toBe("12°");
    expect(formatAngle(-6)).toBe("-6°");
  });

  it("the Vietnamese strings of the module pass the banned-word filter", () => {
    expect(findBannedWords(formatAngle(5))).toEqual([]);
  });
});

describe("fitStageWidth: khung 9:16 co theo chiều cao còn lại (U14-fit)", () => {
  it("chưa đo được chiều cao thì trả null (giữ cỡ cũ)", () => {
    expect(fitStageWidth(null, 44)).toBeNull();
    expect(fitStageWidth(Number.NaN, 44)).toBeNull();
  });

  it("chiều cao dư rộng thì giữ nguyên cỡ tối đa 380", () => {
    expect(fitStageWidth(1200, 44)).toBe(STAGE_WIDTH);
  });

  it("chiều cao hẹp thì co theo chiều cao: cao khung + phần dành riêng không vượt chiều cao thân", () => {
    for (const body of [539, 480, 600, 700, 641]) {
      for (const reserved of [0, 44, 50]) {
        const width = fitStageWidth(body, reserved) as number;
        expect(width).toBeLessThanOrEqual(STAGE_WIDTH);
        expect(stageHeightFor(width) + reserved).toBeLessThanOrEqual(body);
        // và không co dư hơn 1px bề rộng
        if (width < STAGE_WIDTH) expect(stageHeightFor(width + 1) + reserved).toBeGreaterThan(body);
      }
    }
    expect(fitStageWidth(539, 44)).toBe(278);
  });

  it("chiều rộng tối đa do nơi gọi đặt vẫn được giữ", () => {
    expect(fitStageWidth(2000, 0, 300)).toBe(300);
  });

  it("thân quá thấp thì dừng ở cỡ nhỏ nhất, không về 0", () => {
    expect(fitStageWidth(40, 44)).toBe(MIN_FIT_WIDTH);
  });

  it("kéo trên khung đã co cho cùng toạ độ 0..1 như trên khung 380x676 (phép đổi px sang Placement theo cỡ thật)", () => {
    const small = { width: 278, height: stageHeightFor(278) };
    const moved = movePlacement(base, small.width * 0.1, small.height * 0.2, small);
    expect(moved.x).toBeCloseTo(0.6, 3);
    expect(moved.y).toBeCloseTo(0.7, 3);
    expect(centreInPixels({ ...base, x: 0.25, y: 0.5 }, small)).toEqual({ x: 69.5, y: small.height / 2 });
  });
});
