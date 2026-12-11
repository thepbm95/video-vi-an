import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { useUrlQuery } from "./useUrlQuery";

describe("useUrlQuery: bước hiện tại nằm trên đường dẫn", () => {
  afterEach(() => {
    window.history.replaceState(null, "", "/");
  });

  it("đọc query sau khi gắn vào trang", () => {
    window.history.replaceState(null, "", "/?job=job-1");
    const { result } = renderHook(() => useUrlQuery());
    expect(result.current.params.get("job")).toBe("job-1");
  });

  it("setQuery thay cả query, bỏ giá trị rỗng, và ghi vào lịch sử", () => {
    window.history.replaceState(null, "", "/?job=job-1");
    const { result } = renderHook(() => useUrlQuery());
    const before = window.history.length;
    act(() => result.current.setQuery({ step: "ideas", job: "job-2", concept: null }));
    expect(window.location.search).toBe("?step=ideas&job=job-2");
    expect(result.current.params.get("job")).toBe("job-2");
    expect(window.history.length).toBe(before + 1);
    act(() => result.current.setQuery({ tab: "search" }, "replace"));
    expect(window.location.search).toBe("?tab=search");
    expect(window.history.length).toBe(before + 1);
  });

  it("nút Back của trình duyệt (popstate) cập nhật lại query", () => {
    const { result } = renderHook(() => useUrlQuery());
    act(() => {
      window.history.replaceState(null, "", "/?timeline=tl-1");
      window.dispatchEvent(new PopStateEvent("popstate"));
    });
    expect(result.current.params.get("timeline")).toBe("tl-1");
  });

  it("điều hướng trong ứng dụng (bấm menu / router.push tới cùng trang, khác query) cập nhật query", () => {
    window.history.replaceState(null, "", "/?step=ideas&job=job-1");
    const { result } = renderHook(() => useUrlQuery());
    expect(result.current.params.get("step")).toBe("ideas");
    // What Next's router does for <Link href="/"> or router.push("/"): no popstate event.
    act(() => window.history.pushState(null, "", "/"));
    expect(result.current.params.toString()).toBe("");
  });

  it("setQuery vẫn tới được router khi mục lịch sử hiện tại là của Next (state có __NA)", () => {
    // Next ignores history writes whose state carries its own __NA marker: setQuery must not hand it back.
    window.history.replaceState({ __NA: true, __PRIVATE_NEXTJS_INTERNALS_TREE: ["", {}] }, "", "/");
    const { result } = renderHook(() => useUrlQuery());
    act(() => result.current.setQuery({ step: "ideas", job: "job-2" }));
    expect(result.current.params.get("job")).toBe("job-2");
    act(() => result.current.setQuery({ tab: "search" }, "replace"));
    expect(result.current.params.get("tab")).toBe("search");
  });
});
