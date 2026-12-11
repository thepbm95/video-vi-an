import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import SourcesWorkspaceView from "./SourcesWorkspaceView";
import * as api from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ...actual, getSettings: vi.fn(), getSources: vi.fn(), getJobCountsByKind: vi.fn(), searchScenes: vi.fn(), getDishLabelSummary: vi.fn(), getDishClips: vi.fn(), getMenuItems: vi.fn() };
});

describe("Kho clip: danh sách, tiến độ xử lý và tab Tìm cảnh", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    window.history.replaceState(null, "", "/sources");
    vi.mocked(api.getSettings).mockResolvedValue({ effective: {} } as api.SettingsOut);
    vi.mocked(api.getSources).mockResolvedValue({ items: [], total: 0, limit: 50, offset: 0 });
    const stage = { queued: 0, running: 1, succeeded: 2, failed: 0, total: 3 };
    vi.mocked(api.getJobCountsByKind).mockResolvedValue({ source_import: stage, source_analyze: stage, source_index: stage });
    vi.mocked(api.searchScenes).mockResolvedValue([]);
    vi.mocked(api.getMenuItems).mockResolvedValue([]);
    vi.mocked(api.getDishLabelSummary).mockResolvedValue({
      clips_total: 0, clips_done: 0, clips_partial: 0, clips_todo: 0, clips_reconfirm: 0, scenes_covered: 0, scenes_total: 0, orphaned_labels: 0, ai_clips: 0,
    });
    vi.mocked(api.getDishClips).mockResolvedValue({ items: [], total: 0, limit: 25, offset: 0 });
  });
  afterEach(() => window.history.replaceState(null, "", "/"));

  it("tab Clip: tiến độ xử lý clip + danh sách; không có chữ kỹ thuật", async () => {
    const { container } = render(<SourcesWorkspaceView />);
    expect(screen.getByRole("heading", { level: 1, name: "Kho clip" })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Clip" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("region", { name: "Tiến độ xử lý clip" })).toBeInTheDocument();
    expect(await screen.findByText(/kho clip nguồn đang trống/i)).toBeInTheDocument();
    expectNoBannedWords(container);
  });

  it("tab Tìm cảnh mở từ đường dẫn ?tab=search và đổi tab ghi lại đường dẫn", async () => {
    window.history.replaceState(null, "", "/sources?tab=search");
    const { container } = render(<SourcesWorkspaceView />);
    expect(await screen.findByRole("tab", { name: "Tìm cảnh" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByPlaceholderText(/nhập từ khóa hoặc mô tả cảnh quay/i)).toBeInTheDocument();
    expectNoBannedWords(container);
    fireEvent.click(screen.getByRole("tab", { name: "Clip" }));
    expect(window.location.search).toBe("");
    expect(await screen.findByText(/kho clip nguồn đang trống/i)).toBeInTheDocument();
  });

  it("đang ở tab Tìm cảnh, bấm menu Kho clip (điều hướng tới /sources) thì về tab Clip", async () => {
    window.history.replaceState(null, "", "/sources?tab=search");
    render(<SourcesWorkspaceView />);
    expect(await screen.findByRole("tab", { name: "Tìm cảnh" })).toHaveAttribute("aria-selected", "true");
    act(() => window.history.pushState(null, "", "/sources"));
    expect(screen.getByRole("tab", { name: "Clip" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByRole("region", { name: "Tiến độ xử lý clip" })).toBeInTheDocument();
  });

  it("tab Xác nhận món mở từ ?tab=dishes, đổi tab ghi lại đường dẫn", async () => {
    window.history.replaceState(null, "", "/sources?tab=dishes");
    const { container } = render(<SourcesWorkspaceView />);
    expect(await screen.findByRole("tab", { name: "Xác nhận món" })).toHaveAttribute("aria-selected", "true");
    expect(await screen.findByText("Không còn clip nào ở mục này")).toBeInTheDocument();
    expect(api.getDishClips).toHaveBeenCalled();
    expectNoBannedWords(container);
    fireEvent.click(screen.getByRole("tab", { name: "Clip" }));
    expect(window.location.search).toBe("");
    expect(await screen.findByRole("region", { name: "Tiến độ xử lý clip" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Xác nhận món" }));
    expect(window.location.search).toBe("?tab=dishes");
    expect(screen.getByRole("tab", { name: "Xác nhận món" })).toHaveAttribute("aria-selected", "true");
  });

  it("có ba tab: Clip, Tìm cảnh, Xác nhận món", async () => {
    render(<SourcesWorkspaceView />);
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Clip", "Tìm cảnh", "Xác nhận món"]);
    await screen.findByRole("region", { name: "Tiến độ xử lý clip" });
  });
});
