import { renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as transitionApi from "./transitionApi";
import { optionsFixture } from "./transitionFixtures";
import { useTransitionRules } from "./useTransitionRules";

vi.mock("./transitionApi", async () => {
  const actual = await vi.importActual<typeof import("./transitionApi")>("./transitionApi");
  return { ...actual, getFormatTransitions: vi.fn() };
});

describe("useTransitionRules", () => {
  beforeEach(() => vi.clearAllMocks());

  it("đọc luật của đúng kiểu video từ máy chủ", async () => {
    vi.mocked(transitionApi.getFormatTransitions).mockResolvedValue(optionsFixture({ max_strong: 3 }));
    const { result } = renderHook(() => useTransitionRules("top3"));
    expect(result.current).toBeNull();
    await waitFor(() => expect(result.current?.maxStrong).toBe(3));
    expect(transitionApi.getFormatTransitions).toHaveBeenCalledWith("top3");
  });

  it("không có kiểu: không hỏi, không đoán", () => {
    const { result } = renderHook(() => useTransitionRules(null));
    expect(result.current).toBeNull();
    expect(transitionApi.getFormatTransitions).not.toHaveBeenCalled();
  });

  it("máy chủ lỗi hoặc không trả gì: null", async () => {
    vi.mocked(transitionApi.getFormatTransitions).mockRejectedValue(new Error("lỗi"));
    const { result } = renderHook(() => useTransitionRules("story"));
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(result.current).toBeNull();
  });

  it("đổi kiểu thì bỏ luật của kiểu cũ ngay (không hiện luật sai kiểu)", async () => {
    vi.mocked(transitionApi.getFormatTransitions).mockResolvedValueOnce(optionsFixture({ max_strong: 2 }));
    const { result, rerender } = renderHook(({ format }) => useTransitionRules(format), { initialProps: { format: "story" } });
    await waitFor(() => expect(result.current?.maxStrong).toBe(2));
    vi.mocked(transitionApi.getFormatTransitions).mockResolvedValueOnce(optionsFixture({ max_strong: 1 }));
    rerender({ format: "top3" });
    expect(result.current).toBeNull();
    await waitFor(() => expect(result.current?.maxStrong).toBe(1));
  });
});
