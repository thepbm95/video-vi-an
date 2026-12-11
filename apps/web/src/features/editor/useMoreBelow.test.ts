import { describe, expect, it } from "vitest";
import { hasMoreBelow } from "./useMoreBelow";

describe("hasMoreBelow: còn nội dung chưa cuộn tới ở đáy vùng cuộn", () => {
  it("còn nội dung phía dưới thì true, cuộn tới đáy hoặc vừa khung thì false (sai số 2px)", () => {
    expect(hasMoreBelow({ scrollHeight: 900, scrollTop: 0, clientHeight: 600 })).toBe(true);
    expect(hasMoreBelow({ scrollHeight: 900, scrollTop: 297, clientHeight: 600 })).toBe(true);
    expect(hasMoreBelow({ scrollHeight: 900, scrollTop: 298, clientHeight: 600 })).toBe(false);
    expect(hasMoreBelow({ scrollHeight: 600, scrollTop: 0, clientHeight: 600 })).toBe(false);
    expect(hasMoreBelow({ scrollHeight: 601, scrollTop: 0, clientHeight: 600 })).toBe(false);
  });
});
