import { describe, it, expect, vi } from "vitest";
import { renderHook } from "@testing-library/react";
import { useRouteId } from "./useRouteId";
import * as navigation from "next/navigation";

vi.mock("next/navigation", () => ({
  usePathname: vi.fn(),
}));

describe("useRouteId hook", () => {
  it("trích xuất id từ đường dẫn có dấu gạch chéo cuối (/reviews/abc-123/)", () => {
    vi.mocked(navigation.usePathname).mockReturnValue("/reviews/abc-123/");
    const { result } = renderHook(() => useRouteId("preview"));
    expect(result.current).toBe("abc-123");
  });

  it("trích xuất id từ đường dẫn không có dấu gạch chéo cuối (/reviews/abc-123)", () => {
    vi.mocked(navigation.usePathname).mockReturnValue("/reviews/abc-123");
    const { result } = renderHook(() => useRouteId("preview"));
    expect(result.current).toBe("abc-123");
  });

  it("giải mã ký tự mã hóa URL (/reviews/abc%20123/ -> abc 123)", () => {
    vi.mocked(navigation.usePathname).mockReturnValue("/reviews/abc%20123/");
    const { result } = renderHook(() => useRouteId("preview"));
    expect(result.current).toBe("abc 123");
  });

  it("trả về fallbackId khi đang ở trang build placeholder (/reviews/preview/)", () => {
    vi.mocked(navigation.usePathname).mockReturnValue("/reviews/preview/");
    const { result } = renderHook(() => useRouteId("preview"));
    expect(result.current).toBe("preview");
  });

  it("trả về fallbackId khi đường dẫn rỗng hoặc là root (/)", () => {
    vi.mocked(navigation.usePathname).mockReturnValue("/");
    const { result } = renderHook(() => useRouteId("my-fallback"));
    expect(result.current).toBe("my-fallback");
  });

  it("không bao giờ trả chuỗi chứa dấu gạch chéo (/)", () => {
    vi.mocked(navigation.usePathname).mockReturnValue("/sources/nested/invalid/slug/");
    const { result } = renderHook(() => useRouteId("default"));
    expect(result.current).not.toContain("/");
    expect(result.current).toBe("slug");
  });
});
