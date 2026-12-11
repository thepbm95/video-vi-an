import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import ReviewResult from "./ReviewResult";

const flags = vi.hoisted(() => ({ editorV3: true, createV3: true, editorBatchRevise: true }));
vi.mock("@/lib/featureFlags", () => ({ featureFlags: flags }));
vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ...actual, getReviewDetail: vi.fn(), getJobDetail: vi.fn() };
});

const review = (over: Partial<api.ReviewDetail> = {}): api.ReviewDetail =>
  ({
    id: "render-1",
    timeline_id: "tl-1",
    title: "Phở bò thố đá",
    status: "revision_requested",
    hashtags: [],
    preview_url: "/api/media/p",
    review_url: "/api/media/r",
    warnings: [],
    technical: {},
    editorial: null,
    lineage: { clips: [], timeline_id: "tl-1" },
    history: [],
    last_error: null,
    ...over,
  }) as unknown as api.ReviewDetail;

const open = () => render(<ReviewResult renderId="render-1" status="revision_requested" onChanged={vi.fn()} onBackToScript={vi.fn()} onOpenTimeline={vi.fn()} />);

describe("ReviewResult: Cần sửa không còn là ngõ cụt (U13)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    flags.editorV3 = true;
    vi.mocked(api.getReviewDetail).mockResolvedValue(review());
  });

  it("cờ editorV3 bật: có nút mở màn Biên tập ở tab AI báo của đúng kịch bản", async () => {
    open();
    const link = await screen.findByRole("link", { name: "Mở AI báo để sửa video" });
    expect(link).toHaveAttribute("href", "/edit?timeline=tl-1&tab=ai-bao");
  });

  it("cờ tắt: giữ câu cũ, không thêm nút", async () => {
    flags.editorV3 = false;
    open();
    expect(await screen.findByText(/Video cần sửa\./)).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Mở AI báo để sửa video" })).not.toBeInTheDocument();
  });

  it("trạng thái khác (đang chờ duyệt) không có nút này", async () => {
    vi.mocked(api.getReviewDetail).mockResolvedValue(review({ status: "awaiting_human_review" }));
    render(<ReviewResult renderId="render-1" status="awaiting_human_review" onChanged={vi.fn()} onBackToScript={vi.fn()} onOpenTimeline={vi.fn()} />);
    await screen.findByText("Chú thích đăng bài");
    expect(screen.queryByRole("link", { name: "Mở AI báo để sửa video" })).not.toBeInTheDocument();
  });
});
