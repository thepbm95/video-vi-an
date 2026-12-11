import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import * as api from "@/lib/api";
import EditView, { loadEditorData } from "./EditView";
import { NO_REVIEW } from "./ai/aiModel";
import { makeEditorTimeline } from "./editorFixtures";
import * as transitionApi from "./transition/transitionApi";
import { optionsFixture } from "./transition/transitionFixtures";

vi.mock("@/lib/api", async () => {
  const actual = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ...actual, getTimelineDetail: vi.fn(), getReviewDetail: vi.fn() };
});
vi.mock("./transition/transitionApi", async () => {
  const actual = await vi.importActual<typeof import("./transition/transitionApi")>("./transition/transitionApi");
  return { ...actual, getFormatTransitions: vi.fn() };
});

const withRender = (status: api.RenderStatus = "awaiting_human_review") => makeEditorTimeline({ render_id: "r-1", render_status: status });
const reviewDetail = (over: Partial<api.ReviewDetail> = {}) =>
  ({
    id: "r-1",
    status: "awaiting_human_review",
    timeline_id: "tl",
    hashtags: [],
    history: [],
    technical: { review: { findings: [{ code: "text_overflow", severity: "error", at_ms: 7000 }] } },
    editorial: null,
    warnings: [],
    review_url: "/api/reviews/r-1/video",
    preview_url: null,
    ...over,
  }) as unknown as api.ReviewDetail;

const open = (query: string) => window.history.replaceState(null, "", `/edit/${query}`);

describe("loadEditorData: mọi thứ màn Biên tập đọc từ máy chủ thật", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(transitionApi.getFormatTransitions).mockResolvedValue(optionsFixture({ max_strong: 2 }));
    vi.mocked(api.getReviewDetail).mockResolvedValue(reviewDetail());
  });

  it("đọc kịch bản, luật chuyển cảnh của đúng kiểu video và kết quả AI kiểm của bản dựng", async () => {
    vi.mocked(api.getTimelineDetail).mockResolvedValue(withRender());
    const data = await loadEditorData("tl");
    expect(api.getTimelineDetail).toHaveBeenCalledWith("tl");
    expect(transitionApi.getFormatTransitions).toHaveBeenCalledWith("story");
    expect(api.getReviewDetail).toHaveBeenCalledWith("r-1");
    expect(data.rules?.maxStrong).toBe(2);
    expect(data.rules?.softTransitions).toContain("dissolve");
    expect(data.review.hasRender).toBe(true);
    expect(data.review.videoUrl).toBe("/api/reviews/r-1/video");
    expect(data.review.points).toEqual([{ text: "Chữ trên hình bị tràn khung", serious: true, atMs: 7000 }]);
  });

  it("video chưa dựng và chưa có kiểu: không hỏi bản dựng, không hỏi luật", async () => {
    vi.mocked(api.getTimelineDetail).mockResolvedValue(makeEditorTimeline({ render_id: null, render_status: null, format: null }));
    const data = await loadEditorData("tl");
    expect(api.getReviewDetail).not.toHaveBeenCalled();
    expect(transitionApi.getFormatTransitions).not.toHaveBeenCalled();
    expect(data.rules).toBeNull();
    expect(data.review).toBe(NO_REVIEW);
  });

  it("hai phần phụ lỗi thì để trống, vẫn mở được video", async () => {
    vi.mocked(api.getTimelineDetail).mockResolvedValue(withRender());
    vi.mocked(transitionApi.getFormatTransitions).mockRejectedValue(new Error("lỗi mạng"));
    vi.mocked(api.getReviewDetail).mockRejectedValue(new Error("lỗi mạng"));
    const data = await loadEditorData("tl");
    expect(data.rules).toBeNull();
    expect(data.review).toBe(NO_REVIEW);
    expect(data.detail.id).toBe(withRender().id);
  });

  it("kịch bản không tải được thì lỗi được ném (màn nói bằng tiếng Việt)", async () => {
    vi.mocked(api.getTimelineDetail).mockRejectedValue(new Error("x"));
    await expect(loadEditorData("tl")).rejects.toThrow("x");
  });
});

describe("EditView: đường dẫn ?tab= và dữ liệu thật", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(transitionApi.getFormatTransitions).mockResolvedValue(optionsFixture({ max_strong: 2 }));
    vi.mocked(api.getReviewDetail).mockResolvedValue(reviewDetail());
    vi.mocked(api.getTimelineDetail).mockResolvedValue(withRender("revision_requested"));
  });
  afterEach(() => window.history.replaceState(null, "", "/"));

  it("?tab=ai-bao mở thẳng màn AI báo với chỗ AI ghi nhận của bản dựng (Cần sửa hết ngõ cụt)", async () => {
    open("?timeline=tl&tab=ai-bao");
    render(<EditView />);
    expect(await screen.findByRole("heading", { level: 2, name: "AI báo" })).toBeInTheDocument();
    expect(screen.getByText("Chữ trên hình bị tràn khung")).toBeInTheDocument();
    const views = within(screen.getByRole("group", { name: "Màn biên tập" }));
    expect(views.getByRole("button", { name: "AI báo" })).toHaveAttribute("aria-pressed", "true");
    // Cảnh đang phát ở 00:07 (cảnh 3) được báo trên dải cảnh.
    expect(screen.getByRole("button", { name: "Cảnh 3, Chưa xem, có điểm AI lưu ý" })).toBeInTheDocument();
  });

  it("không có ?tab= hoặc tab lạ: mở Chỉnh cảnh", async () => {
    open("?timeline=tl&tab=khong-co");
    render(<EditView />);
    expect(await screen.findByRole("heading", { level: 2, name: "Cảnh 1 / 4" })).toBeInTheDocument();
  });

  it("Xem & góp ý dùng video của bản dựng lấy từ máy chủ", async () => {
    open("?timeline=tl");
    render(<EditView />);
    await screen.findByRole("heading", { level: 2, name: "Cảnh 1 / 4" });
    fireEvent.click(screen.getByRole("button", { name: "Xem & góp ý" }));
    await waitFor(() => expect(screen.getByTestId("review-video")).toHaveAttribute("src", "/api/reviews/r-1/video"));
  });
});
