import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import CreateReminders from "./CreateReminders";
import * as api from "@/lib/api";
import { expectNoBannedWords } from "@/test/visibleText";

vi.mock("@/lib/api");

const counts = (queued: number, running: number): api.JobStatusCounts => ({
  queued,
  running,
  succeeded: 0,
  failed: 0,
  total: queued + running,
});
const byKind = (queued: number, running: number) => ({
  source_import: counts(queued, running),
  source_analyze: counts(queued, running),
  source_index: counts(queued, running),
});
const timeline = (id: string, render_status: api.RenderStatus | null): api.TimelineSummary => ({
  id,
  concept_id: `c-${id}`,
  script_id: `sc-${id}`,
  duration_ms: 12000,
  validation_status: "valid",
  needs_claim_review: false,
  featured: false,
  created_at: "2026-11-06T03:00:00Z",
  render_id: render_status ? `r-${id}` : null,
  render_status,
});
const timelines = (items: api.TimelineSummary[]): api.TimelinePage => ({ items, total: items.length, limit: 200, offset: 0 });

describe("CreateReminders: dòng nhắc nhỏ thay bảng điều khiển cũ", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(api.getTimelines).mockResolvedValue(timelines([]));
  });

  it("đếm video chờ duyệt bằng trạng thái awaiting_human_review và clip đang xử lý từ số đếm thật", async () => {
    vi.mocked(api.getReviews).mockResolvedValue({ items: [], total: 2, limit: 1, offset: 0 });
    vi.mocked(api.getJobCountsByKind).mockResolvedValue(byKind(1, 1));
    const { container } = render(<CreateReminders />);
    expect(await screen.findByRole("link", { name: "Có 2 video chờ duyệt" })).toHaveAttribute("href", "/videos?tab=cho-duyet");
    expect(screen.getByRole("link", { name: "6 clip đang xử lý" })).toHaveAttribute("href", "/sources");
    expect(api.getReviews).toHaveBeenCalledWith({ status: "awaiting_human_review", limit: 1 });
    expect(api.getJobCountsByKind).toHaveBeenCalledTimes(1);
    expect(api.getJobCountsByKind).toHaveBeenCalledWith(["source_import", "source_analyze", "source_index"]);
    expectNoBannedWords(container);
  });

  it("nhắc kịch bản chưa dựng: chỉ đếm kịch bản chưa có video, dẫn tới tab Kịch bản chưa dựng", async () => {
    vi.mocked(api.getReviews).mockResolvedValue({ items: [], total: 0, limit: 1, offset: 0 });
    vi.mocked(api.getJobCountsByKind).mockResolvedValue(byKind(0, 0));
    vi.mocked(api.getTimelines).mockResolvedValue(
      timelines([timeline("a", null), timeline("b", null), timeline("c", "queued"), timeline("d", "approved")])
    );
    const { container } = render(<CreateReminders />);
    const link = await screen.findByRole("link", { name: "Bạn có 2 kịch bản chưa dựng — xem ở Video của tôi" });
    expect(link).toHaveAttribute("href", "/videos?tab=kich-ban");
    expect(api.getTimelines).toHaveBeenCalledWith({ limit: 200 });
    expectNoBannedWords(container);
  });

  it("không có gì cần nhắc, hoặc API lỗi: không hiện số giả", async () => {
    vi.mocked(api.getReviews).mockRejectedValue(new Error("lỗi"));
    vi.mocked(api.getTimelines).mockRejectedValue(new Error("lỗi"));
    vi.mocked(api.getJobCountsByKind).mockResolvedValue(byKind(0, 0));
    const { container } = render(<CreateReminders />);
    await waitFor(() => expect(api.getJobCountsByKind).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(api.getTimelines).toHaveBeenCalled());
    expect(container).toBeEmptyDOMElement();
  });
});
