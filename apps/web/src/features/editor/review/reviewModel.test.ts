import { describe, expect, it } from "vitest";
import {
  WATCHED_RATIO,
  markCaption,
  nearEnd,
  previewEndMs,
  ratioOf,
  sceneNumberAt,
  timeText,
} from "./reviewModel";

const clips = [
  { timelineInMs: 0, durationMs: 3000 },
  { timelineInMs: 3000, durationMs: 3500 },
  { timelineInMs: 6500, durationMs: 3000 },
  { timelineInMs: 9500, durationMs: 2500 },
];

describe("reviewModel: số học thuần của thanh tua", () => {
  it("previewEndMs: hết cảnh cuối; không có cảnh thì 0", () => {
    expect(previewEndMs(clips)).toBe(12000);
    expect(previewEndMs([])).toBe(0);
  });

  it("ratioOf kẹp vào 0..1 và không chia cho 0", () => {
    expect(ratioOf(3000, 12000)).toBe(0.25);
    expect(ratioOf(-5, 12000)).toBe(0);
    expect(ratioOf(99999, 12000)).toBe(1);
    expect(ratioOf(100, 0)).toBe(0);
    expect(ratioOf(Number.NaN, 100)).toBe(0);
  });

  it("sceneNumberAt: số cảnh (từ 1) đang phát ở mốc giờ; không có cảnh thì null", () => {
    expect(sceneNumberAt(clips, 0)).toBe(1);
    expect(sceneNumberAt(clips, 2999)).toBe(1);
    expect(sceneNumberAt(clips, 3000)).toBe(2);
    expect(sceneNumberAt(clips, 11000)).toBe(4);
    expect(sceneNumberAt(clips, 99999)).toBe(4);
    expect(sceneNumberAt([], 500)).toBeNull();
  });

  it("markCaption và timeText ghi giờ và cảnh bằng tiếng Việt", () => {
    expect(markCaption({ at_ms: 4200, clip_index: 1 })).toBe("00:04 · Cảnh 2");
    expect(timeText(4200, 12000, clips)).toBe("00:04 / 00:12 · Cảnh 2");
    expect(timeText(0, 0, [])).toBe("00:00 / 00:00");
  });

  it("nearEnd: đã xem gần hết video", () => {
    expect(WATCHED_RATIO).toBeGreaterThan(0.5);
    expect(nearEnd(11000, 12000)).toBe(true);
    expect(nearEnd(5000, 12000)).toBe(false);
    expect(nearEnd(5000, 0)).toBe(false);
  });
});
