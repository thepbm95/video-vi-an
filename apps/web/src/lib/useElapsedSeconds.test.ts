import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useElapsedSeconds } from "./useElapsedSeconds";

describe("useElapsedSeconds", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("đếm giây từ thời điểm bắt đầu và tự tăng mỗi giây", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-11-06T10:00:30Z"));
    const { result } = renderHook(() => useElapsedSeconds("2026-11-06T10:00:00Z"));
    expect(result.current).toBe(30);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(result.current).toBe(35);
  });

  it("không có thời điểm bắt đầu thì là 0", () => {
    const { result } = renderHook(() => useElapsedSeconds(null));
    expect(result.current).toBe(0);
  });
});
