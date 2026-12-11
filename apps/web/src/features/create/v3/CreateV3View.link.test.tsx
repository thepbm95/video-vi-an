import React from "react";
import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import CreateV3View from "./CreateV3View";

const replace = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api");
vi.mock("next/navigation", async () => ({
  useSearchParams: (await import("@/test/searchParamsMock")).useSearchParams,
  useRouter: () => ({ push: vi.fn(), replace, prefetch: vi.fn(), back: vi.fn(), forward: vi.fn() }),
  usePathname: () => "/",
}));

const goTo = (url: string) => window.history.replaceState(null, "", url);

describe("CreateV3View: đường dẫn cũ /?timeline= vào màn Biên tập (U13)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getMenuItems).mockResolvedValue([]);
    vi.mocked(api.getSettings).mockResolvedValue(undefined as never);
    vi.mocked(api.getConcepts).mockResolvedValue([]);
    vi.mocked(api.getTimelines).mockResolvedValue({ items: [], total: 0, limit: 200, offset: 0 });
  });
  afterEach(() => goTo("/"));

  it("không nêu bước: mở màn Biên tập, màn tạo không hiện", async () => {
    goTo("/?timeline=tl-1");
    render(<CreateV3View />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/edit?timeline=tl-1"));
    expect(screen.getByText("Đang mở video…")).toBeInTheDocument();
  });

  it("step=render: mở thẳng tab Dựng & duyệt", async () => {
    goTo("/?timeline=tl-1&step=render");
    render(<CreateV3View />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/edit?timeline=tl-1&tab=dung"));
  });

  it("không có timeline: không chuyển đi đâu", async () => {
    goTo("/");
    render(<CreateV3View />);
    await waitFor(() => expect(api.getConcepts).toHaveBeenCalled());
    expect(replace).not.toHaveBeenCalled();
  });
});
